"""Independent local Git repository management for each MarkToTeX project."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_LATEX_GITIGNORE = """# LaTeX build artifacts
*.aux
*.bbl
*.blg
*.bcf
*.fls
*.fdb_latexmk
*.lof
*.lot
*.log
*.nav
*.out
*.run.xml
*.snm
*.synctex.gz
*.synctex(busy)
*.toc
*.vrb
*.idx
*.ilg
*.ind
*.acn
*.acr
*.alg
*.glg
*.glo
*.gls
*.ist
*.xdv
_minted-*/
.latexlantern_build/

# OS / editor noise
.DS_Store
Thumbs.db
"""

_GIT_ENV_STRIP_KEYS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)


def find_git_executable():
    """Return path to local git executable, or None if unavailable."""
    found = shutil.which("git")
    if found:
        return found
    if sys.platform == "win32":
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        candidates = (
            Path(prog_files) / "Git" / "cmd" / "git.exe",
            Path(prog_files_x86) / "Git" / "cmd" / "git.exe",
            Path(r"D:\Git\cmd\git.exe"),
            Path(r"C:\Git\cmd\git.exe"),
        )
        for cand in candidates:
            if cand.exists() and cand.is_file():
                return str(cand)
    return None


def _clean_git_env():
    env = os.environ.copy()
    for key in _GIT_ENV_STRIP_KEYS:
        env.pop(key, None)
    return env


def _run_git(git_exe, cwd, args, timeout=30):
    kwargs = {
        "cwd": str(cwd),
        "env": _clean_git_env(),
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run([git_exe, *args], **kwargs)


def _has_git_config(git_exe, cwd, key):
    proc = _run_git(git_exe, cwd, ["config", "--get", key])
    return proc.returncode == 0 and bool((proc.stdout or "").strip())


def ensure_project_git_repo(src_dir, project_title="", initial_commit=True):
    """Ensure `src_dir` has its own independent local Git repository.

    Creates `.git` inside `src_dir` (never affecting any parent repository),
    adds a default LaTeX `.gitignore` if missing, and records an initial commit
    when the repository has no commits yet.
    """
    src_path = Path(src_dir)
    if not src_path.exists() or not src_path.is_dir():
        return {"ok": False, "initialized": False, "error": f"源码目录不存在：{src_path}"}

    git_exe = find_git_executable()
    if not git_exe:
        return {"ok": False, "initialized": False, "error": "未检测到本地 git 可执行文件。"}

    git_dir = src_path / ".git"
    created_now = False

    try:
        needs_init = not git_dir.exists()
        if not needs_init:
            top_proc = _run_git(git_exe, src_path, ["rev-parse", "--show-toplevel"])
            if top_proc.returncode != 0:
                needs_init = True
            else:
                try:
                    top_path = Path((top_proc.stdout or "").strip()).resolve()
                    if top_path != src_path.resolve():
                        needs_init = True
                except OSError:
                    needs_init = True

        if needs_init:
            proc = _run_git(git_exe, src_path, ["init", "-b", "main"])
            if proc.returncode != 0:
                # Fallback for Git < 2.28 that lacks `init -b`
                proc = _run_git(git_exe, src_path, ["init"])
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "").strip()
                    return {"ok": False, "initialized": False, "error": err or "git init 失败"}
            created_now = True

        # Verify whether HEAD already points to a commit
        head_proc = _run_git(git_exe, src_path, ["rev-parse", "--verify", "HEAD"])
        has_head = head_proc.returncode == 0

        # Only add default .gitignore for newly created or unborn repos so existing repos stay clean
        gitignore_path = src_path / ".gitignore"
        if (created_now or not has_head) and not gitignore_path.exists():
            gitignore_path.write_text(DEFAULT_LATEX_GITIGNORE, encoding="utf-8", newline="\n")

        committed_now = False
        if initial_commit and not has_head:
            # Ensure commit identity exists locally if user has no global git config
            if not _has_git_config(git_exe, src_path, "user.name"):
                _run_git(git_exe, src_path, ["config", "user.name", "MarkToTeX"])
            if not _has_git_config(git_exe, src_path, "user.email"):
                _run_git(git_exe, src_path, ["config", "user.email", "local@marktotex.local"])

            add_proc = _run_git(git_exe, src_path, ["add", "-A"])
            if add_proc.returncode != 0:
                err = (add_proc.stderr or add_proc.stdout or "").strip()
                return {
                    "ok": False,
                    "initialized": True,
                    "createdNow": created_now,
                    "error": err or "git add 失败",
                }

            # Check if anything is staged before committing
            diff_proc = _run_git(git_exe, src_path, ["diff", "--cached", "--quiet"])
            if diff_proc.returncode == 1:
                clean_title = str(project_title or "").replace("\r", " ").replace("\n", " ").strip()
                msg = f"Initial commit: {clean_title}" if clean_title else "Initial commit"
                commit_proc = _run_git(git_exe, src_path, ["commit", "-m", msg])
                if commit_proc.returncode != 0:
                    err = (commit_proc.stderr or commit_proc.stdout or "").strip()
                    return {
                        "ok": False,
                        "initialized": True,
                        "createdNow": created_now,
                        "error": err or "git commit 失败",
                    }
                committed_now = True
                head_proc = _run_git(git_exe, src_path, ["rev-parse", "--verify", "HEAD"])
                has_head = head_proc.returncode == 0

        branch_proc = _run_git(git_exe, src_path, ["symbolic-ref", "--short", "HEAD"])
        branch = (branch_proc.stdout or "").strip() if branch_proc.returncode == 0 else ""
        head_sha = (head_proc.stdout or "").strip() if has_head else ""

        return {
            "ok": True,
            "initialized": True,
            "createdNow": created_now,
            "committedNow": committed_now,
            "repoDir": str(src_path.resolve()),
            "branch": branch,
            "head": head_sha,
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "initialized": git_dir.exists(), "error": str(exc)}


def ensure_all_projects_git_repos(store, force_check=False):
    """Ensure every existing project under `store.projects_dir` has its own local git repo."""
    results = {}
    db = store._load_db()
    projects_meta = db.get("projects", {}) if isinstance(db, dict) else {}

    seen_ids = set()
    for pid, meta in projects_meta.items():
        seen_ids.add(pid)
        src_dir = store.source_dir(pid)
        if not src_dir.exists() or not src_dir.is_dir():
            continue
        if not force_check and (src_dir / ".git").exists():
            continue
        title = meta.get("title") or meta.get("paperTitle") or pid
        results[pid] = ensure_project_git_repo(src_dir, project_title=title)

    # Also cover any project directories present on disk even if missing from db
    if store.projects_dir.exists():
        for child in sorted(store.projects_dir.iterdir()):
            if not child.is_dir() or child.name in seen_ids:
                continue
            src_dir = child / "src"
            if not src_dir.exists() or not src_dir.is_dir():
                continue
            if not force_check and (src_dir / ".git").exists():
                continue
            results[child.name] = ensure_project_git_repo(src_dir, project_title=child.name)

    return results
