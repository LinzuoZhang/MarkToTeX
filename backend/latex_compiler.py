"""LaTeX compiler runner with auto-detection, SyncTeX, log parsing, and PyMuPDF preview fallback."""

import html
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from backend.config_store import load_config
from backend.project_store import rmtree_safe, utc_now

ENGINE_NAMES = ("xelatex", "pdflatex", "lualatex", "latexmk", "tectonic", "bibtex", "biber")
CJK_HINT_RE = re.compile(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*(?:ctex|xeCJK|CJK|fontspec)[^}]*\}|\\documentclass(?:\[[^\]]*\])?\{ctex")
CHINESE_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
INPUT_CMD_RE = re.compile(r"\\(?:input|include)\{([^}]+)\}")


def _candidate_bin_dirs(custom_bin_dir=""):
    dirs = []
    if custom_bin_dir:
        p = Path(custom_bin_dir.strip().strip('"'))
        if p.exists():
            dirs.append(p)
    # Standard Windows TeX installations
    local_app = os.environ.get("LOCALAPPDATA", "")
    roaming_app = os.environ.get("APPDATA", "")
    static_candidates = [
        Path(r"D:\TinyTeX\bin\windows"),
        Path(r"C:\TinyTeX\bin\windows"),
        Path(r"E:\TinyTeX\bin\windows"),
        Path(r"C:\Program Files\MiKTeX\miktex\bin\x64"),
        Path(r"D:\Program Files\MiKTeX\miktex\bin\x64"),
        Path(r"D:\MikTex\miktex\bin\x64"),
        Path(local_app) / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64" if local_app else None,
        Path(roaming_app) / "TinyTeX" / "bin" / "windows" if roaming_app else None,
        Path(roaming_app) / "TinyTeX" / "bin" / "win32" if roaming_app else None,
    ]
    for root in (Path("C:/texlive"), Path("D:/texlive"), Path("E:/texlive")):
        if root.exists():
            for year_dir in sorted(root.iterdir(), reverse=True):
                for sub in ("bin/windows", "bin/win32"):
                    cand = year_dir / sub
                    if cand.exists():
                        static_candidates.append(cand)
    for cand in static_candidates:
        if cand and cand.exists() and cand not in dirs:
            dirs.append(cand)
    return dirs


def detect_latex_engines(custom_bin_dir=""):
    """Return mapping of engine name -> executable path (or empty string if missing)."""
    found = {}
    extra_dirs = _candidate_bin_dirs(custom_bin_dir)
    path_prefix = os.pathsep.join(str(d) for d in extra_dirs)
    search_path = f"{path_prefix}{os.pathsep}{os.environ.get('PATH', '')}" if path_prefix else os.environ.get("PATH", "")
    for name in ENGINE_NAMES:
        exe = shutil.which(name, path=search_path)
        found[name] = exe or ""
    return {
        "engines": found,
        "hasLocalTex": any(bool(found[k]) for k in ("xelatex", "pdflatex", "lualatex", "latexmk", "tectonic")),
        "searchedDirs": [str(d) for d in extra_dirs],
    }


def _needs_xelatex(main_tex_path):
    try:
        text = Path(main_tex_path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return bool(CJK_HINT_RE.search(text) or CHINESE_CHAR_RE.search(text))


def parse_latex_log(log_text, default_file="main.tex"):
    errors = []
    warnings = []
    lines = str(log_text or "").splitlines()
    file_line_re = re.compile(r"^(?:\./)?([^:\n]+\.(?:tex|sty|cls|bib)):(\d+):\s*(.+)$")
    for idx, line in enumerate(lines):
        m = file_line_re.match(line.strip())
        if m:
            errors.append({
                "file": m.group(1).replace("\\", "/"),
                "line": int(m.group(2)),
                "message": m.group(3).strip(),
            })
            continue
        if line.startswith("! "):
            msg = line[2:].strip()
            line_num = 0
            for lookahead in lines[idx + 1: idx + 6]:
                lm = re.match(r"^l\.(\d+)\b", lookahead.strip())
                if lm:
                    line_num = int(lm.group(1))
                    break
            errors.append({"file": default_file, "line": line_num, "message": msg})
        elif "LaTeX Warning:" in line or "Package " in line and "Warning:" in line:
            warnings.append({"file": default_file, "line": 0, "message": line.strip()})
    # Deduplicate errors
    dedup = []
    seen = set()
    for err in errors:
        key = (err["file"], err["line"], err["message"])
        if key not in seen:
            seen.add(key)
            dedup.append(err)
    return dedup[:40], warnings[:40]


def _run_subprocess(cmd, cwd, env, timeout):
    start = time.time()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    elapsed = round(time.time() - start, 2)
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode, output, elapsed


MISSING_FILE_RE = re.compile(r"LaTeX Error: File [`']([^`'\s]+)[`'] not found")


def _try_auto_install_missing_pkg(log_text, env, timeout=90):
    """If tlmgr is available and log indicates a missing .sty/.cls/.def, install it via tlmgr."""
    m = MISSING_FILE_RE.search(str(log_text or ""))
    if not m:
        return None, ""
    missing_file = m.group(1).strip()
    tlmgr = shutil.which("tlmgr", path=env.get("PATH", "")) or shutil.which("tlmgr.bat", path=env.get("PATH", ""))
    if not tlmgr:
        return None, ""
    # Search CTAN database for the package providing this file
    rc_s, out_s, _ = _run_subprocess([tlmgr, "search", "--global", "--file", f"/{missing_file}"], Path.cwd(), env, min(timeout, 45))
    pkg = ""
    if rc_s == 0:
        for line in out_s.splitlines():
            s = line.strip()
            if s.endswith(":") and not s.startswith("tlmgr"):
                pkg = s[:-1].strip()
                break
    if not pkg:
        pkg = Path(missing_file).stem.lower()
    rc_i, out_i, _ = _run_subprocess([tlmgr, "install", pkg], Path.cwd(), env, min(timeout, 90))
    if rc_i == 0:
        return pkg, f"[Auto-install via tlmgr] Installed package '{pkg}' for missing '{missing_file}'.\n{out_i}"
    return None, f"[Auto-install attempt failed for '{missing_file}' -> '{pkg}']\n{out_i}"


def compile_project(base_dir, store, project_id, compiler_override=None):
    """Compile a LaTeX project into build/<stem>.pdf + SyncTeX map."""
    project = store.get_project(project_id)
    main_tex = project.get("mainTex") or store.detect_main_tex(store.source_dir(project_id))
    if not main_tex:
        raise ValueError("工程中未找到 .tex 文件，请先导入或创建主 .tex 文件。")

    cfg = load_config(base_dir).get("latex", {})
    requested = (compiler_override or project.get("compiler") or cfg.get("compiler") or "auto").strip().lower()
    tex_bin_dir = cfg.get("texBinDir", "")
    timeout = int(cfg.get("timeoutSeconds", 120))

    detected = detect_latex_engines(tex_bin_dir)
    engines = detected["engines"]

    src_dir = store.source_dir(project_id)
    build_dir = store.build_dir(project_id)
    build_dir.mkdir(parents=True, exist_ok=True)
    main_tex_path = src_dir / main_tex
    if not main_tex_path.exists():
        raise FileNotFoundError(f"主文件不存在：{main_tex}")

    chosen = requested
    if chosen == "auto":
        if detected["hasLocalTex"]:
            prefer_xe = _needs_xelatex(main_tex_path)
            order = ("xelatex", "lualatex", "pdflatex", "tectonic", "latexmk") if prefer_xe else ("pdflatex", "xelatex", "lualatex", "tectonic", "latexmk")
            chosen = next((name for name in order if engines.get(name)), "builtin_preview")
        else:
            chosen = "builtin_preview"

    if chosen == "builtin_preview":
        info = _compile_builtin_preview(src_dir, build_dir, main_tex, detected)
        store.save_compile_info(project_id, info)
        return info

    exe = engines.get(chosen)
    if not exe:
        raise RuntimeError(
            f"未找到指定的编译器 `{chosen}`。请在「设置 -> 编译引擎」中配置 TeX Live / MiKTeX / Tectonic 路径，或切换为「内置快速预览」模式。"
        )

    # Copy project source into isolated build/work so src/ remains spotless
    work_dir = build_dir / "work"
    if work_dir.exists():
        rmtree_safe(work_dir)
    shutil.copytree(src_dir, work_dir, ignore=shutil.ignore_patterns(".git"))

    main_rel = Path(main_tex)
    run_cwd = work_dir / main_rel.parent
    main_filename = main_rel.name
    stem = main_rel.stem

    env = os.environ.copy()
    bin_dirs = _candidate_bin_dirs(tex_bin_dir)
    if bin_dirs:
        env["PATH"] = os.pathsep.join(str(d) for d in bin_dirs) + os.pathsep + env.get("PATH", "")

    logs = []
    total_elapsed = 0.0
    returncode = 0

    try:
        if chosen == "latexmk":
            flag = "-xelatex" if (_needs_xelatex(main_tex_path) and engines.get("xelatex")) else "-pdf"
            cmd = [exe, flag, "-synctex=1", "-interaction=nonstopmode", "-file-line-error", main_filename]
            returncode, out, dt = _run_subprocess(cmd, run_cwd, env, timeout)
            logs.append(f"$ {' '.join(cmd)}\n{out}")
            total_elapsed += dt
        elif chosen == "tectonic":
            cmd = [exe, "-X", "compile", "--synctex", "--keep-logs", main_filename]
            returncode, out, dt = _run_subprocess(cmd, run_cwd, env, timeout)
            logs.append(f"$ {' '.join(cmd)}\n{out}")
            total_elapsed += dt
        else:
            base_cmd = [exe, "-synctex=1", "-interaction=nonstopmode", "-file-line-error", main_filename]
            rc1, out1, dt1 = _run_subprocess(base_cmd, run_cwd, env, timeout)
            logs.append(f"=== Pass 1: {' '.join(base_cmd)} ===\n{out1}")
            total_elapsed += dt1
            returncode = rc1

            # Auto-install missing LaTeX packages via tlmgr (up to 3 rounds)
            attempted_pkgs = set()
            for _attempt in range(3):
                if rc1 == 0 or not MISSING_FILE_RE.search(out1):
                    break
                installed_pkg, install_log = _try_auto_install_missing_pkg(out1, env, timeout=timeout)
                if install_log:
                    logs.append(install_log)
                if not installed_pkg or installed_pkg in attempted_pkgs:
                    break
                attempted_pkgs.add(installed_pkg)
                rc1, out1, dt_retry = _run_subprocess(base_cmd, run_cwd, env, timeout)
                logs.append(f"=== Pass 1 (retry after installing {installed_pkg}) ===\n{out1}")
                total_elapsed += dt_retry
                returncode = rc1

            # Check if bibliography pass is needed
            aux_file = run_cwd / f"{stem}.aux"
            bcf_file = run_cwd / f"{stem}.bcf"
            ran_bib = False
            if bcf_file.exists() and engines.get("biber"):
                rc_b, out_b, dt_b = _run_subprocess([engines["biber"], stem], run_cwd, env, timeout)
                logs.append(f"=== Biber ===\n{out_b}")
                total_elapsed += dt_b
                ran_bib = True
            elif aux_file.exists() and engines.get("bibtex"):
                aux_text = aux_file.read_text(encoding="utf-8", errors="ignore")
                if "\\bibdata{" in aux_text or "\\citation{" in aux_text:
                    rc_b, out_b, dt_b = _run_subprocess([engines["bibtex"], stem], run_cwd, env, timeout)
                    logs.append(f"=== BibTeX ===\n{out_b}")
                    total_elapsed += dt_b
                    ran_bib = True

            # Second (and third if bib ran) pass to resolve references
            passes = 2 if ran_bib else 1
            for p_idx in range(passes):
                rc_n, out_n, dt_n = _run_subprocess(base_cmd, run_cwd, env, timeout)
                logs.append(f"=== Pass {p_idx + 2} ===\n{out_n}")
                total_elapsed += dt_n
                returncode = rc_n
    except subprocess.TimeoutExpired:
        info = {
            "status": "error",
            "engineUsed": chosen,
            "isFallbackPreview": False,
            "mainTex": main_tex,
            "compiledAt": utc_now(),
            "elapsedSeconds": timeout,
            "errors": [{"file": main_tex, "line": 0, "message": f"编译超时（>{timeout} 秒）。"}],
            "warnings": [],
            "log": "\n\n".join(logs),
        }
        store.save_compile_info(project_id, info)
        return info

    full_log = "\n\n".join(logs)
    tex_log_path = run_cwd / f"{stem}.log"
    if tex_log_path.exists():
        log_file_text = tex_log_path.read_text(encoding="utf-8", errors="replace")
        errors, warnings = parse_latex_log(log_file_text, default_file=main_tex)
    else:
        errors, warnings = parse_latex_log(full_log, default_file=main_tex)

    out_pdf = run_cwd / f"{stem}.pdf"
    out_synctex = run_cwd / f"{stem}.synctex.gz"
    target_pdf = build_dir / f"{stem}.pdf"
    target_synctex = build_dir / f"{stem}.synctex.gz"
    synthetic_map = build_dir / f"{stem}.synctex.json"

    success = out_pdf.exists() and out_pdf.stat().st_size > 0
    if success:
        shutil.copy2(out_pdf, target_pdf)
        if out_synctex.exists():
            shutil.copy2(out_synctex, target_synctex)
        if synthetic_map.exists():
            synthetic_map.unlink(missing_ok=True)

    info = {
        "status": "success" if (success and returncode == 0) else ("warning" if success else "error"),
        "engineUsed": chosen,
        "isFallbackPreview": False,
        "hasSyncTex": target_synctex.exists(),
        "mainTex": main_tex,
        "pdfFile": target_pdf.name if success else "",
        "compiledAt": utc_now(),
        "elapsedSeconds": round(total_elapsed, 2),
        "errors": errors,
        "warnings": warnings,
        "log": full_log[-25000:],
    }
    store.save_compile_info(project_id, info)
    return info


# ---------------------------------------------------------------------------
# Built-in PyMuPDF (fitz) Academic Preview Compiler (Fallback when no local TeX)
# ---------------------------------------------------------------------------

def _strip_tex_comments(line):
    out = []
    escaped = False
    for ch in line:
        if ch == "%" and not escaped:
            break
        escaped = (ch == "\\") and not escaped
        out.append(ch)
    return "".join(out)


def _clean_inline_latex(text):
    """Convert common inline LaTeX markup to readable academic HTML/plain text."""
    s = str(text or "")
    s = re.sub(r"\\label\{[^}]*\}", "", s)
    s = re.sub(r"\\cite(?:\[[^\]]*\])?\{([^}]*)\}", lambda m: f"[{m.group(1)}]", s)
    s = re.sub(r"\\(?:eq)?ref\{([^}]*)\}", lambda m: f"({m.group(1)})", s)
    s = re.sub(r"\\url\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", s)
    s = s.replace("~", " ").replace("``", "“").replace("''", "”").replace("---", "—").replace("--", "–")
    s = s.replace("\\%", "%").replace("\\_", "_").replace("\\&", "&").replace("\\$", "$")

    # Escape HTML before turning formatting commands into HTML tags
    s = html.escape(s)
    # Apply formatting tags iteratively for nested braces
    for _ in range(3):
        s = re.sub(r"\\textbf\{([^{}]*)\}", r"<b>\1</b>", s)
        s = re.sub(r"\\(?:emph|textit)\{([^{}]*)\}", r"<i>\1</i>", s)
        s = re.sub(r"\\texttt\{([^{}]*)\}", r"<span style='font-family:monospace;background:#f2f3f1;padding:0 2px;'>\1</span>", s)
        s = re.sub(r"\\underline\{([^{}]*)\}", r"<u>\1</u>", s)
        s = re.sub(r"\\textcolor\{[^}]*\}\{([^{}]*)\}", r"\1", s)

    # Pretty-print inline math $...$
    def _fmt_math(m):
        expr = m.group(1)
        expr = expr.replace("\\alpha", "α").replace("\\beta", "β").replace("\\gamma", "γ")
        expr = expr.replace("\\theta", "θ").replace("\\lambda", "λ").replace("\\sigma", "σ")
        expr = expr.replace("\\mu", "μ").replace("\\pi", "π").replace("\\Delta", "Δ")
        expr = expr.replace("\\Sigma", "Σ").replace("\\Omega", "Ω").replace("\\infty", "∞")
        expr = expr.replace("\\times", "×").replace("\\cdot", "·").replace("\\leq", "≤").replace("\\geq", "≥")
        expr = expr.replace("\\neq", "≠").replace("\\approx", "≈").replace("\\in", "∈").replace("\\sum", "∑")
        expr = expr.replace("\\rightarrow", "→").replace("\\to", "→").replace("\\nabla", "∇")
        expr = re.sub(r"\\mathbb\{([A-Z])\}", r"\1", expr)
        expr = re.sub(r"\\mathcal\{([A-Z])\}", r"\1", expr)
        expr = re.sub(r"\\mathbf\{([^}]*)\}", r"<b>\1</b>", expr)
        expr = re.sub(r"\\text\{([^}]*)\}", r"\1", expr)
        expr = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", expr)
        return f"<i style='color:#1d3557;'>{expr}</i>"

    s = re.sub(r"\$([^$]+)\$", _fmt_math, s)
    s = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\[a-zA-Z]+\*?", "", s)
    s = s.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", s).strip()


def _parse_tex_blocks(src_dir, main_tex):
    """Parse LaTeX source (expanding \\input/\\include) into structured blocks with exact file+line spans."""
    src_dir = Path(src_dir)
    blocks = []
    meta = {"title": "", "author": "", "date": ""}
    visited = set()

    def collect_lines(rel_path):
        norm = rel_path.replace("\\", "/")
        if not norm.endswith(".tex"):
            if (src_dir / f"{norm}.tex").exists():
                norm = f"{norm}.tex"
        fpath = src_dir / norm
        if not fpath.exists() or norm in visited:
            return []
        visited.add(norm)
        raw_lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
        expanded = []
        for lineno, raw in enumerate(raw_lines, start=1):
            stripped = _strip_tex_comments(raw)
            inc = INPUT_CMD_RE.search(stripped)
            if inc:
                target = inc.group(1).strip()
                base_parent = Path(norm).parent
                cand = (base_parent / target).as_posix() if (src_dir / base_parent / f"{target}.tex").exists() or (src_dir / base_parent / target).exists() else target
                sub = collect_lines(cand)
                if sub:
                    expanded.extend(sub)
                    continue
            expanded.append((norm, lineno, stripped))
        return expanded

    all_lines = collect_lines(main_tex)
    full_joined = "\n".join(line for _, _, line in all_lines)
    for key in ("title", "author", "date"):
        m = re.search(rf"\\{key}(?:\[[^\]]*\])?\{{([\s\S]{{1,500}}?)\}}", full_joined)
        if m:
            meta[key] = _clean_inline_latex(m.group(1))

    # Locate \begin{document}
    in_doc = False
    sec_num = 0
    subsec_num = 0
    eq_num = 0
    fig_num = 0

    buf_lines = []
    buf_file = main_tex
    buf_start = 1
    buf_end = 1

    def flush_paragraph():
        nonlocal buf_lines
        if not buf_lines:
            return
        raw_text = " ".join(x.strip() for x in buf_lines if x.strip())
        buf_lines = []
        cleaned = _clean_inline_latex(raw_text)
        if cleaned and not cleaned.startswith("\\"):
            blocks.append({
                "type": "paragraph",
                "html": cleaned,
                "plain": re.sub(r"<[^>]+>", "", cleaned),
                "file": buf_file,
                "lineStart": buf_start,
                "lineEnd": buf_end,
            })

    i = 0
    n = len(all_lines)
    while i < n:
        rel, lineno, line = all_lines[i]
        s = line.strip()
        if not in_doc:
            if "\\begin{document}" in s:
                in_doc = True
                if meta["title"]:
                    blocks.append({"type": "title", "html": meta["title"], "plain": meta["title"], "file": main_tex, "lineStart": 1, "lineEnd": lineno})
                if meta["author"]:
                    blocks.append({"type": "author", "html": meta["author"], "plain": meta["author"], "file": main_tex, "lineStart": 1, "lineEnd": lineno})
            i += 1
            continue

        if "\\end{document}" in s:
            flush_paragraph()
            break

        if not s:
            flush_paragraph()
            i += 1
            continue

        if any(s.startswith(cmd) for cmd in ("\\maketitle", "\\tableofcontents", "\\bibliographystyle", "\\bibliography", "\\newpage", "\\clearpage", "\\vspace", "\\hspace")):
            flush_paragraph()
            i += 1
            continue

        # Abstract environment
        if "\\begin{abstract}" in s:
            flush_paragraph()
            start_l = lineno
            abs_parts = []
            i += 1
            while i < n and "\\end{abstract}" not in all_lines[i][2]:
                abs_parts.append(all_lines[i][2].strip())
                i += 1
            end_l = all_lines[min(i, n - 1)][1]
            cleaned = _clean_inline_latex(" ".join(abs_parts))
            blocks.append({
                "type": "abstract",
                "html": cleaned,
                "plain": re.sub(r"<[^>]+>", "", cleaned),
                "file": rel,
                "lineStart": start_l,
                "lineEnd": end_l,
            })
            i += 1
            continue

        # Display equation environment
        env_eq = re.search(r"\\begin\{(equation|align|gather|multline)\*?\}", s)
        if env_eq or s.startswith("\\[") or s.startswith("$$"):
            flush_paragraph()
            start_l = lineno
            end_tok = f"\\end{{{env_eq.group(1)}" if env_eq else ("\\]" if s.startswith("\\[") else "$$")
            eq_parts = [s]
            if end_tok not in s or (end_tok == "$$" and s.count("$$") < 2):
                i += 1
                while i < n:
                    eq_parts.append(all_lines[i][2].strip())
                    if end_tok in all_lines[i][2]:
                        break
                    i += 1
            end_l = all_lines[min(i, n - 1)][1]
            eq_num += 1
            raw_eq = " ".join(eq_parts)
            raw_eq = re.sub(r"\\(?:begin|end)\{(?:equation|align|gather|multline)\*?\}", "", raw_eq)
            raw_eq = re.sub(r"\\label\{[^}]*\}", "", raw_eq).replace("\\[", "").replace("\\]", "").replace("$$", "").strip()
            pretty_eq = _clean_inline_latex(f"${raw_eq}$")
            blocks.append({
                "type": "equation",
                "number": eq_num,
                "html": pretty_eq,
                "plain": raw_eq,
                "file": rel,
                "lineStart": start_l,
                "lineEnd": end_l,
            })
            i += 1
            continue

        # Figure environment
        if "\\begin{figure" in s:
            flush_paragraph()
            start_l = lineno
            fig_lines = [s]
            i += 1
            while i < n and "\\end{figure" not in all_lines[i][2]:
                fig_lines.append(all_lines[i][2])
                i += 1
            end_l = all_lines[min(i, n - 1)][1]
            joined_fig = "\n".join(fig_lines)
            img_m = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", joined_fig)
            cap_m = re.search(r"\\caption(?:\[[^\]]*\])?\{([\s\S]*?)\}", joined_fig)
            fig_num += 1
            caption = _clean_inline_latex(cap_m.group(1)) if cap_m else f"Figure {fig_num}"
            blocks.append({
                "type": "figure",
                "number": fig_num,
                "image": img_m.group(1).strip() if img_m else "",
                "html": f"<b>Fig. {fig_num}.</b> {caption}",
                "plain": f"Fig. {fig_num}. {re.sub(r'<[^>]+>', '', caption)}",
                "file": rel,
                "lineStart": start_l,
                "lineEnd": end_l,
            })
            i += 1
            continue

        # Itemize / enumerate
        if "\\begin{itemize}" in s or "\\begin{enumerate}" in s:
            flush_paragraph()
            start_l = lineno
            items = []
            i += 1
            while i < n and "\\end{itemize}" not in all_lines[i][2] and "\\end{enumerate}" not in all_lines[i][2]:
                ln = all_lines[i][2].strip()
                if ln.startswith("\\item"):
                    items.append(ln[5:].strip())
                elif items:
                    items[-1] += " " + ln
                i += 1
            end_l = all_lines[min(i, n - 1)][1]
            for idx_item, it in enumerate(items, 1):
                cleaned = _clean_inline_latex(it)
                blocks.append({
                    "type": "list_item",
                    "html": f"• {cleaned}",
                    "plain": re.sub(r"<[^>]+>", "", cleaned),
                    "file": rel,
                    "lineStart": start_l,
                    "lineEnd": end_l,
                })
            i += 1
            continue

        # Section / Subsection
        sec_m = re.match(r"\\(sub)?section\*?\{([\s\S]+?)\}\s*$", s)
        if sec_m:
            flush_paragraph()
            is_sub = bool(sec_m.group(1))
            heading = _clean_inline_latex(sec_m.group(2))
            if not is_sub:
                sec_num += 1
                subsec_num = 0
                label = f"{sec_num}. {heading}" if "*" not in s.split("{")[0] else heading
                blocks.append({"type": "section", "html": label, "plain": heading, "file": rel, "lineStart": lineno, "lineEnd": lineno})
            else:
                subsec_num += 1
                label = f"{sec_num}.{subsec_num} {heading}"
                blocks.append({"type": "subsection", "html": label, "plain": heading, "file": rel, "lineStart": lineno, "lineEnd": lineno})
            i += 1
            continue

        # Skip other environment wrappers gracefully
        if re.match(r"^\\(?:begin|end)\{", s):
            flush_paragraph()
            i += 1
            continue

        # Accumulate paragraph lines
        if not buf_lines:
            buf_file = rel
            buf_start = lineno
        elif rel != buf_file:
            flush_paragraph()
            buf_file = rel
            buf_start = lineno
        buf_end = lineno
        buf_lines.append(s)
        i += 1

    flush_paragraph()
    return blocks


def _compile_builtin_preview(src_dir, build_dir, main_tex, detected):
    """Render a clean academic PDF using PyMuPDF (fitz) + exact synthetic SyncTeX coordinate map."""
    import fitz

    start = time.time()
    src_dir = Path(src_dir)
    build_dir = Path(build_dir)
    stem = Path(main_tex).stem
    out_pdf = build_dir / f"{stem}.pdf"
    out_map = build_dir / f"{stem}.synctex.json"

    blocks = _parse_tex_blocks(src_dir, main_tex)
    doc = fitz.open()
    page_w, page_h = 595.28, 841.89  # A4
    margin_x, margin_top, margin_bottom = 56.0, 56.0, 54.0
    content_w = page_w - 2 * margin_x

    page = doc.new_page(width=page_w, height=page_h)
    y = margin_top
    synctex_entries = []

    def ensure_space(needed_h):
        nonlocal page, y
        if y + needed_h > page_h - margin_bottom:
            page = doc.new_page(width=page_w, height=page_h)
            y = margin_top

    css = """
    body { font-family: "Times New Roman", "SimSun", "Microsoft YaHei", serif; color: #1b1e23; line-height: 1.48; margin: 0; padding: 0; }
    .title { font-size: 17pt; font-weight: bold; text-align: center; line-height: 1.3; }
    .author { font-size: 10.5pt; text-align: center; color: #4b5563; }
    .abstract { font-size: 9.5pt; text-align: justify; background: #f8f9fa; padding: 8px 10px; border-left: 2.5px solid #4776a8; }
    .section { font-size: 12.5pt; font-weight: bold; color: #111827; border-bottom: 0.6px solid #e5e7eb; padding-bottom: 2px; }
    .subsection { font-size: 11pt; font-weight: bold; color: #1f2937; }
    .paragraph { font-size: 10.2pt; text-align: justify; text-indent: 1.5em; }
    .list_item { font-size: 10pt; padding-left: 12px; }
    .equation { font-size: 10.5pt; text-align: center; background: #fafaf8; padding: 6px 8px; }
    .caption { font-size: 9.2pt; color: #374151; text-align: center; }
    """

    for blk in blocks:
        btype = blk["type"]
        if btype == "figure":
            img_rel = blk.get("image", "")
            img_path = None
            if img_rel:
                for ext in ("", ".png", ".jpg", ".jpeg", ".pdf"):
                    cand = src_dir / f"{img_rel}{ext}"
                    if cand.exists() and cand.is_file():
                        img_path = cand
                        break
            fig_h = 160 if img_path else 56
            ensure_space(fig_h + 36)
            y0 = y
            if img_path and img_path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
                img_rect = fitz.Rect(margin_x + 40, y, page_w - margin_x - 40, y + fig_h)
                page.insert_image(img_rect, filename=str(img_path), keep_proportion=True)
                y += fig_h + 6
            else:
                box = fitz.Rect(margin_x + 40, y, page_w - margin_x - 40, y + 48)
                page.draw_rect(box, color=(0.75, 0.78, 0.8), fill=(0.97, 0.97, 0.96), width=0.6)
                page.insert_textbox(box, f"[Figure: {img_rel or 'diagram'}]", fontsize=9, align=1, color=(0.45, 0.48, 0.5))
                y += 54
            cap_html = f"<div class='caption'>{blk['html']}</div>"
            rect_cap = fitz.Rect(margin_x, y, page_w - margin_x, page_h - margin_bottom)
            spare, _ = page.insert_htmlbox(rect_cap, cap_html, css=css)
            used_cap = max(18.0, (page_h - margin_bottom - y) - max(0.0, spare))
            y += used_cap + 10
            synctex_entries.append({
                "page": page.number + 1,
                "x0": margin_x / page_w,
                "y0": y0 / page_h,
                "x1": (page_w - margin_x) / page_w,
                "y1": min(y, page_h - margin_bottom) / page_h,
                "file": blk["file"],
                "lineStart": blk["lineStart"],
                "lineEnd": blk["lineEnd"],
                "snippet": blk["plain"][:200],
            })
            continue

        if btype == "abstract":
            html_snippet = f"<div class='abstract'><b>Abstract — </b>{blk['html']}</div>"
            pad_after = 14
        elif btype == "equation":
            html_snippet = f"<div class='equation'>{blk['html']} &nbsp;&nbsp;&nbsp; ({blk.get('number', '')})</div>"
            pad_after = 10
        else:
            html_snippet = f"<div class='{btype}'>{blk['html']}</div>"
            pad_after = 12 if btype in {"title", "author"} else (7 if btype in {"section", "subsection"} else 8)

        # Estimate height by placing in remaining space; if doesn't fit, start new page
        if btype == "section":
            ensure_space(55)
        else:
            ensure_space(34)

        avail_h = page_h - margin_bottom - y
        rect = fitz.Rect(margin_x, y, page_w - margin_x, page_h - margin_bottom)
        # Dry-test on a scratch page if block might overflow current page
        scratch = fitz.open()
        sp = scratch.new_page(width=page_w, height=page_h)
        spare_test, _ = sp.insert_htmlbox(fitz.Rect(margin_x, 0, page_w - margin_x, page_h - margin_top - margin_bottom), html_snippet, css=css)
        needed_h = (page_h - margin_top - margin_bottom) - max(0.0, spare_test) + 4
        scratch.close()

        if needed_h > avail_h and y > margin_top + 10:
            page = doc.new_page(width=page_w, height=page_h)
            y = margin_top
            rect = fitz.Rect(margin_x, y, page_w - margin_x, page_h - margin_bottom)

        y0 = y
        spare, _ = page.insert_htmlbox(rect, html_snippet, css=css)
        used = max(16.0, (page_h - margin_bottom - y) - max(0.0, spare))
        y += used + pad_after

        synctex_entries.append({
            "page": page.number + 1,
            "x0": margin_x / page_w,
            "y0": y0 / page_h,
            "x1": (page_w - margin_x) / page_w,
            "y1": min(y, page_h - margin_bottom) / page_h,
            "file": blk["file"],
            "lineStart": blk["lineStart"],
            "lineEnd": blk["lineEnd"],
            "snippet": blk["plain"][:200],
        })

    # Add quiet page numbers and subtle preview footer
    for idx_p, pg in enumerate(doc, start=1):
        pg.insert_textbox(
            fitz.Rect(margin_x, page_h - 34, page_w - margin_x, page_h - 16),
            f"— {idx_p} —",
            fontsize=8.5,
            align=1,
            color=(0.48, 0.5, 0.52),
        )

    doc.save(str(out_pdf))
    doc.close()

    out_map.write_text(json.dumps({"mainTex": main_tex, "entries": synctex_entries}, ensure_ascii=False, indent=2), encoding="utf-8")

    notice = (
        "未在本机 PATH 或默认目录检测到 TeX Live / MiKTeX / Tectonic，已自动使用内置 PyMuPDF 学术预览引擎生成 PDF 与精确源码映射。\n"
        "如需完整 LaTeX 排版（BibTeX、TikZ、期刊模板等），请安装 MiKTeX / TeX Live / Tectonic 并在「设置 -> 编译引擎」中指定 bin 目录。"
        if not detected.get("hasLocalTex")
        else "已使用内置快速预览引擎生成 PDF 与源码行号映射（可在「编译与日志」或「设置」中切换本地 TeX 引擎）。"
    )
    return {
        "status": "success",
        "engineUsed": "builtin_preview",
        "isFallbackPreview": not detected.get("hasLocalTex"),
        "hasSyncTex": True,
        "mainTex": main_tex,
        "pdfFile": out_pdf.name,
        "compiledAt": utc_now(),
        "elapsedSeconds": round(time.time() - start, 2),
        "errors": [],
        "warnings": [{"file": main_tex, "line": 0, "message": "当前处于内置预览模式；安装 TeX Live / MiKTeX / Tectonic 后可启用原生 TeX 编译。"}] if not detected.get("hasLocalTex") else [],
        "log": notice + f"\n\n已解析 {len(blocks)} 个结构化 LaTeX 区块并生成 {len(synctex_entries)} 条源码位置映射。",
    }
