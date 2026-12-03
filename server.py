"""MarkToTeX local HTTP server."""

import base64
import json
import mimetypes
import os
import sys
import traceback
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend.agent_bridge import langgraph_runtime_info
from backend.ai_client import AIResponseError, list_ai_models, test_ai_api
from backend.ai_reviser import ai_fix_compile_errors, apply_proposed_edits, run_ai_revision
from backend.config_store import import_paper_lantern_ai_config, load_config, public_config, save_config
from backend.latex_compiler import compile_project, detect_latex_engines
from backend.project_store import ProjectStore
from backend.synctex_mapper import locate_box_in_source
from backend.vscode_launcher import open_project_in_vscode

mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/woff2", ".woff2")

DEFAULT_PORT = int(os.environ.get("PORT", "8090"))
APP_NAME = "MarkToTeX"
PAPER_LANTERN_DIR = Path(os.environ.get("PAPER_LANTERN_DIR", r"E:\openmoonlight"))
MAX_REQUEST_BYTES = 120 * 1024 * 1024

STORE = ProjectStore(BASE_DIR)


class MarkToTeXHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class MarkToTeXHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def log_message(self, format_str, *args):
        if os.environ.get("MARK_TO_TEX_QUIET", os.environ.get("LATEX_LANTERN_QUIET")) == "1":
            return
        super().log_message(format_str, *args)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def _send_json(self, data, status=HTTPStatus.OK):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data, content_type, filename="", inline=True):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            disp = "inline" if inline else "attachment"
            self.send_header("Content-Disposition", f"{disp}; filename*=UTF-8''{quote(filename)}")
        self.end_headers()
        self.wfile.write(data)

    def _stream_ai_revision(self, pid, payload):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        class _ClientDisconnected(Exception):
            pass

        def send_sse(event):
            if not isinstance(event, dict):
                return
            try:
                if event.get("type") == "heartbeat":
                    self.wfile.write(b": heartbeat\n\n")
                else:
                    line = json.dumps(event, ensure_ascii=False)
                    self.wfile.write(f"data: {line}\n\n".encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError) as exc:
                raise _ClientDisconnected() from exc

        try:
            res = run_ai_revision(
                BASE_DIR,
                STORE,
                pid,
                annotation_ids=payload.get("annotationIds"),
                global_instruction=payload.get("globalInstruction") or "",
                profile_id=payload.get("profileId") or None,
                dry_run=bool(payload.get("dryRun", False)),
                auto_compile=payload.get("autoCompile"),
                on_event=send_sse,
                paper_lantern_dir=PAPER_LANTERN_DIR,
            )
            send_sse({"type": "complete", "result": res})
        except _ClientDisconnected:
            return
        except Exception as exc:
            traceback.print_exc()
            try:
                send_sse({"type": "error", "error": str(exc)})
            except _ClientDisconnected:
                return

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > MAX_REQUEST_BYTES:
            raise ValueError("请求体过大，超出上传限制。")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _query_param(self, parsed, name, default=""):
        vals = parse_qs(parsed.query).get(name)
        return vals[0] if vals else default

    def do_GET(self):
        parsed = urlparse(self.path)
        req_path = parsed.path

        if req_path.startswith("/api/"):
            try:
                self._handle_api_get(req_path, parsed)
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if req_path == "/":
            self.path = "/index.html"
        elif req_path.startswith("/.env") or req_path.startswith("/workspace_projects"):
            self.send_error(HTTPStatus.FORBIDDEN, "Access denied")
            return
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        req_path = parsed.path
        if not req_path.startswith("/api/"):
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        try:
            self._handle_api_post(req_path, parsed)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except AIResponseError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_GATEWAY)
        except Exception as exc:
            traceback.print_exc()
            self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def _handle_api_get(self, req_path, parsed):
        if req_path == "/api/health":
            self._send_json({
                "ok": True,
                "app": APP_NAME,
                "version": "1.1.0",
                "langgraph": langgraph_runtime_info(BASE_DIR, PAPER_LANTERN_DIR),
            })
            return

        if req_path == "/api/settings":
            cfg = load_config(BASE_DIR)
            pub = public_config(cfg)
            tex_bin = cfg.get("latex", {}).get("texBinDir", "")
            pub["latexEngines"] = detect_latex_engines(tex_bin)
            pub["hasPaperLanternConfig"] = (PAPER_LANTERN_DIR / ".env" / "paperlantern_config.json").exists()
            pub["langgraph"] = langgraph_runtime_info(BASE_DIR, PAPER_LANTERN_DIR)
            self._send_json(pub)
            return

        if req_path == "/api/latex/engines":
            custom = self._query_param(parsed, "texBinDir", "")
            if not custom:
                custom = load_config(BASE_DIR).get("latex", {}).get("texBinDir", "")
            self._send_json(detect_latex_engines(custom))
            return

        if req_path == "/api/projects":
            self._send_json(STORE.list_projects())
            return

        if req_path == "/api/project":
            pid = self._query_param(parsed, "id")
            self._send_json(STORE.get_project(pid))
            return

        if req_path == "/api/project/file":
            pid = self._query_param(parsed, "id")
            rel = unquote(self._query_param(parsed, "path"))
            content = STORE.read_source_file(pid, rel)
            self._send_json({"path": rel, "content": content})
            return

        if req_path == "/api/project/pdf":
            pid = self._query_param(parsed, "id")
            pdf_path = STORE.get_compiled_pdf_path(pid)
            if not pdf_path or not pdf_path.exists():
                raise FileNotFoundError("工程尚未编译 PDF。")
            self._send_bytes(pdf_path.read_bytes(), "application/pdf", filename=pdf_path.name, inline=True)
            return

        if req_path == "/api/project/export-zip":
            pid = self._query_param(parsed, "id")
            project = STORE.get_project(pid)
            data = STORE.export_project_zip(pid)
            fname = f"{project.get('title') or pid}.zip"
            self._send_bytes(data, "application/zip", filename=fname, inline=False)
            return

        self._send_json({"error": f"Unknown endpoint: {req_path}"}, status=HTTPStatus.NOT_FOUND)

    def _handle_api_post(self, req_path, parsed):
        if req_path == "/api/settings":
            payload = self._read_json_body()
            saved = save_config(BASE_DIR, payload)
            pub = public_config(saved)
            pub["latexEngines"] = detect_latex_engines(saved.get("latex", {}).get("texBinDir", ""))
            pub["hasPaperLanternConfig"] = (PAPER_LANTERN_DIR / ".env" / "paperlantern_config.json").exists()
            self._send_json(pub)
            return

        if req_path == "/api/settings/import-paper-lantern":
            saved = import_paper_lantern_ai_config(BASE_DIR, PAPER_LANTERN_DIR)
            pub = public_config(saved)
            pub["latexEngines"] = detect_latex_engines(saved.get("latex", {}).get("texBinDir", ""))
            pub["hasPaperLanternConfig"] = True
            self._send_json(pub)
            return

        if req_path == "/api/settings/models":
            payload = self._read_json_body()
            models = list_ai_models(BASE_DIR, payload)
            self._send_json({"models": models})
            return

        if req_path == "/api/settings/test-ai":
            payload = self._read_json_body()
            result = test_ai_api(BASE_DIR, payload)
            self._send_json(result)
            return

        if req_path == "/api/categories":
            payload = self._read_json_body()
            cat = STORE.create_category(payload.get("name", ""))
            self._send_json({"category": cat})
            return

        if req_path == "/api/projects/import-zip":
            payload = self._read_json_body()
            zip_b64 = payload.get("zipBase64", "")
            if not zip_b64:
                raise ValueError("缺少 ZIP 文件内容。")
            zip_bytes = base64.b64decode(zip_b64)
            project = STORE.import_from_zip_bytes(
                zip_bytes,
                filename=payload.get("filename") or "project.zip",
                title=payload.get("title") or "",
                category=payload.get("category") or "drafting",
            )
            if payload.get("autoCompile", True):
                try:
                    compile_project(BASE_DIR, STORE, project["id"])
                    project = STORE.get_project(project["id"])
                except Exception:
                    pass
            self._send_json({"project": project})
            return

        if req_path == "/api/projects/import-files":
            payload = self._read_json_body()
            project = STORE.import_from_files_payload(
                payload.get("files") or [],
                title=payload.get("title") or "",
                category=payload.get("category") or "drafting",
            )
            if payload.get("autoCompile", True):
                try:
                    compile_project(BASE_DIR, STORE, project["id"])
                    project = STORE.get_project(project["id"])
                except Exception:
                    pass
            self._send_json({"project": project})
            return

        if req_path == "/api/projects/import-local":
            payload = self._read_json_body()
            project = STORE.import_from_local_dir(
                payload.get("localDir") or "",
                title=payload.get("title") or "",
                category=payload.get("category") or "drafting",
            )
            if payload.get("autoCompile", True):
                try:
                    compile_project(BASE_DIR, STORE, project["id"])
                    project = STORE.get_project(project["id"])
                except Exception:
                    pass
            self._send_json({"project": project})
            return

        if req_path == "/api/projects/create-demo":
            sample_dir = BASE_DIR / "sample_project"
            if not sample_dir.exists():
                raise FileNotFoundError("未找到内置示例工程目录 sample_project。")
            payload = self._read_json_body()
            project = STORE.import_from_local_dir(
                str(sample_dir),
                title=payload.get("title") or "Adaptive Diffusion Planning for Aerial Robots (示例论文)",
                category=payload.get("category") or "drafting",
                preserve_git=False,
            )
            # Clear sourceLocalPath so edits don't overwrite the template
            STORE.update_project_meta(project["id"], {"sourceLocalPath": ""})
            compile_project(BASE_DIR, STORE, project["id"])
            project = STORE.get_project(project["id"])
            self._send_json({"project": project})
            return

        if req_path == "/api/project/update":
            payload = self._read_json_body()
            pid = payload.get("id")
            project = STORE.update_project_meta(pid, payload)
            self._send_json({"project": project})
            return

        if req_path == "/api/project/delete":
            payload = self._read_json_body()
            STORE.delete_project(payload.get("id"))
            self._send_json({"ok": True})
            return

        if req_path == "/api/project/sync-local":
            payload = self._read_json_body()
            res = STORE.sync_back_to_local_dir(payload.get("id"))
            self._send_json(res)
            return

        if req_path == "/api/project/open-vscode":
            payload = self._read_json_body()
            res = open_project_in_vscode(
                STORE,
                payload.get("id"),
                rel_file=payload.get("file") or "",
            )
            self._send_json(res)
            return

        if req_path == "/api/project/file":
            payload = self._read_json_body()
            pid = payload.get("id")
            rel = payload.get("path")
            content = payload.get("content", "")
            saved_rel = STORE.write_source_file(pid, rel, content)
            compile_res = None
            if payload.get("recompile"):
                compile_res = compile_project(BASE_DIR, STORE, pid)
            self._send_json({"path": saved_rel, "compileResult": compile_res})
            return

        if req_path == "/api/project/compile":
            payload = self._read_json_body()
            pid = payload.get("id")
            compiler_override = payload.get("compiler")
            info = compile_project(BASE_DIR, STORE, pid, compiler_override=compiler_override)
            self._send_json({"compileInfo": info, "project": STORE.get_project(pid)})
            return

        if req_path == "/api/project/locate-box":
            payload = self._read_json_body()
            pid = payload.get("id")
            page = int(payload.get("page") or 1)
            rect = payload.get("rect") or {}
            located = locate_box_in_source(STORE, pid, page, rect, include_thumbnail=bool(payload.get("includeThumbnail", True)))
            self._send_json(located)
            return

        if req_path == "/api/project/annotations/add":
            payload = self._read_json_body()
            pid = payload.get("id")
            ann = dict(payload.get("annotation") or {})
            if not ann.get("sourceFile") or not ann.get("extractedText"):
                try:
                    located = locate_box_in_source(
                        STORE,
                        pid,
                        int(ann.get("page") or 1),
                        ann.get("rect") or {},
                        include_thumbnail=True,
                    )
                    ann.setdefault("extractedText", located.get("extractedText", ""))
                    if not ann.get("extractedText"):
                        ann["extractedText"] = located.get("extractedText", "")
                    if not ann.get("thumbnailBase64"):
                        ann["thumbnailBase64"] = located.get("thumbnailBase64", "")
                    if not ann.get("sourceFile"):
                        ann["sourceFile"] = located.get("sourceFile", "")
                        ann["sourceLineStart"] = located.get("sourceLineStart", 0)
                        ann["sourceLineEnd"] = located.get("sourceLineEnd", 0)
                        ann["sourceConfidence"] = located.get("sourceConfidence", "")
                except Exception:
                    pass
            record = STORE.add_annotation(pid, ann)
            self._send_json({"annotation": record, "annotations": STORE.get_annotations(pid)})
            return

        if req_path == "/api/project/annotations/update":
            payload = self._read_json_body()
            pid = payload.get("id")
            ann_id = payload.get("annotationId")
            updated = STORE.update_annotation(pid, ann_id, payload.get("updates") or {})
            self._send_json({"annotation": updated, "annotations": STORE.get_annotations(pid)})
            return

        if req_path == "/api/project/annotations/delete":
            payload = self._read_json_body()
            pid = payload.get("id")
            ann_id = payload.get("annotationId")
            remaining = STORE.delete_annotation(pid, ann_id)
            self._send_json({"annotations": remaining})
            return

        if req_path == "/api/project/ai-revise":
            payload = self._read_json_body()
            pid = payload.get("id")
            if payload.get("stream"):
                self._stream_ai_revision(pid, payload)
                return
            res = run_ai_revision(
                BASE_DIR,
                STORE,
                pid,
                annotation_ids=payload.get("annotationIds"),
                global_instruction=payload.get("globalInstruction") or "",
                profile_id=payload.get("profileId") or None,
                dry_run=bool(payload.get("dryRun", False)),
                auto_compile=payload.get("autoCompile"),
                paper_lantern_dir=PAPER_LANTERN_DIR,
            )
            self._send_json(res)
            return

        if req_path == "/api/project/ai-apply":
            payload = self._read_json_body()
            pid = payload.get("id")
            res = apply_proposed_edits(
                BASE_DIR,
                STORE,
                pid,
                summary=payload.get("summary") or "",
                edits=payload.get("edits") or [],
                annotation_ids=payload.get("annotationIds") or [],
                annotation_responses=payload.get("annotationResponses") or [],
                global_instruction=payload.get("globalInstruction") or "",
                auto_compile=bool(payload.get("autoCompile", True)),
                agent_meta=payload.get("agentMeta"),
            )
            self._send_json(res)
            return

        if req_path == "/api/project/ai-fix-compile":
            payload = self._read_json_body()
            pid = payload.get("id")
            res = ai_fix_compile_errors(BASE_DIR, STORE, pid, profile_id=payload.get("profileId") or None)
            self._send_json(res)
            return

        if req_path == "/api/project/revision/rollback":
            payload = self._read_json_body()
            pid = payload.get("id")
            rev_id = payload.get("revisionId")
            restored = STORE.rollback_revision(pid, rev_id)
            compile_res = None
            if payload.get("recompile", True):
                compile_res = compile_project(BASE_DIR, STORE, pid)
            self._send_json({
                **restored,
                "compileResult": compile_res,
                "project": STORE.get_project(pid),
            })
            return

        self._send_json({"error": f"Unknown endpoint: {req_path}"}, status=HTTPStatus.NOT_FOUND)


def main():
    port = DEFAULT_PORT
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    host = os.environ.get("HOST", "127.0.0.1")
    server = MarkToTeXHTTPServer((host, port), MarkToTeXHandler)
    print(f"{APP_NAME} server running at http://{host}:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(f"\nShutting down {APP_NAME}...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
