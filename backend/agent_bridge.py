"""Bridge to run LangGraph agents in the configured Python runtime via JSON-lines stdio."""

import json
import os
import queue
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path
from time import monotonic

DEFAULT_PAPER_LANTERN_DIR = Path(os.environ.get("PAPER_LANTERN_DIR", r"E:\openmoonlight"))
CODE_ROOT = Path(__file__).resolve().parents[1]


def _has_inprocess_langgraph():
    try:
        import langgraph.graph  # noqa: F401
        return True
    except ImportError:
        return False


def resolve_agent_python(base_dir, paper_lantern_dir=None):
    """Locate a Python executable that has LangGraph installed (reusing OpenMoonlight's venv if available)."""
    configured = os.environ.get(
        "MARK_TO_TEX_AGENT_PYTHON",
        os.environ.get("LATEX_LANTERN_AGENT_PYTHON", ""),
    ).strip()
    if configured:
        path = Path(configured).expanduser().resolve()
        if not path.is_file():
            raise ValueError("LangGraph 运行环境不可用，请检查 MARK_TO_TEX_AGENT_PYTHON 配置。")
        return str(path)

    base = Path(base_dir).resolve()
    pl_dir = Path(paper_lantern_dir or DEFAULT_PAPER_LANTERN_DIR)

    candidates = [
        base / ".cache" / "agent-venv" / "Scripts" / "python.exe",
        base / ".cache" / "agent-venv" / "bin" / "python",
        base / ".venv" / "Scripts" / "python.exe",
        base / ".venv" / "bin" / "python",
        pl_dir / ".cache" / "reading-agent-venv" / "Scripts" / "python.exe",
        pl_dir / ".cache" / "reading-agent-venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    return sys.executable


def langgraph_runtime_info(base_dir, paper_lantern_dir=None):
    in_process = _has_inprocess_langgraph()
    try:
        py_exe = sys.executable if in_process else resolve_agent_python(base_dir, paper_lantern_dir)
    except ValueError:
        py_exe = ""
    return {
        "inProcess": in_process,
        "agentPython": py_exe,
        "available": in_process or (bool(py_exe) and py_exe != sys.executable),
    }


def run_agent_worker(
    base_dir,
    payload,
    module,
    *,
    status="正在启动 LangGraph 修改 Agent…",
    timeout=600,
    paper_lantern_dir=None,
):
    """Run a JSON-lines stdio worker without passing credentials in CLI arguments."""
    python_exe = resolve_agent_python(base_dir, paper_lantern_dir=paper_lantern_dir)
    sub_env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    existing_py_path = sub_env.get("PYTHONPATH", "")
    sub_env["PYTHONPATH"] = f"{CODE_ROOT}{os.pathsep}{existing_py_path}" if existing_py_path else str(CODE_ROOT)
    process = subprocess.Popen(
        [python_exe, "-X", "utf8", "-m", module],
        cwd=str(CODE_ROOT),
        env=sub_env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    events = queue.Queue(maxsize=512)
    stderr_tail = deque(maxlen=40)
    stopped = threading.Event()

    def collect_stdout():
        try:
            for line in process.stdout:
                while not stopped.is_set():
                    try:
                        events.put(line, timeout=0.2)
                        break
                    except queue.Full:
                        continue
                if stopped.is_set():
                    break
        finally:
            try:
                process.stdout.close()
            except OSError:
                pass
            while not stopped.is_set():
                try:
                    events.put(None, timeout=0.2)
                    break
                except queue.Full:
                    continue

    def collect_stderr():
        try:
            for line in process.stderr:
                text = line.strip()
                if text:
                    stderr_tail.append(text)
        finally:
            try:
                process.stderr.close()
            except OSError:
                pass

    stdout_thread = threading.Thread(target=collect_stdout, daemon=True)
    stderr_thread = threading.Thread(target=collect_stderr, daemon=True)

    try:
        stdout_thread.start()
        stderr_thread.start()
        json.dump(payload, process.stdin, ensure_ascii=False)
        process.stdin.close()

        yield {"type": "status", "detail": status}
        started = monotonic()
        while monotonic() - started < timeout:
            try:
                line = events.get(timeout=1.0)
            except queue.Empty:
                yield {"type": "heartbeat"}
                continue

            if line is None:
                detail = " | ".join(list(stderr_tail)[-5:])
                hint = f"（{detail[:300]}）" if detail else ""
                raise RuntimeError(f"LangGraph 修改 Agent 意外退出{hint}，请检查运行环境。")

            text = line.strip()
            if not text:
                continue
            try:
                event = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue

            if event.get("type") == "error" or event.get("error"):
                err_msg = event.get("error") or event.get("detail") or "LangGraph 修改 Agent 执行失败。"
                err_code = event.get("errorCode") or ""
                exc = RuntimeError(err_msg)
                exc.error_code = err_code  # type: ignore[attr-defined]
                raise exc
            if event.get("type") == "done" or event.get("done"):
                return
            yield event

        raise RuntimeError("LangGraph 修改 Agent 运行超时，请分批处理批注或重试。")
    finally:
        stopped.set()
        if process.stdin and not process.stdin.closed:
            try:
                process.stdin.close()
            except OSError:
                pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        stdout_thread.join(timeout=2)
        stderr_thread.join(timeout=2)
