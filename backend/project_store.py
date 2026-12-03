"""LaTeX project storage, file management, annotations, and revision snapshots."""

import base64
import datetime
import difflib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import threading
import uuid
import zipfile
from pathlib import Path

from backend.project_git import ensure_all_projects_git_repos, ensure_project_git_repo

PROJECTS_LOCK = threading.RLock()

IGNORED_DIRS = {".git", "__pycache__", ".vscode", ".idea", "node_modules", ".latexlantern_build"}
IGNORED_BUILD_EXTS = {
    ".aux", ".log", ".out", ".toc", ".lof", ".lot", ".fls", ".fdb_latexmk",
    ".bbl", ".blg", ".bcf", ".run.xml", ".nav", ".snm", ".vrb", ".idx", ".ilg", ".ind",
}
TEXT_EDITABLE_EXTS = {
    ".tex", ".bib", ".cls", ".sty", ".bst", ".def", ".cfg", ".txt", ".md", ".csv", ".json", ".yaml", ".yml",
}
TEX_TITLE_RE = re.compile(r"\\title(?:\[[^\]]*\])?\{([\s\S]{1,300}?)\}")
DOCUMENTCLASS_RE = re.compile(r"\\documentclass\b")


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def clean_name(value, fallback="未命名论文"):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(value or "")).strip(" .")
    return text[:90] or fallback


def make_project_id(seed):
    digest = hashlib.sha1(f"{seed}-{uuid.uuid4().hex}".encode("utf-8")).hexdigest()[:12]
    return f"proj-{digest}"


def read_json(path, fallback):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return fallback


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _handle_remove_readonly(func, path, _exc_info):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def rmtree_safe(path):
    """Remove a directory tree even when Windows read-only .git objects are present."""
    target = Path(path)
    if not target.exists():
        return
    try:
        shutil.rmtree(target, onerror=_handle_remove_readonly)
    except OSError:
        shutil.rmtree(target, ignore_errors=True)


def normalize_rel_path(rel_path):
    cleaned = str(rel_path or "").replace("\\", "/").strip("/")
    parts = [p for p in cleaned.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        raise ValueError("非法的文件路径。")
    return "/".join(parts)


class ProjectStore:
    def __init__(self, root_dir):
        self.root_dir = Path(root_dir)
        self.projects_dir = self.root_dir / "workspace_projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.projects_dir / "projects_db.json"
        ensure_all_projects_git_repos(self)

    def _load_db(self):
        db = read_json(self.db_path, None)
        if not isinstance(db, dict) or not isinstance(db.get("projects"), dict):
            db = {
                "version": 1,
                "categories": [
                    {"id": "all", "name": "全部工程", "system": True},
                    {"id": "drafting", "name": "撰写中", "system": False},
                    {"id": "revising", "name": "审稿修改", "system": False},
                    {"id": "submitted", "name": "已投稿", "system": False},
                ],
                "projects": {},
            }
            write_json(self.db_path, db)
        return db

    def _save_db(self, db):
        write_json(self.db_path, db)

    def project_dir(self, project_id):
        pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(project_id or ""))
        if not pid:
            raise ValueError("无效的工程 ID。")
        return self.projects_dir / pid

    def source_dir(self, project_id):
        return self.project_dir(project_id) / "src"

    def build_dir(self, project_id):
        return self.project_dir(project_id) / "build"

    def revisions_dir(self, project_id):
        return self.project_dir(project_id) / "revisions"

    def annotations_path(self, project_id):
        return self.project_dir(project_id) / "annotations.json"

    def compile_info_path(self, project_id):
        return self.project_dir(project_id) / "compile_info.json"

    def list_projects(self):
        with PROJECTS_LOCK:
            db = self._load_db()
            items = []
            for pid, meta in db["projects"].items():
                pdir = self.project_dir(pid)
                if not pdir.exists():
                    continue
                items.append(self._enrich_summary(pid, meta))
            items.sort(key=lambda x: x.get("updatedAt") or "", reverse=True)
            return {
                "categories": db.get("categories", []),
                "projects": items,
            }

    def _enrich_summary(self, project_id, meta):
        annotations = self.get_annotations(project_id)
        pending = sum(1 for a in annotations if a.get("status", "pending") == "pending")
        compile_info = read_json(self.compile_info_path(project_id), {})
        pdf_path = self.get_compiled_pdf_path(project_id)
        revisions = self.list_revisions(project_id)
        return {
            **meta,
            "id": project_id,
            "annotationCount": len(annotations),
            "pendingAnnotationCount": pending,
            "revisionCount": len(revisions),
            "hasPdf": bool(pdf_path and pdf_path.exists()),
            "hasGitRepo": (self.source_dir(project_id) / ".git").exists(),
            "lastCompileStatus": compile_info.get("status", "never"),
            "lastCompileMode": compile_info.get("engineUsed", ""),
            "lastCompiledAt": compile_info.get("compiledAt", ""),
            "lastCompileErrorCount": len(compile_info.get("errors", [])),
        }

    def get_project(self, project_id):
        with PROJECTS_LOCK:
            db = self._load_db()
            meta = db["projects"].get(project_id)
            if not meta:
                raise FileNotFoundError(f"未找到工程：{project_id}")
            src_dir = self.source_dir(project_id)
            if src_dir.exists() and not (src_dir / ".git").exists():
                ensure_project_git_repo(src_dir, project_title=meta.get("title") or project_id)
            summary = self._enrich_summary(project_id, meta)
            files = self.list_source_files(project_id)
            compile_info = read_json(self.compile_info_path(project_id), {})
            return {
                **summary,
                "files": files,
                "compileInfo": compile_info,
                "annotations": self.get_annotations(project_id),
                "revisions": self.list_revisions(project_id),
            }

    def create_category(self, name):
        name = clean_name(name, fallback="")
        if not name:
            raise ValueError("分类名称不能为空。")
        with PROJECTS_LOCK:
            db = self._load_db()
            cat_id = f"cat-{uuid.uuid4().hex[:8]}"
            db.setdefault("categories", []).append({"id": cat_id, "name": name, "system": False})
            self._save_db(db)
            return {"id": cat_id, "name": name, "system": False}

    def detect_main_tex(self, src_dir):
        src_dir = Path(src_dir)
        tex_files = [
            tf for tf in sorted(src_dir.rglob("*.tex"))
            if not any(part in IGNORED_DIRS for part in tf.relative_to(src_dir).parts)
        ]
        if not tex_files:
            return ""
        # Prefer root-level .tex with \documentclass
        candidates = []
        for tf in tex_files:
            rel = tf.relative_to(src_dir).as_posix()
            depth = len(Path(rel).parts)
            try:
                content = tf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                content = ""
            has_docclass = bool(DOCUMENTCLASS_RE.search(content))
            has_begin_doc = "\\begin{document}" in content
            name_bonus = 0
            low = tf.name.lower()
            if low in {"main.tex", "paper.tex", "manuscript.tex", "root.tex"}:
                name_bonus = 2
            score = (10 if has_docclass else 0) + (5 if has_begin_doc else 0) + name_bonus - depth
            candidates.append((score, rel))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        return candidates[0][1]

    def extract_tex_title(self, src_dir, main_tex):
        if not main_tex:
            return ""
        path = Path(src_dir) / main_tex
        if not path.exists():
            return ""
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""
        m = TEX_TITLE_RE.search(text)
        if not m:
            return ""
        raw_title = m.group(1)
        cleaned = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", raw_title)
        cleaned = re.sub(r"[{}\n\r\t]+", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:140]

    def _register_project(self, project_id, title, category="drafting", compiler="auto", source_local_path=""):
        src_dir = self.source_dir(project_id)
        main_tex = self.detect_main_tex(src_dir)
        detected_title = self.extract_tex_title(src_dir, main_tex)
        final_title = clean_name(title or detected_title, fallback="LaTeX 论文工程")
        now = utc_now()
        meta = {
            "id": project_id,
            "title": final_title,
            "paperTitle": detected_title or final_title,
            "category": category or "drafting",
            "mainTex": main_tex,
            "compiler": compiler or "auto",
            "sourceLocalPath": str(source_local_path or ""),
            "createdAt": now,
            "updatedAt": now,
        }
        with PROJECTS_LOCK:
            db = self._load_db()
            db["projects"][project_id] = meta
            self._save_db(db)
        write_json(self.annotations_path(project_id), [])
        ensure_project_git_repo(src_dir, project_title=final_title)
        return self.get_project(project_id)

    def import_from_zip_bytes(self, zip_bytes, filename="project.zip", title="", category="drafting"):
        project_id = make_project_id(filename)
        src_dir = self.source_dir(project_id)
        src_dir.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                members = [m for m in zf.infolist() if not m.is_dir() and not m.filename.startswith("__MACOSX/")]
                if not members:
                    raise ValueError("ZIP 压缩包为空。")
                # Strip single common top-level directory if present
                top_dirs = {Path(m.filename).parts[0] for m in members if len(Path(m.filename).parts) > 1}
                has_root_files = any(len(Path(m.filename).parts) == 1 for m in members)
                strip_prefix = next(iter(top_dirs)) + "/" if (len(top_dirs) == 1 and not has_root_files) else ""

                for member in members:
                    raw_name = member.filename.replace("\\", "/")
                    if strip_prefix and raw_name.startswith(strip_prefix):
                        raw_name = raw_name[len(strip_prefix):]
                    if not raw_name or raw_name.endswith("/"):
                        continue
                    try:
                        rel = normalize_rel_path(raw_name)
                    except ValueError:
                        continue
                    parts = rel.split("/")
                    is_root_git = len(parts) > 1 and parts[0] == ".git"
                    if not is_root_git and any(p in IGNORED_DIRS or p.startswith(".") for p in parts[:-1]):
                        continue
                    target = src_dir / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src_f, open(target, "wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)
        except Exception:
            rmtree_safe(self.project_dir(project_id))
            raise
        default_title = title or Path(filename).stem
        return self._register_project(project_id, default_title, category=category)

    def import_from_files_payload(self, files, title="", category="drafting"):
        """Import from JSON list of {path, contentBase64} (folder upload via webkitdirectory)."""
        if not isinstance(files, list) or not files:
            raise ValueError("请至少上传一个 LaTeX 文件。")
        project_id = make_project_id(title or "folder")
        src_dir = self.source_dir(project_id)
        src_dir.mkdir(parents=True, exist_ok=True)
        try:
            # Detect shared root folder name
            norm_items = []
            for item in files:
                raw_path = str(item.get("path") or item.get("name") or "").replace("\\", "/").strip("/")
                if not raw_path:
                    continue
                norm_items.append((raw_path, item))
            top_dirs = {p.split("/")[0] for p, _ in norm_items if "/" in p}
            has_root = any("/" not in p for p, _ in norm_items)
            strip_prefix = next(iter(top_dirs)) + "/" if (len(top_dirs) == 1 and not has_root) else ""
            inferred_name = next(iter(top_dirs)) if (len(top_dirs) == 1 and not has_root) else ""

            for raw_path, item in norm_items:
                if strip_prefix and raw_path.startswith(strip_prefix):
                    raw_path = raw_path[len(strip_prefix):]
                try:
                    rel = normalize_rel_path(raw_path)
                except ValueError:
                    continue
                parts = rel.split("/")
                is_root_git = len(parts) > 1 and parts[0] == ".git"
                if not is_root_git and any(p in IGNORED_DIRS for p in parts[:-1]):
                    continue
                target = src_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if "contentBase64" in item:
                    target.write_bytes(base64.b64decode(item["contentBase64"]))
                elif "content" in item:
                    target.write_text(str(item["content"]), encoding="utf-8")
        except Exception:
            rmtree_safe(self.project_dir(project_id))
            raise
        return self._register_project(project_id, title or inferred_name or "导入的 LaTeX 工程", category=category)

    def import_from_local_dir(self, local_dir, title="", category="drafting", preserve_git=True):
        src_path = Path(str(local_dir or "").strip().strip('"'))
        if not src_path.exists() or not src_path.is_dir():
            raise FileNotFoundError(f"本地文件夹不存在：{src_path}")
        project_id = make_project_id(src_path.name)
        dest_src = self.source_dir(project_id)
        dest_src.mkdir(parents=True, exist_ok=True)
        try:
            for root, dirs, filenames in os.walk(src_path):
                dirs[:] = [d for d in dirs if d not in IGNORED_DIRS and not d.startswith(".")]
                for fname in filenames:
                    fpath = Path(root) / fname
                    if fpath.suffix.lower() in IGNORED_BUILD_EXTS:
                        continue
                    rel = fpath.relative_to(src_path)
                    target = dest_src / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(fpath, target)
            if preserve_git:
                src_git_dir = src_path / ".git"
                if src_git_dir.exists() and src_git_dir.is_dir():
                    shutil.copytree(src_git_dir, dest_src / ".git")
        except Exception:
            rmtree_safe(self.project_dir(project_id))
            raise
        return self._register_project(
            project_id,
            title or src_path.name,
            category=category,
            source_local_path=str(src_path),
        )

    def update_project_meta(self, project_id, updates):
        with PROJECTS_LOCK:
            db = self._load_db()
            meta = db["projects"].get(project_id)
            if not meta:
                raise FileNotFoundError(f"未找到工程：{project_id}")
            for field in ("title", "category", "mainTex", "compiler", "sourceLocalPath"):
                if field in updates and updates[field] is not None:
                    meta[field] = str(updates[field]).strip()
            meta["updatedAt"] = utc_now()
            self._save_db(db)
            return self.get_project(project_id)

    def delete_project(self, project_id):
        with PROJECTS_LOCK:
            db = self._load_db()
            db["projects"].pop(project_id, None)
            self._save_db(db)
        rmtree_safe(self.project_dir(project_id))

    def touch_project(self, project_id):
        with PROJECTS_LOCK:
            db = self._load_db()
            if project_id in db["projects"]:
                db["projects"][project_id]["updatedAt"] = utc_now()
                self._save_db(db)

    def list_source_files(self, project_id):
        src_dir = self.source_dir(project_id)
        if not src_dir.exists():
            return []
        result = []
        for path in sorted(src_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(src_dir).as_posix()
            if any(part in IGNORED_DIRS for part in Path(rel).parts):
                continue
            ext = path.suffix.lower()
            result.append({
                "path": rel,
                "name": path.name,
                "ext": ext,
                "size": path.stat().st_size,
                "editable": ext in TEXT_EDITABLE_EXTS,
            })
        return result

    def read_source_file(self, project_id, rel_path):
        rel = normalize_rel_path(rel_path)
        target = self.source_dir(project_id) / rel
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"文件不存在：{rel}")
        return target.read_text(encoding="utf-8", errors="replace")

    def write_source_file(self, project_id, rel_path, content):
        rel = normalize_rel_path(rel_path)
        target = self.source_dir(project_id) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content), encoding="utf-8", newline="\n")
        self.touch_project(project_id)
        return rel

    def get_compiled_pdf_path(self, project_id):
        with PROJECTS_LOCK:
            db = self._load_db()
            meta = db["projects"].get(project_id)
        if not meta:
            return None
        build = self.build_dir(project_id)
        main_tex = meta.get("mainTex", "")
        if main_tex:
            stem = Path(main_tex).stem
            candidate = build / f"{stem}.pdf"
            if candidate.exists():
                return candidate
        pdfs = sorted(build.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True) if build.exists() else []
        return pdfs[0] if pdfs else None

    def save_compile_info(self, project_id, info):
        write_json(self.compile_info_path(project_id), info)
        self.touch_project(project_id)

    def export_project_zip(self, project_id):
        src_dir = self.source_dir(project_id)
        if not src_dir.exists():
            raise FileNotFoundError("工程源码目录不存在。")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(src_dir.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(src_dir).as_posix()
                if any(part in IGNORED_DIRS for part in Path(rel).parts):
                    continue
                zf.write(path, arcname=rel)
            pdf = self.get_compiled_pdf_path(project_id)
            if pdf and pdf.exists():
                zf.write(pdf, arcname=f"compiled/{pdf.name}")
        return buf.getvalue()

    def sync_back_to_local_dir(self, project_id):
        """Write modified source files back to the original local folder if linked."""
        with PROJECTS_LOCK:
            db = self._load_db()
            meta = db["projects"].get(project_id) or {}
        local_dir = meta.get("sourceLocalPath", "")
        if not local_dir:
            raise ValueError("当前工程未关联本地文件夹路径，请使用“导出 ZIP”下载源码。")
        dst_root = Path(local_dir)
        if not dst_root.exists():
            raise FileNotFoundError(f"原本地目录已不存在：{dst_root}")
        src_dir = self.source_dir(project_id)
        copied = 0
        for path in src_dir.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(src_dir)
            if any(part in IGNORED_DIRS for part in rel.parts):
                continue
            if path.suffix.lower() in TEXT_EDITABLE_EXTS:
                target = dst_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
                copied += 1
        return {"syncedFiles": copied, "targetDir": str(dst_root)}

    # --- Annotations ---
    def get_annotations(self, project_id):
        data = read_json(self.annotations_path(project_id), [])
        return data if isinstance(data, list) else []

    def save_annotations(self, project_id, annotations):
        with PROJECTS_LOCK:
            write_json(self.annotations_path(project_id), annotations)
            self.touch_project(project_id)
        return annotations

    def add_annotation(self, project_id, ann):
        with PROJECTS_LOCK:
            items = self.get_annotations(project_id)
            now = utc_now()
            record = {
                "id": ann.get("id") or f"ann-{uuid.uuid4().hex[:8]}",
                "page": int(ann.get("page") or 1),
                "rect": ann.get("rect") or {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1},
                "highlightRects": ann.get("highlightRects") if isinstance(ann.get("highlightRects"), list) else [],
                "kind": ann.get("kind") or "box",
                "color": ann.get("color") or "blue",
                "extractedText": str(ann.get("extractedText") or ""),
                "comment": str(ann.get("comment") or ""),
                "sourceFile": str(ann.get("sourceFile") or ""),
                "sourceLineStart": int(ann.get("sourceLineStart") or 0),
                "sourceLineEnd": int(ann.get("sourceLineEnd") or 0),
                "sourceConfidence": str(ann.get("sourceConfidence") or ""),
                "thumbnailBase64": str(ann.get("thumbnailBase64") or ""),
                "status": str(ann.get("status") or "pending"),
                "aiExplanation": str(ann.get("aiExplanation") or ""),
                "revisionId": str(ann.get("revisionId") or ""),
                "createdAt": now,
                "updatedAt": now,
            }
            items.append(record)
            self.save_annotations(project_id, items)
            return record

    def update_annotation(self, project_id, ann_id, updates):
        with PROJECTS_LOCK:
            items = self.get_annotations(project_id)
            for item in items:
                if item.get("id") == ann_id:
                    for key in (
                        "comment", "color", "status", "rect", "highlightRects", "extractedText",
                        "sourceFile", "sourceLineStart", "sourceLineEnd", "sourceConfidence",
                        "aiExplanation", "revisionId",
                    ):
                        if key in updates:
                            item[key] = updates[key]
                    item["updatedAt"] = utc_now()
                    self.save_annotations(project_id, items)
                    return item
            raise FileNotFoundError(f"未找到批注：{ann_id}")

    def delete_annotation(self, project_id, ann_id):
        with PROJECTS_LOCK:
            items = self.get_annotations(project_id)
            next_items = [item for item in items if item.get("id") != ann_id]
            self.save_annotations(project_id, next_items)
            return next_items

    # --- Revisions (Snapshots & Rollback) ---
    def save_revision_snapshot(
        self,
        project_id,
        *,
        summary,
        global_instruction,
        annotation_ids,
        file_changes,
        ai_responses,
        agent_meta=None,
    ):
        """file_changes: list of {file, before, after, appliedEdits}."""
        rev_id = f"rev-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
        rdir = self.revisions_dir(project_id) / rev_id
        rdir.mkdir(parents=True, exist_ok=True)
        diffs = []
        for change in file_changes:
            rel = change["file"]
            before = change["before"]
            after = change["after"]
            unified = "".join(difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
                n=3,
            ))
            diffs.append({
                "file": rel,
                "unifiedDiff": unified,
                "addedLines": sum(1 for ln in unified.splitlines() if ln.startswith("+") and not ln.startswith("+++")),
                "removedLines": sum(1 for ln in unified.splitlines() if ln.startswith("-") and not ln.startswith("---")),
                "appliedEdits": change.get("appliedEdits", []),
            })
            before_path = rdir / "before" / rel
            after_path = rdir / "after" / rel
            before_path.parent.mkdir(parents=True, exist_ok=True)
            after_path.parent.mkdir(parents=True, exist_ok=True)
            before_path.write_text(before, encoding="utf-8", newline="\n")
            after_path.write_text(after, encoding="utf-8", newline="\n")

        record = {
            "id": rev_id,
            "createdAt": utc_now(),
            "summary": summary,
            "globalInstruction": global_instruction,
            "annotationIds": list(annotation_ids),
            "annotationResponses": ai_responses,
            "diffs": diffs,
            "rolledBack": False,
        }
        if agent_meta:
            record["agentMeta"] = agent_meta
        write_json(rdir / "revision.json", record)
        return record

    def list_revisions(self, project_id):
        rroot = self.revisions_dir(project_id)
        if not rroot.exists():
            return []
        revs = []
        for child in sorted(rroot.iterdir(), reverse=True):
            meta_file = child / "revision.json"
            if meta_file.exists():
                data = read_json(meta_file, None)
                if isinstance(data, dict):
                    revs.append(data)
        return revs

    def rollback_revision(self, project_id, rev_id):
        rdir = self.revisions_dir(project_id) / rev_id
        meta_file = rdir / "revision.json"
        if not meta_file.exists():
            raise FileNotFoundError(f"未找到修改记录：{rev_id}")
        record = read_json(meta_file, {})
        before_root = rdir / "before"
        restored = []
        if before_root.exists():
            for fpath in before_root.rglob("*"):
                if not fpath.is_file():
                    continue
                rel = fpath.relative_to(before_root).as_posix()
                content = fpath.read_text(encoding="utf-8", errors="replace")
                self.write_source_file(project_id, rel, content)
                restored.append(rel)
        record["rolledBack"] = True
        record["rolledBackAt"] = utc_now()
        write_json(meta_file, record)

        # Re-open annotations linked to this revision so user can tweak/resend
        ann_ids = set(record.get("annotationIds", []))
        if ann_ids:
            items = self.get_annotations(project_id)
            for item in items:
                if item.get("id") in ann_ids:
                    item["status"] = "pending"
                    item["revisionId"] = ""
            self.save_annotations(project_id, items)

        return {"revisionId": rev_id, "restoredFiles": restored}
