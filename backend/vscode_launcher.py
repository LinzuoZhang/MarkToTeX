"""Locate and launch Visual Studio Code for a MarkToTeX project."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from backend.project_git import ensure_project_git_repo
from backend.project_store import normalize_rel_path


def _windows_registry_vscode_exe():
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None

    roots = (
        (winreg.HKEY_CURRENT_USER, r"Software\Classes\vscode\shell\open\command"),
        (winreg.HKEY_CLASSES_ROOT, r"vscode\shell\open\command"),
    )
    for hive, subkey in roots:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                raw, _ = winreg.QueryValueEx(key, "")
        except OSError:
            continue
        if not isinstance(raw, str) or not raw.strip():
            continue
        m = re.match(r'^\s*"([^"]+)"', raw)
        candidate = m.group(1) if m else raw.strip().split()[0]
        p = Path(candidate)
        if p.exists() and p.is_file():
            return p
    return None


def find_vscode_executable():
    """Return (kind, path_or_app) for launching VS Code, or None if not found."""
    env_override = os.environ.get("VSCODE_PATH", "").strip().strip('"')
    if env_override:
        p = Path(env_override)
        if p.exists() and p.is_file():
            kind = "cmd" if p.suffix.lower() in {".cmd", ".bat"} else "exe"
            return (kind, str(p))

    for name in ("code", "code.cmd", "code-insiders", "code-insiders.cmd"):
        found = shutil.which(name)
        if not found:
            continue
        p = Path(found)
        if sys.platform == "win32" and p.suffix.lower() in {".cmd", ".bat"}:
            # Prefer sibling Code.exe to avoid flashing a cmd window
            for exe_name in ("Code.exe", "Code - Insiders.exe"):
                sibling = p.parent.parent / exe_name
                if sibling.exists() and sibling.is_file():
                    return ("exe", str(sibling))
            return ("cmd", str(p))
        return ("exe", str(p))

    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        candidates = [
            Path(local_app) / "Programs" / "Microsoft VS Code" / "Code.exe" if local_app else None,
            Path(prog_files) / "Microsoft VS Code" / "Code.exe",
            Path(prog_files_x86) / "Microsoft VS Code" / "Code.exe",
            Path(local_app) / "Programs" / "Microsoft VS Code Insiders" / "Code - Insiders.exe" if local_app else None,
        ]
        for cand in candidates:
            if cand and cand.exists() and cand.is_file():
                return ("exe", str(cand))
        reg_exe = _windows_registry_vscode_exe()
        if reg_exe:
            return ("exe", str(reg_exe))
    elif sys.platform == "darwin":
        for app_bin in (
            Path("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"),
            Path.home() / "Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
        ):
            if app_bin.exists() and app_bin.is_file():
                return ("exe", str(app_bin))
        if Path("/Applications/Visual Studio Code.app").exists():
            return ("open_mac", "Visual Studio Code")
    else:
        for cand in (Path("/usr/bin/code"), Path("/usr/local/bin/code"), Path("/snap/bin/code")):
            if cand.exists() and cand.is_file():
                return ("exe", str(cand))

    return None


def open_project_in_vscode(store, project_id, rel_file=""):
    """Launch VS Code pointing to the project's LaTeX source directory (and optional file)."""
    project = store.get_project(project_id)
    src_dir = store.source_dir(project_id).resolve()
    if not src_dir.exists() or not src_dir.is_dir():
        raise FileNotFoundError("工程源码目录不存在。")
    if not (src_dir / ".git").exists():
        ensure_project_git_repo(src_dir, project_title=project.get("title") or project_id)

    target_file = None
    candidate_rel = str(rel_file or "").strip() or str(project.get("mainTex") or "").strip()
    if candidate_rel:
        try:
            norm_rel = normalize_rel_path(candidate_rel)
            cand_path = (src_dir / norm_rel).resolve()
            cand_path.relative_to(src_dir)
            if cand_path.exists() and cand_path.is_file():
                target_file = cand_path
        except ValueError:
            target_file = None

    found = find_vscode_executable()
    if not found:
        raise FileNotFoundError(
            "未检测到本地 VS Code，请确认已安装 VS Code 并将其加入系统 PATH（或设置环境变量 VSCODE_PATH）。"
        )

    kind, exe = found
    targets = [str(src_dir)]
    if target_file:
        targets.append(str(target_file))

    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env.pop("VSCODE_DEV", None)

    if sys.platform == "win32":
        if kind == "cmd":
            subprocess.Popen(
                ["cmd.exe", "/c", exe, *targets],
                cwd=str(src_dir),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            subprocess.Popen(
                [exe, *targets],
                cwd=str(src_dir),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
    elif kind == "open_mac":
        subprocess.Popen(
            ["open", "-a", exe, *targets],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.Popen(
            [exe, *targets],
            cwd=str(src_dir),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    return {
        "ok": True,
        "path": str(src_dir),
        "file": str(target_file) if target_file else "",
        "executable": exe,
    }
