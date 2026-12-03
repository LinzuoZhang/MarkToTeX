"""Aggregate PDF box annotations, run LangGraph revision agent, preview/apply diffs, and recompile."""

import difflib
from pathlib import Path

from backend.ai_client import call_json_completion
from backend.config_store import get_ai_credentials, load_config
from backend.latex_compiler import compile_project
from backend.revision_agent import apply_single_edit as _apply_single_edit
from backend.revision_agent import run_revision_agent

MAX_SOURCE_CHARS = 120000
MAX_THINKING_STEPS = 120
MAX_REASONING_CHARS = 12000


class _ThinkingRecorder:
    """Capture streamed agent events into compact, persisted thinkingSteps for revision records."""

    def __init__(self, downstream=None):
        self._downstream = downstream
        self.steps = []
        self.touched_files = []
        self._current_round = 0

    def emit(self, event):
        if isinstance(event, dict):
            self._record(event)
        if self._downstream:
            self._downstream(event)

    def _push(self, entry):
        if len(self.steps) < MAX_THINKING_STEPS:
            self.steps.append(entry)

    def _record(self, evt):
        kind = evt.get("type")
        if kind == "agent_round":
            self._current_round = int(evt.get("round") or self._current_round)
        elif kind == "thinking_delta":
            delta = str(evt.get("delta") or "")
            if not delta:
                return
            r = int(evt.get("round") or self._current_round or 1)
            if self.steps and self.steps[-1].get("kind") == "reasoning" and self.steps[-1].get("round") == r:
                existing = self.steps[-1]["text"]
                if len(existing) < MAX_REASONING_CHARS:
                    self.steps[-1]["text"] = (existing + delta)[:MAX_REASONING_CHARS]
            else:
                self._push({"kind": "reasoning", "round": r, "text": delta[:MAX_REASONING_CHARS]})
        elif kind == "model_thought":
            text = str(evt.get("text") or "").strip()
            if text:
                self._push({
                    "kind": "thought",
                    "round": int(evt.get("round") or self._current_round or 1),
                    "text": text[:2000],
                })
        elif kind == "agent_progress":
            phase = str(evt.get("phase") or "").strip()
            completed = str(evt.get("completed") or "").strip()
            nxt = str(evt.get("next") or "").strip()
            r = int(evt.get("round") or self._current_round or 1)
            if self.steps and self.steps[-1].get("kind") == "progress":
                prev = self.steps[-1]
                if prev.get("phase") == phase and prev.get("completed") == completed and prev.get("next") == nxt:
                    return
            self._push({"kind": "progress", "round": r, "phase": phase, "completed": completed, "next": nxt})
        elif kind == "tool_started":
            self._push({
                "kind": "tool",
                "tool": str(evt.get("tool") or ""),
                "label": str(evt.get("label") or evt.get("tool") or "工具调用"),
                "round": int(evt.get("round") or self._current_round or 1),
                "ok": True,
                "summary": "",
                "_running": True,
            })
        elif kind == "tool_finished":
            tool_name = str(evt.get("tool") or "")
            for item in reversed(self.steps):
                if item.get("kind") == "tool" and item.get("_running") and item.get("tool") == tool_name:
                    item.pop("_running", None)
                    item["ok"] = evt.get("ok") is not False
                    item["summary"] = str(evt.get("summary") or "")
                    return
            self._push({
                "kind": "tool",
                "tool": tool_name,
                "label": str(evt.get("label") or tool_name or "工具调用"),
                "round": int(evt.get("round") or self._current_round or 1),
                "ok": evt.get("ok") is not False,
                "summary": str(evt.get("summary") or ""),
            })
        elif kind == "edit_staged":
            rel = str(evt.get("file") or "")
            if rel and rel not in self.touched_files:
                self.touched_files.append(rel)
            self._push({
                "kind": "edit",
                "editId": str(evt.get("editId") or ""),
                "file": rel,
                "reason": str(evt.get("reason") or ""),
                "addedLines": int(evt.get("addedLines") or 0),
                "removedLines": int(evt.get("removedLines") or 0),
            })
        elif kind == "validation_result":
            for rel in evt.get("touchedFiles") or []:
                if rel and rel not in self.touched_files:
                    self.touched_files.append(rel)

    def finalize_steps(self):
        cleaned = []
        for item in self.steps:
            copy_item = {k: v for k, v in item.items() if not k.startswith("_")}
            cleaned.append(copy_item)
        return cleaned


def _load_prompt(base_dir, filename):
    p = Path(base_dir) / "prompts" / filename
    return p.read_text(encoding="utf-8")


def _number_lines(text, start=1, end=None):
    lines = text.splitlines()
    s = max(1, start)
    e = min(len(lines), end) if end else len(lines)
    return "\n".join(f"{idx:>4} | {lines[idx - 1]}" for idx in range(s, e + 1))


def _collect_relevant_files(store, project_id, annotations, main_tex):
    """Gather all editable .tex/.bib files in the project within budget (for legacy fallback)."""
    all_files = [
        f["path"] for f in store.list_source_files(project_id)
        if f["path"].lower().endswith((".tex", ".bib"))
    ]
    prioritized = []
    if main_tex and main_tex in all_files:
        prioritized.append(main_tex)
    for ann in annotations:
        sf = ann.get("sourceFile", "")
        if sf and sf in all_files and sf not in prioritized:
            prioritized.append(sf)
    for f in all_files:
        if f not in prioritized:
            prioritized.append(f)

    contents = {}
    used_chars = 0
    for rel in prioritized:
        try:
            text = store.read_source_file(project_id, rel)
        except OSError:
            continue
        if used_chars + len(text) > MAX_SOURCE_CHARS and contents:
            break
        contents[rel] = text
        used_chars += len(text)
    return contents, all_files


def _build_image_parts(targets, send_images):
    image_parts = []
    if not send_images:
        return image_parts
    for idx, ann in enumerate(targets, start=1):
        thumb = ann.get("thumbnailBase64", "")
        if thumb.startswith("data:image/"):
            image_parts.append({"type": "text", "text": f"[批注 #{idx} 对应的 PDF 框选截图]"})
            image_parts.append({"type": "image_url", "image_url": {"url": thumb}})
    return image_parts


def _run_legacy_json_revision(
    base_dir,
    store,
    project_id,
    project,
    targets,
    global_instruction,
    profile_id,
    send_images,
    emit,
):
    """Fallback single-shot JSON completion when LangGraph or native tool calling is unavailable."""
    main_tex = project.get("mainTex", "")
    file_contents, all_tex_files = _collect_relevant_files(store, project_id, targets, main_tex)
    image_parts = _build_image_parts(targets, send_images)

    ann_sections = []
    for idx, ann in enumerate(targets, start=1):
        sf = ann.get("sourceFile") or main_tex
        ls = int(ann.get("sourceLineStart") or 0)
        le = int(ann.get("sourceLineEnd") or ls)
        snippet = ""
        if sf in file_contents and ls > 0:
            snippet = _number_lines(file_contents[sf], start=max(1, ls - 15), end=le + 15)
        block = [
            f"### 批注 #{idx} (id: {ann['id']})",
            f"- PDF 页码：第 {ann.get('page', 1)} 页",
            f"- 对应 LaTeX 源码定位：`{sf}`" + (f" 第 {ls}-{le} 行" if ls > 0 else "（未精确行号，请结合下方摘录在源码中定位）"),
            f"- 框选区域 PDF 原文摘录：\n{ann.get('extractedText') or '（无文本，可能为公式/图/表区域）'}",
            f"- 用户修改意见：\n{ann.get('comment')}",
        ]
        if snippet:
            block.append(f"- 定位附近 LaTeX 上下文（仅供参考，不要局限于此章节）：\n```latex\n{snippet}\n```")
        ann_sections.append("\n".join(block))

    source_sections = [
        f"==== FILE: {rel} ====\n{text}\n==== END FILE: {rel} ===="
        for rel, text in file_contents.items()
    ]

    user_text = "\n\n".join([
        f"## 工程信息\n- 工程名称：{project.get('title', '')}\n- 主文件：{main_tex}\n- 工程源码文件：{', '.join(all_tex_files)}",
        f"## 全局补充要求\n{global_instruction.strip() or '无额外全局要求。请围绕批注并兼顾全文各章节一致性进行修改，不要局限于仅修改被批注的章节。'}",
        "## 汇总的用户 PDF 框选批注\n\n" + ("\n\n".join(ann_sections) if ann_sections else "（无单独框选批注，请按全局修改要求修改全文相关章节。）"),
        "## 当前工程 LaTeX 源码\n\n" + "\n\n".join(source_sections),
    ])

    system_prompt = _load_prompt(base_dir, "revise_system.txt")
    user_content = [{"type": "text", "text": user_text}, *image_parts] if image_parts else user_text

    emit({
        "type": "agent_round",
        "round": 1,
        "maxRounds": 1,
        "toolCalls": 0,
        "maxToolCalls": 0,
        "detail": "正在分析全文源码并生成修改补丁…",
    })
    parsed, raw = call_json_completion(
        base_dir,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        module="revise",
        profile_id=profile_id,
        temperature=0.15,
        timeout=180,
    )
    msg = (raw.get("choices") or [{}])[0].get("message") or {}
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    if isinstance(reasoning, str) and reasoning.strip():
        emit({"type": "thinking_delta", "round": 1, "delta": reasoning})
    agent_meta = {"engine": "single_shot", "rounds": 1, "toolCalls": 0}
    return parsed, agent_meta


def run_ai_revision(
    base_dir,
    store,
    project_id,
    *,
    annotation_ids=None,
    global_instruction="",
    profile_id=None,
    dry_run=False,
    auto_compile=None,
    on_event=None,
    use_langgraph=True,
    paper_lantern_dir=None,
):
    """Aggregate pending PDF annotations, run LangGraph revision agent, preview/apply diffs, and recompile."""
    recorder = _ThinkingRecorder(on_event)
    emit = recorder.emit
    project = store.get_project(project_id)
    all_annotations = store.get_annotations(project_id)
    if annotation_ids is not None:
        id_set = set(annotation_ids)
        targets = [a for a in all_annotations if a.get("id") in id_set]
    else:
        targets = [a for a in all_annotations if a.get("status", "pending") == "pending" and a.get("comment", "").strip()]

    global_instruction = str(global_instruction or "").strip()
    if not targets and not global_instruction:
        raise ValueError("没有待处理的批注，也未填写全局修改要求。请先在 PDF 中添加批注或填写全局修改要求。")

    # Sort by page then vertical position
    targets.sort(key=lambda a: (int(a.get("page", 1)), float((a.get("rect") or {}).get("y", 0.0))))

    cfg = load_config(base_dir).get("latex", {})
    send_images = bool(cfg.get("sendRegionImage", False))
    if auto_compile is None:
        auto_compile = bool(cfg.get("autoCompileAfterAi", True))

    api_key, model, base_url, think_mode, custom_prompt = get_ai_credentials(
        base_dir, module="revise", profile_id=profile_id
    )
    if not api_key or api_key in {"sk-your-api-key", "sk-your-real-api-key"}:
        raise ValueError("尚未配置 AI API 密钥，请先点击设置填写接口地址与密钥（也可从 Paper Lantern 一键导入）。")

    main_tex = project.get("mainTex", "")
    agent_meta = None

    if use_langgraph:
        slim_targets = [
            {
                "id": a.get("id", ""),
                "page": int(a.get("page") or 1),
                "sourceFile": a.get("sourceFile") or "",
                "sourceLineStart": int(a.get("sourceLineStart") or 0),
                "sourceLineEnd": int(a.get("sourceLineEnd") or 0),
                "extractedText": a.get("extractedText") or "",
                "comment": a.get("comment") or "",
            }
            for a in targets
        ]
        agent_payload = {
            "baseDir": str(Path(base_dir).resolve()),
            "srcDir": str(store.source_dir(project_id).resolve()),
            "projectTitle": project.get("title", ""),
            "mainTex": main_tex,
            "targets": slim_targets,
            "globalInstruction": global_instruction,
            "imageParts": _build_image_parts(targets, send_images),
            "connection": {
                "apiKey": api_key,
                "model": model,
                "baseUrl": base_url,
                "thinkMode": think_mode,
            },
            "customPrompt": custom_prompt,
        }
        try:
            parsed, agent_meta = run_revision_agent(
                base_dir,
                agent_payload,
                on_event=emit,
                paper_lantern_dir=paper_lantern_dir,
            )
        except Exception as exc:
            err_code = getattr(exc, "error_code", "")
            if err_code in {"unsupported_tools", "missing_langgraph"}:
                reason = (
                    "当前模型接口不支持原生工具调用，已自动切换为单轮全文修改模式。"
                    if err_code == "unsupported_tools"
                    else "未检测到 LangGraph 运行环境，已自动切换为单轮全文修改模式。"
                )
                emit({
                    "type": "agent_progress",
                    "phase": "回退至单轮模式",
                    "completed": reason,
                    "next": "正在发送全文源码生成修改补丁…",
                    "round": 1,
                    "maxRounds": 1,
                })
                parsed, agent_meta = _run_legacy_json_revision(
                    base_dir,
                    store,
                    project_id,
                    project,
                    targets,
                    global_instruction,
                    profile_id,
                    send_images,
                    emit,
                )
            else:
                raise
    else:
        parsed, agent_meta = _run_legacy_json_revision(
            base_dir,
            store,
            project_id,
            project,
            targets,
            global_instruction,
            profile_id,
            send_images,
            emit,
        )

    agent_meta = dict(agent_meta) if isinstance(agent_meta, dict) else {}
    agent_meta["source"] = "revise"
    agent_meta["thinkingSteps"] = recorder.finalize_steps()
    if recorder.touched_files and not agent_meta.get("touchedFiles"):
        agent_meta["touchedFiles"] = list(recorder.touched_files)

    return _process_edits_result(
        base_dir,
        store,
        project_id,
        parsed=parsed,
        targets=targets,
        global_instruction=global_instruction,
        dry_run=dry_run,
        auto_compile=auto_compile,
        agent_meta=agent_meta,
        on_event=emit,
    )


def apply_proposed_edits(
    base_dir,
    store,
    project_id,
    *,
    summary,
    edits,
    annotation_ids,
    annotation_responses,
    global_instruction="",
    auto_compile=True,
    agent_meta=None,
):
    """Apply previously previewed edits (from dryRun) and recompile."""
    all_annotations = store.get_annotations(project_id)
    id_set = set(annotation_ids or [])
    targets = [a for a in all_annotations if a.get("id") in id_set]
    parsed = {
        "summary": summary or "应用已确认的 AI 修改",
        "edits": edits or [],
        "annotation_responses": annotation_responses or [],
    }
    meta = dict(agent_meta) if isinstance(agent_meta, dict) else {}
    meta.setdefault("source", "revise")
    return _process_edits_result(
        base_dir,
        store,
        project_id,
        parsed=parsed,
        targets=targets,
        global_instruction=global_instruction,
        dry_run=False,
        auto_compile=auto_compile,
        agent_meta=meta,
    )


def _process_edits_result(
    base_dir,
    store,
    project_id,
    *,
    parsed,
    targets,
    global_instruction,
    dry_run,
    auto_compile,
    agent_meta=None,
    on_event=None,
):
    emit = on_event or (lambda _evt: None)
    summary = str(parsed.get("summary") or "已完成批注修改").strip()
    raw_edits = parsed.get("edits") if isinstance(parsed.get("edits"), list) else []
    ann_responses = parsed.get("annotation_responses") if isinstance(parsed.get("annotation_responses"), list) else []
    if not raw_edits:
        raise ValueError(f"AI 未生成可执行的代码修改（摘要：{summary}）。请检查批注描述是否明确。")

    emit({"type": "status", "detail": "正在校验补丁并生成文件 Diff…"})

    # Map annotation hints by file
    file_hint_lines = {}
    for ann in targets:
        sf = ann.get("sourceFile", "")
        if sf and ann.get("sourceLineStart"):
            file_hint_lines.setdefault(sf, []).append(int(ann["sourceLineStart"]))

    # Group edits by file and compute before/after
    staged = {}
    applied_log = []
    failed_edits = []

    for edit in raw_edits:
        if not isinstance(edit, dict):
            continue
        rel = str(edit.get("file") or "").strip().replace("\\", "/")
        search = str(edit.get("search") or "")
        replace = str(edit.get("replace") or "")
        reason = str(edit.get("reason") or "")
        if not rel or not search:
            failed_edits.append({"file": rel, "reason": reason, "error": "缺少 file 或 search 字段"})
            continue

        if rel not in staged:
            try:
                before = store.read_source_file(project_id, rel)
            except FileNotFoundError:
                failed_edits.append({"file": rel, "reason": reason, "error": f"文件 {rel} 不存在"})
                continue
            staged[rel] = {"file": rel, "before": before, "after": before, "appliedEdits": []}

        hint = file_hint_lines.get(rel, [0])[0]
        try:
            updated, mode = _apply_single_edit(staged[rel]["after"], search, replace, hint_line=hint)
            staged[rel]["after"] = updated
            item = {"file": rel, "search": search, "replace": replace, "reason": reason, "matchMode": mode}
            staged[rel]["appliedEdits"].append(item)
            applied_log.append(item)
        except ValueError as exc:
            failed_edits.append({"file": rel, "reason": reason, "error": str(exc)})

    changed_files = [item for item in staged.values() if item["before"] != item["after"]]
    if not changed_files:
        err_msg = "; ".join(f"{e['file']}: {e['error']}" for e in failed_edits) or "文件内容无变化"
        raise ValueError(f"AI 修改未能匹配到源文件：{err_msg}")

    diffs = []
    for ch in changed_files:
        unified = "".join(difflib.unified_diff(
            ch["before"].splitlines(keepends=True),
            ch["after"].splitlines(keepends=True),
            fromfile=f"a/{ch['file']}",
            tofile=f"b/{ch['file']}",
            n=3,
        ))
        diffs.append({
            "file": ch["file"],
            "unifiedDiff": unified,
            "addedLines": sum(1 for ln in unified.splitlines() if ln.startswith("+") and not ln.startswith("+++")),
            "removedLines": sum(1 for ln in unified.splitlines() if ln.startswith("-") and not ln.startswith("---")),
            "appliedEdits": ch["appliedEdits"],
        })

    # Append a concise Chinese modification summary at the end of thinkingSteps
    report_step = {
        "kind": "report",
        "summary": summary,
    }
    if isinstance(agent_meta, dict) and agent_meta.get("source") != "fixCompile":
        agent_meta = dict(agent_meta)
        steps = [s for s in (agent_meta.get("thinkingSteps") or []) if isinstance(s, dict) and s.get("kind") != "report"]
        steps.append(report_step)
        agent_meta["thinkingSteps"] = steps
        agent_meta["touchedFiles"] = [d["file"] for d in diffs]
        emit({"type": "revision_report", "report": report_step})

    if dry_run:
        return {
            "dryRun": True,
            "summary": summary,
            "annotationIds": [a["id"] for a in targets],
            "annotationResponses": ann_responses,
            "edits": raw_edits,
            "diffs": diffs,
            "failedEdits": failed_edits,
            "agentMeta": agent_meta,
        }

    emit({"type": "status", "detail": f"正在保存快照并写入 {len(changed_files)} 个文件…"})

    # Persist revision snapshot BEFORE overwriting source files
    revision = store.save_revision_snapshot(
        project_id,
        summary=summary,
        global_instruction=global_instruction,
        annotation_ids=[a["id"] for a in targets],
        file_changes=changed_files,
        ai_responses=ann_responses,
        agent_meta=agent_meta,
    )

    for ch in changed_files:
        store.write_source_file(project_id, ch["file"], ch["after"])

    # Update annotation statuses
    resp_map = {str(r.get("annotation_id", "")): r for r in ann_responses if isinstance(r, dict)}
    all_anns = store.get_annotations(project_id)
    target_ids = {a["id"] for a in targets}
    for item in all_anns:
        if item["id"] in target_ids:
            resp = resp_map.get(item["id"], {})
            item["status"] = "applied"
            item["revisionId"] = revision["id"]
            if resp.get("explanation"):
                item["aiExplanation"] = str(resp["explanation"])
    store.save_annotations(project_id, all_anns)

    compile_result = None
    if auto_compile:
        emit({"type": "status", "detail": "修改已写入，正在重新编译 PDF…"})
        try:
            compile_result = compile_project(base_dir, store, project_id)
        except Exception as exc:
            compile_result = {"status": "error", "errors": [{"file": "", "line": 0, "message": str(exc)}], "log": str(exc)}

    return {
        "dryRun": False,
        "summary": summary,
        "revision": revision,
        "diffs": diffs,
        "failedEdits": failed_edits,
        "compileResult": compile_result,
        "annotations": store.get_annotations(project_id),
        "agentMeta": agent_meta,
    }


def ai_fix_compile_errors(base_dir, store, project_id, *, profile_id=None):
    """Ask AI to fix LaTeX compilation errors using the latest compile log, apply, and recompile."""
    project = store.get_project(project_id)
    compile_info = project.get("compileInfo") or {}
    errors = compile_info.get("errors") or []
    log_tail = (compile_info.get("log") or "")[-6000:]
    if not errors and compile_info.get("status") == "success":
        raise ValueError("当前工程编译成功，没有需要修复的编译错误。")

    main_tex = project.get("mainTex", "")
    implicated = [e["file"] for e in errors if e.get("file")]
    file_contents = {}
    for rel in [*(implicated), main_tex]:
        if rel and rel not in file_contents:
            try:
                file_contents[rel] = store.read_source_file(project_id, rel)
            except OSError:
                pass

    err_text = "\n".join(f"- {e.get('file')}:{e.get('line')} {e.get('message')}" for e in errors) or "详见下方日志"
    src_blocks = [f"==== FILE: {rel} ====\n{txt}\n==== END FILE: {rel} ====" for rel, txt in file_contents.items()]
    user_text = "\n\n".join([
        f"## 编译错误列表\n{err_text}",
        f"## 编译日志末尾\n```\n{log_tail}\n```",
        "## 相关 LaTeX 源码\n\n" + "\n\n".join(src_blocks),
    ])

    system_prompt = _load_prompt(base_dir, "fix_compile_system.txt")
    parsed, _raw = call_json_completion(
        base_dir,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        module="fixCompile",
        profile_id=profile_id,
        temperature=0.1,
        timeout=150,
    )
    return _process_edits_result(
        base_dir,
        store,
        project_id,
        parsed=parsed,
        targets=[],
        global_instruction="自动修复 LaTeX 编译错误",
        dry_run=False,
        auto_compile=True,
        agent_meta={"source": "fixCompile", "engine": "single_shot"},
    )
