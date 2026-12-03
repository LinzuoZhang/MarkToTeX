"""PDF box text/thumbnail extraction and SyncTeX + fuzzy LaTeX source reverse lookup."""

import base64
import difflib
import gzip
import json
import re
from pathlib import Path


def extract_pdf_region(pdf_path, page_number, rect, *, include_thumbnail=True):
    """Extract text and cropped PNG thumbnail from a normalized box rect {x, y, w, h} on 1-based page."""
    import fitz

    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError("尚未生成 PDF，请先编译工程。")

    doc = fitz.open(str(pdf_path))
    try:
        idx = max(0, min(len(doc) - 1, int(page_number) - 1))
        page = doc[idx]
        pw, ph = page.rect.width, page.rect.height
        x0 = max(0.0, min(1.0, float(rect.get("x", 0.0)))) * pw
        y0 = max(0.0, min(1.0, float(rect.get("y", 0.0)))) * ph
        x1 = max(x0 + 2.0, min(pw, (float(rect.get("x", 0.0)) + float(rect.get("w", 0.1))) * pw))
        y1 = max(y0 + 2.0, min(ph, (float(rect.get("y", 0.0)) + float(rect.get("h", 0.05))) * ph))
        clip = fitz.Rect(x0, y0, x1, y1)

        # Slightly expand clip by 3pt to catch edge glyphs cleanly
        text_clip = fitz.Rect(max(0, x0 - 3), max(0, y0 - 3), min(pw, x1 + 3), min(ph, y1 + 3))
        extracted = page.get_text("text", clip=text_clip).strip()
        extracted = re.sub(r"[ \t]+\n", "\n", extracted)
        extracted = re.sub(r"\n{3,}", "\n\n", extracted)

        thumb_b64 = ""
        if include_thumbnail:
            pad_clip = fitz.Rect(max(0, x0 - 6), max(0, y0 - 6), min(pw, x1 + 6), min(ph, y1 + 6))
            zoom = min(2.0, 560.0 / max(1.0, pad_clip.width))
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat, clip=pad_clip, alpha=False)
            thumb_b64 = "data:image/png;base64," + base64.b64encode(pix.tobytes("png")).decode("ascii")

        return {
            "page": idx + 1,
            "extractedText": extracted,
            "thumbnailBase64": thumb_b64,
            "pdfPointsRect": {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "pageWidth": pw, "pageHeight": ph},
        }
    finally:
        doc.close()


def _parse_real_synctex_gz(synctex_gz_path, page_number, pts_rect, src_dir):
    """Pure-Python SyncTeX reverse lookup from .synctex.gz for a box in PDF points."""
    try:
        raw = gzip.open(synctex_gz_path, "rt", encoding="utf-8", errors="replace").read()
    except OSError:
        return None

    unit = 1.0
    mag = 1000.0
    inputs = {}
    in_target_page = False
    hits = []

    x0, y0, x1, y1 = pts_rect["x0"], pts_rect["y0"], pts_rect["x1"], pts_rect["y1"]
    node_re = re.compile(r"^[hvxkg\$](\d+),(\d+):(-?\d+),(-?\d+)")

    for line in raw.splitlines():
        if line.startswith("Unit:"):
            try:
                unit = float(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("Magnification:"):
            try:
                mag = float(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("Input:"):
            parts = line.split(":", 2)
            if len(parts) == 3:
                inputs[parts[1]] = parts[2].strip()
        elif line.startswith("{"):
            try:
                pnum = int(line[1:].strip())
                in_target_page = (pnum == page_number)
            except ValueError:
                pass
        elif line.startswith("}") and in_target_page:
            break
        elif in_target_page:
            m = node_re.match(line)
            if not m:
                continue
            tag, lineno_s, rx_s, ry_s = m.groups()
            scale = (unit * mag) / (65536.0 * 1000.0)
            px = int(rx_s) * scale
            py = int(ry_s) * scale
            if (x0 - 16) <= px <= (x1 + 16) and (y0 - 14) <= py <= (y1 + 14):
                fname = inputs.get(tag, "")
                if fname:
                    hits.append((fname, int(lineno_s)))

    if not hits:
        return None

    # Resolve filenames relative to src_dir and pick most frequent file
    src_dir = Path(src_dir)
    by_file = {}
    for raw_f, lno in hits:
        norm = raw_f.replace("\\", "/")
        rel = ""
        # Match against actual project .tex files by suffix
        for candidate in src_dir.rglob("*.tex"):
            crel = candidate.relative_to(src_dir).as_posix()
            if norm.endswith("/" + crel) or norm == crel or Path(norm).name == candidate.name:
                rel = crel
                break
        if rel:
            by_file.setdefault(rel, []).append(lno)

    if not by_file:
        return None

    best_file, line_nums = max(by_file.items(), key=lambda kv: len(kv[1]))
    return {
        "sourceFile": best_file,
        "sourceLineStart": min(line_nums),
        "sourceLineEnd": max(line_nums),
        "sourceConfidence": "synctex",
    }


def _lookup_synthetic_synctex(synctex_json_path, page_number, rect):
    if not Path(synctex_json_path).exists():
        return None
    try:
        data = json.loads(Path(synctex_json_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    rx0 = float(rect.get("x", 0.0))
    ry0 = float(rect.get("y", 0.0))
    rx1 = rx0 + float(rect.get("w", 0.1))
    ry1 = ry0 + float(rect.get("h", 0.05))

    overlaps = []
    for entry in data.get("entries", []):
        if int(entry.get("page", 0)) != int(page_number):
            continue
        ix0 = max(rx0, float(entry.get("x0", 0.0)))
        iy0 = max(ry0, float(entry.get("y0", 0.0)))
        ix1 = min(rx1, float(entry.get("x1", 1.0)))
        iy1 = min(ry1, float(entry.get("y1", 1.0)))
        if ix1 > ix0 and iy1 > iy0:
            area = (ix1 - ix0) * (iy1 - iy0)
            overlaps.append((area, entry))
    if not overlaps:
        return None
    # Group overlaps by file and pick highest overlap area file
    by_file = {}
    for area, entry in overlaps:
        f = entry.get("file", "")
        by_file.setdefault(f, []).append((area, entry))
    best_file, items = max(by_file.items(), key=lambda kv: sum(a for a, _ in kv[1]))
    starts = [int(e["lineStart"]) for _, e in items if e.get("lineStart")]
    ends = [int(e["lineEnd"]) for _, e in items if e.get("lineEnd")]
    return {
        "sourceFile": best_file,
        "sourceLineStart": min(starts) if starts else 1,
        "sourceLineEnd": max(ends) if ends else 1,
        "sourceConfidence": "synctex",
    }


def _normalize_for_match(text):
    s = re.sub(r"%.*", "", str(text or ""))
    s = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", s)
    s = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", " ", s).lower()
    return re.sub(r"\s+", " ", s).strip()


def _fuzzy_match_tex_source(src_dir, extracted_text, fallback_main_tex=""):
    query = _normalize_for_match(extracted_text)
    if len(query) < 6:
        return {
            "sourceFile": fallback_main_tex,
            "sourceLineStart": 0,
            "sourceLineEnd": 0,
            "sourceConfidence": "none",
        }
    query_tokens = set(query.split())
    best = (0.0, fallback_main_tex, 0, 0)

    for tex_path in sorted(Path(src_dir).rglob("*.tex")):
        rel = tex_path.relative_to(src_dir).as_posix()
        lines = tex_path.read_text(encoding="utf-8", errors="replace").splitlines()
        # Split into paragraph chunks with line numbers
        chunks = []
        cur = []
        start_l = 1
        for idx, raw in enumerate(lines, start=1):
            if not raw.strip():
                if cur:
                    chunks.append((start_l, idx - 1, "\n".join(cur)))
                    cur = []
            else:
                if not cur:
                    start_l = idx
                cur.append(raw)
        if cur:
            chunks.append((start_l, len(lines), "\n".join(cur)))

        for l_start, l_end, block_text in chunks:
            norm = _normalize_for_match(block_text)
            if not norm:
                continue
            if query in norm or norm in query:
                score = 0.95
            else:
                toks = set(norm.split())
                overlap = len(query_tokens & toks) / max(1, min(len(query_tokens), len(toks)))
                seq = difflib.SequenceMatcher(None, query[:350], norm[:500]).ratio()
                score = 0.6 * overlap + 0.4 * seq
            if score > best[0]:
                best = (score, rel, l_start, l_end)

    if best[0] >= 0.35:
        return {
            "sourceFile": best[1],
            "sourceLineStart": best[2],
            "sourceLineEnd": best[3],
            "sourceConfidence": "fuzzy" if best[0] < 0.75 else "high",
        }
    return {
        "sourceFile": fallback_main_tex,
        "sourceLineStart": 0,
        "sourceLineEnd": 0,
        "sourceConfidence": "low",
    }


def locate_box_in_source(store, project_id, page_number, rect, *, include_thumbnail=True):
    """Extract PDF region + reverse-map to exact .tex file and line numbers."""
    project = store.get_project(project_id)
    pdf_path = store.get_compiled_pdf_path(project_id)
    if not pdf_path or not pdf_path.exists():
        raise FileNotFoundError("工程尚未编译出 PDF，请先点击「编译 PDF」。")

    extracted = extract_pdf_region(pdf_path, page_number, rect, include_thumbnail=include_thumbnail)
    src_dir = store.source_dir(project_id)
    build_dir = store.build_dir(project_id)
    stem = pdf_path.stem

    location = None
    synctex_gz = build_dir / f"{stem}.synctex.gz"
    synctex_json = build_dir / f"{stem}.synctex.json"

    if synctex_gz.exists():
        location = _parse_real_synctex_gz(synctex_gz, extracted["page"], extracted["pdfPointsRect"], src_dir)
    if not location and synctex_json.exists():
        location = _lookup_synthetic_synctex(synctex_json, extracted["page"], rect)
    if not location:
        location = _fuzzy_match_tex_source(src_dir, extracted["extractedText"], fallback_main_tex=project.get("mainTex", ""))

    return {
        "page": extracted["page"],
        "extractedText": extracted["extractedText"],
        "thumbnailBase64": extracted["thumbnailBase64"],
        **location,
    }
