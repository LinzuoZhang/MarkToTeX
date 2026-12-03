"""LangGraph-powered LaTeX revision agent with full-project tools and real-time thinking trace."""

import asyncio
import difflib
import fnmatch
import json
import re
import sys
import urllib.error
import urllib.request
from copy import deepcopy
from pathlib import Path
from time import monotonic
from typing import TypedDict
from urllib.parse import urlsplit

from backend.ai_client import (
    apply_ai_think_mode,
    build_chat_completions_url,
    open_chat_completion_request,
    parse_chat_completion_response,
)
from backend.project_store import IGNORED_DIRS, TEXT_EDITABLE_EXTS, normalize_rel_path

MAX_ROUNDS = 24
MAX_TOOL_CALLS = 60
MAX_READ_LINES = 350
MAX_READ_CHARS = 24_000
MAX_CONTEXT_CHARS = 220_000

OUTLINE_RE = re.compile(
    r"^\s*\\(chapter|section|subsection|subsubsection|paragraph)\*?\{([^}\n]{1,160})\}|"
    r"^\s*\\(input|include)\{([^}\n]{1,160})\}|"
    r"^\s*\\begin\{(abstract)\}|"
    r"^\s*\\(bibliography|addbibresource)\{([^}\n]{1,160})\}"
)
ENV_TOKEN_RE = re.compile(r"\\(begin|end)\{([A-Za-z0-9_*]+)\}")


class AgentError(RuntimeError):
    def __init__(self, message, error_code=""):
        super().__init__(message)
        self.error_code = error_code


class UnsupportedToolsError(AgentError):
    def __init__(self, message):
        super().__init__(message, error_code="unsupported_tools")


def _number_lines(text, start=1, end=None):
    lines = text.splitlines()
    if not lines:
        return ""
    s = max(1, start)
    e = min(len(lines), end) if end else len(lines)
    return "\n".join(f"{idx:>4} | {lines[idx - 1]}" for idx in range(s, e + 1))


def apply_single_edit(content, search, replace, hint_line=0):
    """Apply a targeted search-and-replace edit with exact, whitespace-tolerant, and fuzzy fallback."""
    if not search:
        raise ValueError("search 内容为空，无法定位修改位置。")

    # 1. Exact occurrence(s)
    count = content.count(search)
    if count == 1:
        return content.replace(search, replace, 1), "exact"
    if count > 1:
        positions = [m.start() for m in re.finditer(re.escape(search), content)]
        best_pos = positions[0]
        if hint_line > 0:
            best_dist = 10**9
            for pos in positions:
                line_at = content[:pos].count("\n") + 1
                dist = abs(line_at - hint_line)
                if dist < best_dist:
                    best_dist = dist
                    best_pos = pos
        return content[:best_pos] + replace + content[best_pos + len(search):], "exact-nearest"

    # 2. Normalize CRLF / trailing spaces per line
    src_lines = content.splitlines()
    norm_src = [ln.rstrip() for ln in src_lines]
    search_lines = [ln.rstrip() for ln in search.splitlines()]
    if search_lines:
        m_len = len(search_lines)
        candidates = []
        for idx in range(0, len(norm_src) - m_len + 1):
            if norm_src[idx: idx + m_len] == search_lines:
                candidates.append(idx)
        if candidates:
            chosen = min(candidates, key=lambda idx: abs((idx + 1) - hint_line)) if hint_line > 0 else candidates[0]
            new_lines = src_lines[:chosen] + replace.splitlines() + src_lines[chosen + m_len:]
            return "\n".join(new_lines) + ("\n" if content.endswith("\n") else ""), "trimmed-lines"

        # 3. Fuzzy sliding window fallback
        search_joined = "\n".join(search_lines).strip()
        best_ratio = 0.0
        best_span = None
        window_start = max(0, hint_line - 80) if hint_line > 0 else 0
        window_end = min(len(src_lines), hint_line + 100) if hint_line > 0 else len(src_lines)
        if window_end - window_start < m_len:
            window_start, window_end = 0, len(src_lines)
        for idx in range(window_start, max(window_start + 1, window_end - m_len + 1)):
            cand_joined = "\n".join(norm_src[idx: idx + m_len]).strip()
            ratio = difflib.SequenceMatcher(None, search_joined, cand_joined).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_span = (idx, idx + m_len)
        if best_ratio >= 0.84 and best_span:
            s_i, e_i = best_span
            new_lines = src_lines[:s_i] + replace.splitlines() + src_lines[e_i:]
            return "\n".join(new_lines) + ("\n" if content.endswith("\n") else ""), f"fuzzy({best_ratio:.2f})"

    raise ValueError("未能在目标文件中精确匹配到 search 片段，请先用 read_file 核对逐字原文并包含足够上下文。")


def _strip_latex_comments(text):
    out = []
    for line in text.splitlines():
        # Remove unescaped % comments
        cleaned = re.sub(r"(?<!\\)%.*$", "", line)
        out.append(cleaned)
    return "\n".join(out)


def _env_balance(text):
    cleaned = _strip_latex_comments(text)
    counts = {}
    for m in ENV_TOKEN_RE.finditer(cleaned):
        kind, env_name = m.group(1), m.group(2)
        counts[env_name] = counts.get(env_name, 0) + (1 if kind == "begin" else -1)
    return counts


def _brace_balance(text):
    cleaned = _strip_latex_comments(text)
    cleaned = re.sub(r"\\verb\*?([^\s]).*?\1", "", cleaned)
    depth = 0
    for m in re.finditer(r"(?<!\\)[{}]", cleaned):
        depth += 1 if m.group() == "{" else -1
    return depth


def check_latex_integrity(rel_path, before, after):
    """Compare LaTeX environment & brace balances before/after to catch newly introduced breakage."""
    if not rel_path.lower().endswith((".tex", ".sty", ".cls")):
        return []
    errors = []
    before_envs = _env_balance(before)
    after_envs = _env_balance(after)
    for env_name in sorted(set(before_envs) | set(after_envs)):
        b_val = before_envs.get(env_name, 0)
        a_val = after_envs.get(env_name, 0)
        if a_val != 0 and a_val != b_val:
            errors.append(
                f"{rel_path}: \\begin{{{env_name}}} 与 \\end{{{env_name}}} 配对不平衡（变更后差值 {a_val:+d}）"
            )
    b_brace = _brace_balance(before)
    a_brace = _brace_balance(after)
    if a_brace != 0 and a_brace != b_brace:
        errors.append(f"{rel_path}: 花括号 {{ / }} 配对不平衡（变更后差值 {a_brace:+d}）")
    return errors


def _tool_def(name, description, properties, required=()):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": properties,
                "required": list(required),
            },
        },
    }


REVISION_TOOLS = [
    _tool_def(
        "report_progress",
        "向用户展示你当前的思考过程、已完成的分析/修改以及下一步计划。可在同一轮与其他工具并行调用，让用户在待修改界面实时看到思考过程。",
        {
            "phase": {"type": "string", "maxLength": 80, "description": "当前思考阶段简短标题，如“分析跨章节影响”“定位公式与符号定义”"},
            "completed": {"type": "string", "maxLength": 500, "description": "基于已读源码得出的分析判断或已完成的工作"},
            "next": {"type": "string", "maxLength": 300, "description": "接下来准备阅读、检索或修改的内容"},
        },
        ("phase", "completed", "next"),
    ),
    _tool_def(
        "list_project_files",
        "列出整个 LaTeX 工程中所有可编辑文件（.tex/.bib/.sty/.cls 等）、行数与章节大纲（\\section、\\subsection、\\input 等），便于跨章节全局规划。",
        {},
    ),
    _tool_def(
        "read_file",
        "按行号范围读取工程中任意可编辑文件的内容（带行号），不限于批注所在文件，可用于查阅摘要、引言、方法、实验、结论、宏定义或参考文献。",
        {
            "path": {"type": "string", "description": "工程内相对路径，如 main.tex 或 sections/introduction.tex"},
            "start_line": {"type": "integer", "minimum": 1, "description": "起始行号（从 1 开始），默认 1"},
            "end_line": {"type": "integer", "minimum": 1, "description": "结束行号（含），单次最多读取 350 行"},
        },
        ("path",),
    ),
    _tool_def(
        "search_project",
        "在全工程所有可编辑文件中搜索关键词或正则表达式（如术语、数学符号、\\label、\\ref、\\cite、章节标题或论断），用于跨章节联动检查与一致性修改。",
        {
            "query": {"type": "string", "maxLength": 240, "description": "要搜索的文本或正则表达式"},
            "file_pattern": {"type": "string", "maxLength": 120, "description": "可选 glob 过滤，如 *.tex 或 sections/*.tex，留空搜全部文件"},
            "case_sensitive": {"type": "boolean", "description": "是否区分大小写，默认 false"},
            "regex": {"type": "boolean", "description": "是否按正则匹配，默认 false"},
        },
        ("query",),
    ),
    _tool_def(
        "stage_edit",
        "对工程中任意可编辑文件暂存一条精准 Search/Replace 修改（支持跨章节修改任意相关文件）。工具会立即在内存中试应用并校验匹配度，不直接写磁盘。",
        {
            "file": {"type": "string", "description": "目标文件相对路径，如 sections/method.tex 或 main.tex 或 references.bib"},
            "search": {"type": "string", "description": "当前文件内容中逐字匹配的原始片段（建议包含 2~6 行上下文确保唯一）"},
            "replace": {"type": "string", "description": "替换后的完整 LaTeX 片段"},
            "reason": {"type": "string", "maxLength": 400, "description": "修改理由及关联的批注或跨章节一致性说明"},
            "annotation_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "可选：关联的批注 id 列表（跨章节联动修改也可填相关批注 id 或留空）",
            },
            "edit_id": {"type": "string", "maxLength": 64, "description": "可选：传入已有 edit_id 可覆盖更新该条暂存修改"},
        },
        ("file", "search", "replace", "reason"),
    ),
    _tool_def(
        "remove_edit",
        "移除一条已暂存的修改。",
        {
            "edit_id": {"type": "string", "description": "要移除的暂存修改 ID"},
        },
        ("edit_id",),
    ),
    _tool_def(
        "list_staged_edits",
        "查看当前已暂存的所有修改条目及其涉及文件和行数变化。",
        {},
    ),
    _tool_def(
        "validate_edits",
        "对所有已暂存修改执行全量试应用与 LaTeX 结构校验（检查逐字匹配、\\begin/\\end 配对、花括号配对及批注覆盖情况）。",
        {},
    ),
    _tool_def(
        "finish",
        "完成修改并提交最终补丁方案。服务端会执行最终独立校验，若存在错误将返回错误供你修正；校验通过后结束任务。",
        {
            "summary": {"type": "string", "maxLength": 1200, "description": "用中文简洁清晰总结本次修改（含跨章节联动修改说明）"},
            "annotation_responses": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "annotation_id": {"type": "string"},
                        "status": {"type": "string", "enum": ["applied", "partial", "skipped"]},
                        "explanation": {"type": "string", "maxLength": 600},
                    },
                    "required": ["annotation_id", "status", "explanation"],
                },
                "description": "逐条回应每个待处理批注的修改方式（若无批注仅全局修改则传空数组）",
            },
        },
        ("summary", "annotation_responses"),
    ),
]


class RevisionAgentModel:
    """Streaming OpenAI-compatible Chat Completions client with native tool calls and live reasoning output."""

    def __init__(self, *, api_key, model, base_url, think_mode=False, custom_prompt="", timeout=150):
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "gpt-4o-mini").strip()
        self.base_url = str(base_url or "").strip()
        self.url = build_chat_completions_url(self.base_url)
        self.think_mode = bool(think_mode)
        self.custom_prompt = str(custom_prompt or "").strip()
        self.timeout = timeout
        self.usage = []

    def _is_local(self):
        return urlsplit(self.url).hostname in {"127.0.0.1", "localhost", "::1"}

    def _open_request(self, request):
        if self._is_local():
            return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=self.timeout)
        return open_chat_completion_request(request, self.timeout)

    def _request_stream(self, payload, on_reasoning_delta=None):
        req_payload = apply_ai_think_mode(payload, think_mode=self.think_mode, chat_completions_url=self.url)
        request = urllib.request.Request(
            self.url,
            data=json.dumps(req_payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            },
            method="POST",
        )
        with self._open_request(request) as response:
            content_type = response.headers.get("Content-Type", "")
            if "application/json" in content_type:
                result = parse_chat_completion_response(response)
                msg = result["choices"][0]["message"]
                reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
                if reasoning and on_reasoning_delta:
                    on_reasoning_delta(str(reasoning))
                return result

            content_parts = []
            reasoning_parts = []
            calls = {}
            usage = None
            finished = False
            size = 0

            for raw_line in response:
                line = raw_line.decode("utf-8-sig", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data:
                    continue
                if data == "[DONE]":
                    finished = True
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("error"):
                    err = event["error"]
                    err_msg = err.get("message") if isinstance(err, dict) else str(err)
                    raise AgentError(f"模型流式响应失败：{err_msg}")
                if isinstance(event.get("usage"), dict):
                    usage = event["usage"]
                for choice in event.get("choices") or []:
                    if not isinstance(choice, dict) or choice.get("index", 0) != 0:
                        continue
                    delta = choice.get("delta") or {}
                    size += len(json.dumps(delta, ensure_ascii=False))
                    if size > 1_200_000:
                        raise AgentError("模型单轮输出超过上下文上限。")
                    text = delta.get("content")
                    if isinstance(text, str) and text:
                        content_parts.append(text)
                    r_text = delta.get("reasoning_content")
                    if not isinstance(r_text, str):
                        r_text = delta.get("reasoning")
                    if isinstance(r_text, str) and r_text:
                        reasoning_parts.append(r_text)
                        if on_reasoning_delta:
                            on_reasoning_delta(r_text)
                    for frag in delta.get("tool_calls") or []:
                        if not isinstance(frag, dict):
                            continue
                        idx = frag.get("index")
                        if not isinstance(idx, int) or idx < 0:
                            idx = len(calls)
                        entry = calls.setdefault(
                            idx,
                            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                        )
                        if frag.get("id"):
                            entry["id"] += str(frag["id"])
                        if frag.get("type"):
                            entry["type"] = str(frag["type"])
                        fn = frag.get("function") or {}
                        if isinstance(fn, dict):
                            if fn.get("name"):
                                entry["function"]["name"] += str(fn["name"])
                            if fn.get("arguments"):
                                entry["function"]["arguments"] += str(fn["arguments"])
                    if choice.get("finish_reason"):
                        finished = True

            if not finished and not content_parts and not calls:
                raise AgentError("模型输出连接中断，请重试。")
            message = {"content": "".join(content_parts)}
            if reasoning_parts:
                message["reasoning_content"] = "".join(reasoning_parts)
            if calls:
                ordered = []
                for idx in sorted(calls):
                    item = calls[idx]
                    if not item["id"]:
                        item["id"] = f"call_{idx}"
                    ordered.append(item)
                message["tool_calls"] = ordered
            return {"choices": [{"message": message}], "usage": usage}

    async def stream_complete(self, messages, tools, on_reasoning_delta=None):
        final_messages = list(messages)
        if self.custom_prompt and final_messages and final_messages[0].get("role") == "system":
            if self.custom_prompt not in str(final_messages[0].get("content") or ""):
                final_messages[0] = {
                    **final_messages[0],
                    "content": final_messages[0]["content"]
                    + "\n\n个性化写作要求（请在不破坏工具协议与 LaTeX 编译正确性的前提下遵守）：\n"
                    + self.custom_prompt,
                }
        payload = {
            "model": self.model,
            "messages": final_messages,
            "temperature": 0.15,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        try:
            result = await asyncio.to_thread(self._request_stream, payload, on_reasoning_delta)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            low = body.lower()
            if exc.code == 400 and tools and any(k in low for k in ("tool", "function", "unsupported", "not support")):
                raise UnsupportedToolsError(f"当前模型接口不支持原生工具调用（HTTP 400）：{body}") from None
            raise AgentError(f"模型请求失败（HTTP {exc.code}）：{body}") from None
        except AgentError:
            raise
        except Exception as exc:
            raise AgentError(f"模型请求失败（{type(exc).__name__}）：{exc}") from None

        usage = result.get("usage")
        if isinstance(usage, dict):
            self.usage.append({
                k: v for k, v in usage.items()
                if k in {"prompt_tokens", "completion_tokens", "total_tokens"} and type(v) is int
            })

        try:
            message = result["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AgentError("模型返回缺少 choices[0].message。") from exc

        reply = {"role": "assistant", "content": message.get("content") or ""}
        reasoning = message.get("reasoning_content") or message.get("reasoning")
        if isinstance(reasoning, str) and reasoning:
            reply["reasoning_content"] = reasoning
        raw_calls = message.get("tool_calls") or []
        if raw_calls:
            valid_calls = []
            seen = set()
            for idx, call in enumerate(raw_calls):
                if not isinstance(call, dict):
                    continue
                fn = call.get("function")
                if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                    continue
                cid = str(call.get("id") or f"call_{idx}")
                while cid in seen:
                    cid += "_"
                seen.add(cid)
                valid_calls.append({
                    "id": cid,
                    "type": "function",
                    "function": {
                        "name": fn["name"],
                        "arguments": fn.get("arguments") if isinstance(fn.get("arguments"), str) else json.dumps(fn.get("arguments") or {}, ensure_ascii=False),
                    },
                })
            if valid_calls:
                reply["tool_calls"] = valid_calls
        return reply


class ProjectWorkspaceView:
    """Read-only view of all editable text files inside a LaTeX project's src directory."""

    def __init__(self, src_dir):
        self.src_dir = Path(src_dir).resolve()
        self._cache = {}
        self._files = self._scan_files()

    def _scan_files(self):
        result = []
        if not self.src_dir.exists():
            return result
        for path in sorted(self.src_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(self.src_dir).as_posix()
            if any(part in IGNORED_DIRS for part in Path(rel).parts):
                continue
            if path.suffix.lower() not in TEXT_EDITABLE_EXTS:
                continue
            result.append(rel)
        return result

    @property
    def editable_files(self):
        return list(self._files)

    def read_text(self, rel_path):
        rel = normalize_rel_path(rel_path)
        if rel not in self._files:
            raise ValueError(f"文件 {rel} 不在当前工程可编辑文件列表中。可用文件：{', '.join(self._files[:30])}")
        if rel not in self._cache:
            target = (self.src_dir / rel).resolve()
            if self.src_dir not in target.parents and target != self.src_dir:
                raise ValueError("非法的文件路径。")
            self._cache[rel] = target.read_text(encoding="utf-8", errors="replace")
        return self._cache[rel]

    def file_catalog(self):
        catalog = []
        for rel in self._files:
            text = self.read_text(rel)
            lines = text.splitlines()
            outline = []
            for idx, ln in enumerate(lines, start=1):
                m = OUTLINE_RE.match(ln)
                if not m:
                    continue
                if m.group(1):
                    outline.append({"line": idx, "kind": m.group(1), "title": m.group(2).strip()})
                elif m.group(3):
                    outline.append({"line": idx, "kind": m.group(3), "title": m.group(4).strip()})
                elif m.group(5):
                    outline.append({"line": idx, "kind": "abstract", "title": "Abstract"})
                elif m.group(6):
                    outline.append({"line": idx, "kind": m.group(6), "title": m.group(7).strip()})
                if len(outline) >= 40:
                    break
            catalog.append({
                "path": rel,
                "lines": len(lines),
                "chars": len(text),
                "outline": outline,
            })
        return catalog


class RevisionState(TypedDict):
    messages: list
    reply: dict
    rounds: int
    calls: int
    staged_edits: list
    read_files: list
    trace: list
    done: bool
    final_summary: str
    annotation_responses: list


def _remaining_budget(rounds, calls):
    return {
        "round": rounds,
        "maxRounds": MAX_ROUNDS,
        "roundsRemaining": max(0, MAX_ROUNDS - rounds),
        "toolCalls": calls,
        "maxToolCalls": MAX_TOOL_CALLS,
        "toolCallsRemaining": max(0, MAX_TOOL_CALLS - calls),
    }


def _simulate_file_edits(workspace, staged_edits, file_hint_lines):
    """Simulate applying all staged edits in order and return (staged_by_file, errors)."""
    staged_by_file = {}
    errors = []
    for edit in staged_edits:
        rel = edit["file"]
        if rel not in staged_by_file:
            try:
                before = workspace.read_text(rel)
            except ValueError as exc:
                errors.append(f"[{edit['id']}] {exc}")
                continue
            staged_by_file[rel] = {"file": rel, "before": before, "after": before, "applied": []}
        hint = (file_hint_lines.get(rel) or [0])[0]
        try:
            updated, mode = apply_single_edit(staged_by_file[rel]["after"], edit["search"], edit["replace"], hint_line=hint)
            staged_by_file[rel]["after"] = updated
            staged_by_file[rel]["applied"].append({**edit, "matchMode": mode})
        except ValueError as exc:
            errors.append(f"[{edit['id']}] {rel}: {exc}")
    return staged_by_file, errors


def _format_tool_label(name, args):
    if name == "list_project_files":
        return "查看全工程文件与章节大纲"
    if name == "read_file":
        p = args.get("path", "")
        s = args.get("start_line", 1)
        e = args.get("end_line")
        span = f"第 {s}–{e} 行" if e else f"第 {s} 行起"
        return f"读取 {p}（{span}）"
    if name == "search_project":
        q = str(args.get("query", ""))[:40]
        pat = args.get("file_pattern", "")
        return f"全工程搜索 “{q}”" + (f"（{pat}）" if pat else "")
    if name == "stage_edit":
        return f"起草修改 {args.get('file', '')}"
    if name == "remove_edit":
        return f"撤销暂存修改 {args.get('edit_id', '')}"
    if name == "list_staged_edits":
        return "检查已暂存修改清单"
    if name == "validate_edits":
        return "校验补丁匹配与 LaTeX 结构"
    if name == "finish":
        return "汇总并提交最终修改方案"
    if name == "report_progress":
        return str(args.get("phase") or "更新思考进度")
    return f"执行工具 {name}"


def _build_initial_user_message(payload, workspace):
    project_title = payload.get("projectTitle") or ""
    main_tex = payload.get("mainTex") or ""
    global_instruction = (payload.get("globalInstruction") or "").strip()
    targets = payload.get("targets") or []
    image_parts = payload.get("imageParts") or []

    catalog = workspace.file_catalog()
    catalog_lines = []
    for item in catalog:
        outline_str = ""
        if item["outline"]:
            heads = [f"L{o['line']} \\{o['kind']}{{{o['title']}}}" for o in item["outline"][:12]]
            outline_str = " | 结构: " + " ; ".join(heads)
        catalog_lines.append(f"- `{item['path']}` ({item['lines']} 行){outline_str}")

    ann_blocks = []
    for idx, ann in enumerate(targets, start=1):
        sf = ann.get("sourceFile") or main_tex
        ls = int(ann.get("sourceLineStart") or 0)
        le = int(ann.get("sourceLineEnd") or ls)
        snippet = ""
        if sf and ls > 0:
            try:
                text = workspace.read_text(sf)
                snippet = _number_lines(text, start=max(1, ls - 18), end=le + 18)
            except ValueError:
                snippet = ""
        block = [
            f"### 批注 #{idx} (id: `{ann['id']}`)",
            f"- PDF 页码：第 {ann.get('page', 1)} 页",
            f"- 初始源码定位：`{sf}`" + (f" 第 {ls}-{le} 行" if ls > 0 else "（未精确定位行号，请结合摘录全工程搜索定位）"),
            f"- 框选区域 PDF 原文摘录：\n{ann.get('extractedText') or '（无文本，可能为公式/图/表区域）'}",
            f"- 用户修改意见：\n{ann.get('comment') or ''}",
        ]
        if snippet:
            block.append(f"- 批注附近初始 LaTeX 上下文（仅供参考，**不要局限于此文件或此章节**）：\n```latex\n{snippet}\n```")
        ann_blocks.append("\n".join(block))

    sections = [
        f"## 工程概览\n- 工程名称：{project_title}\n- 主文件：`{main_tex}`\n- 可编辑文件与章节结构：\n" + ("\n".join(catalog_lines) or "（无）"),
        f"## 全局修改要求\n{global_instruction or '无额外全局要求。请围绕批注意见并结合全文上下文，主动检查并联动修改所有相关章节与文件。'}",
        "## 待处理用户批注\n\n" + ("\n\n".join(ann_blocks) if ann_blocks else "（本次无单独框选批注，请完全依据上方「全局修改要求」检查并修改工程相关章节。）"),
        "## 工作指引\n"
        "1. 你可以随时使用 `read_file`、`search_project`、`list_project_files` 查阅工程内**任意章节和文件**（包括摘要、引言、相关工作、方法、实验、结论、附录、主文件宏定义与 `.bib` 参考文献），**不要局限于仅修改被批注的章节**。\n"
        "2. 每次规划或切换阶段时调用 `report_progress`（可与其他工具同行调用），清晰向用户汇报你的思考、跨章节排查发现和修改计划。\n"
        "3. 使用 `stage_edit` 逐条暂存修改，全部完成后调用 `validate_edits` 检查，再调用 `finish` 提交。",
    ]
    user_text = "\n\n".join(sections)
    if image_parts:
        return [{"type": "text", "text": user_text}, *image_parts]
    return user_text


async def run_revision_graph(payload, model, emit=lambda event: None):
    from langgraph.errors import GraphRecursionError
    from langgraph.graph import END, START, StateGraph

    base_dir = Path(payload["baseDir"]).resolve()
    workspace = ProjectWorkspaceView(payload["srcDir"])
    targets = payload.get("targets") or []
    target_ids = [str(a["id"]) for a in targets if a.get("id")]

    file_hint_lines = {}
    for ann in targets:
        sf = ann.get("sourceFile", "")
        if sf and ann.get("sourceLineStart"):
            file_hint_lines.setdefault(sf, []).append(int(ann["sourceLineStart"]))

    prompt_path = base_dir / "prompts" / "revise_agent_system.txt"
    system_prompt = prompt_path.read_text(encoding="utf-8")
    initial_user = _build_initial_user_message(payload, workspace)

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": initial_user},
    ]

    private_reasoning = {}
    edit_counter = [0]

    async def agent_node(state):
        next_round = state["rounds"] + 1
        budget = _remaining_budget(next_round, state["calls"])
        budget_notice = {
            "role": "system",
            "content": (
                "服务端实时运行预算：" + json.dumps(budget, ensure_ascii=False)
                + "。当前已暂存修改数：" + str(len(state["staged_edits"]))
                + "。当 roundsRemaining <= 3 时，请尽快完成剩余修改、校验并调用 finish，不要继续无休止阅读。"
            ),
        }

        outgoing = []
        for msg in state["messages"]:
            item = dict(msg)
            tcalls = item.get("tool_calls") or []
            if tcalls:
                key = tuple(c["id"] for c in tcalls)
                if key in private_reasoning:
                    item["reasoning_content"] = private_reasoning[key]
            outgoing.append(item)
        outgoing.append(budget_notice)

        if len(json.dumps(outgoing, ensure_ascii=False)) > MAX_CONTEXT_CHARS:
            raise AgentError("修改任务上下文超出预算，请分批勾选批注后重试。")

        emit({
            "type": "agent_round",
            "round": next_round,
            "maxRounds": MAX_ROUNDS,
            "toolCalls": state["calls"],
            "maxToolCalls": MAX_TOOL_CALLS,
            "stagedCount": len(state["staged_edits"]),
            "detail": f"第 {next_round} 轮思考：正在分析论文上下文与修改方案…",
        })

        # Throttle live reasoning_content deltas to the UI
        pending_r = []
        last_flush = [0.0]

        def flush_reasoning(force=False):
            if not pending_r:
                return
            now = monotonic()
            if force or (now - last_flush[0] >= 0.08) or sum(len(s) for s in pending_r) >= 48:
                emit({
                    "type": "thinking_delta",
                    "round": next_round,
                    "delta": "".join(pending_r),
                })
                pending_r.clear()
                last_flush[0] = now

        def on_reasoning_delta(chunk):
            pending_r.append(chunk)
            flush_reasoning(force=False)

        reply = await model.stream_complete(outgoing, REVISION_TOOLS, on_reasoning_delta=on_reasoning_delta)
        flush_reasoning(force=True)

        reasoning_text = reply.pop("reasoning_content", None)
        if reasoning_text and reply.get("tool_calls"):
            key = tuple(c["id"] for c in reply["tool_calls"])
            private_reasoning[key] = reasoning_text

        assistant_text = (reply.get("content") or "").strip()
        if assistant_text:
            emit({
                "type": "model_thought",
                "round": next_round,
                "text": assistant_text[:1200],
            })

        return {
            "messages": state["messages"] + [reply],
            "reply": reply,
            "rounds": next_round,
        }

    def tools_node(state):
        next_messages = list(state["messages"])
        staged_edits = deepcopy(state["staged_edits"])
        read_files = list(state["read_files"])
        trace = list(state["trace"])
        calls = state["calls"]
        done = False
        final_summary = state["final_summary"]
        annotation_responses = list(state["annotation_responses"])

        requested = state["reply"].get("tool_calls") or []
        if not requested:
            next_messages.append({
                "role": "user",
                "content": "请使用原生工具执行阅读、暂存修改（stage_edit）、校验（validate_edits）并调用 finish 提交；不要只输出纯文本。",
            })
            return {"messages": next_messages}

        for call in requested:
            calls += 1
            name = call["function"]["name"]
            budget = _remaining_budget(state["rounds"], calls)
            raw_args_str = call["function"].get("arguments") or "{}"
            args = {}
            parse_err = None
            try:
                args = json.loads(raw_args_str)
                if not isinstance(args, dict):
                    parse_err = "工具参数必须是 JSON 对象。"
            except json.JSONDecodeError as exc:
                parse_err = f"工具参数 JSON 解析失败：{exc}"

            label = _format_tool_label(name, args if isinstance(args, dict) else {})
            if name != "report_progress":
                emit({
                    "type": "tool_started",
                    "tool": name,
                    "label": label,
                    "round": state["rounds"],
                    "toolCalls": calls,
                    "maxToolCalls": MAX_TOOL_CALLS,
                })

            try:
                if done:
                    raise ValueError("任务已完成，后续工具未执行。")
                if parse_err:
                    raise ValueError(parse_err)
                if calls > MAX_TOOL_CALLS:
                    raise ValueError("已达到本轮工具调用上限，请立即调用 finish 提交当前已暂存修改。")

                if name == "report_progress":
                    phase = str(args.get("phase") or "").strip()[:80]
                    completed = str(args.get("completed") or "").strip()[:500]
                    nxt = str(args.get("next") or "").strip()[:300]
                    if not phase or not completed:
                        raise ValueError("report_progress 必须提供非空的 phase 和 completed。")
                    emit({
                        "type": "agent_progress",
                        "phase": phase,
                        "completed": completed,
                        "next": nxt,
                        **budget,
                    })
                    observation = {"reported": True}

                elif name == "list_project_files":
                    catalog = workspace.file_catalog()
                    observation = {"files": catalog, "totalFiles": len(catalog)}

                elif name == "read_file":
                    rel = normalize_rel_path(args.get("path", ""))
                    text = workspace.read_text(rel)
                    all_lines = text.splitlines()
                    total = len(all_lines)
                    start_line = int(args.get("start_line") or 1)
                    if start_line < 1:
                        start_line = 1
                    req_end = args.get("end_line")
                    if req_end is None:
                        end_line = min(total, start_line + 219)
                    else:
                        end_line = min(total, int(req_end))
                    if end_line < start_line:
                        end_line = min(total, start_line + 40)
                    if end_line - start_line + 1 > MAX_READ_LINES:
                        end_line = start_line + MAX_READ_LINES - 1
                    numbered = _number_lines(text, start=start_line, end=end_line)
                    truncated = False
                    if len(numbered) > MAX_READ_CHARS:
                        numbered = numbered[:MAX_READ_CHARS] + "\n...（内容较长已截断，请缩小行号范围继续读取）"
                        truncated = True
                    if rel not in read_files:
                        read_files.append(rel)
                    observation = {
                        "path": rel,
                        "startLine": start_line,
                        "endLine": end_line,
                        "totalLines": total,
                        "hasMore": end_line < total,
                        "truncated": truncated,
                        "content": numbered,
                    }

                elif name == "search_project":
                    query = str(args.get("query") or "").strip()
                    if not query:
                        raise ValueError("search_project 的 query 不能为空。")
                    file_pattern = str(args.get("file_pattern") or "").strip()
                    case_sensitive = bool(args.get("case_sensitive", False))
                    use_regex = bool(args.get("regex", False))
                    flags = 0 if case_sensitive else re.IGNORECASE
                    try:
                        pattern = re.compile(query if use_regex else re.escape(query), flags)
                    except re.error as exc:
                        raise ValueError(f"正则表达式无效：{exc}") from exc

                    matches = []
                    for rel in workspace.editable_files:
                        if file_pattern and not (
                            fnmatch.fnmatch(rel, file_pattern)
                            or fnmatch.fnmatch(Path(rel).name, file_pattern)
                        ):
                            continue
                        text = workspace.read_text(rel)
                        lines = text.splitlines()
                        for idx, ln in enumerate(lines, start=1):
                            if pattern.search(ln):
                                ctx = _number_lines(text, start=max(1, idx - 2), end=min(len(lines), idx + 2))
                                matches.append({"file": rel, "line": idx, "context": ctx})
                                if len(matches) >= 25:
                                    break
                        if len(matches) >= 25:
                            break
                    observation = {
                        "query": query,
                        "matchCount": len(matches),
                        "truncated": len(matches) >= 25,
                        "matches": matches,
                    }

                elif name == "stage_edit":
                    rel = normalize_rel_path(args.get("file", ""))
                    search = str(args.get("search") or "")
                    replace = str(args.get("replace") or "")
                    reason = str(args.get("reason") or "").strip()
                    ann_ids = [str(x) for x in (args.get("annotation_ids") or []) if str(x).strip()]
                    req_edit_id = str(args.get("edit_id") or "").strip()
                    if not search:
                        raise ValueError("search 不能为空。")
                    if search == replace:
                        raise ValueError("replace 与 search 完全一致，未产生任何修改。")

                    # Validate against current workspace file
                    _ = workspace.read_text(rel)
                    trial_edits = deepcopy(staged_edits)
                    replaced_idx = None
                    if req_edit_id:
                        for i, item in enumerate(trial_edits):
                            if item["id"] == req_edit_id:
                                replaced_idx = i
                                break
                    if replaced_idx is not None:
                        edit_id = req_edit_id
                        new_entry = {
                            "id": edit_id,
                            "file": rel,
                            "search": search,
                            "replace": replace,
                            "reason": reason,
                            "annotation_ids": ann_ids,
                        }
                        trial_edits[replaced_idx] = new_entry
                    else:
                        edit_counter[0] += 1
                        edit_id = req_edit_id or f"edit-{edit_counter[0]}"
                        new_entry = {
                            "id": edit_id,
                            "file": rel,
                            "search": search,
                            "replace": replace,
                            "reason": reason,
                            "annotation_ids": ann_ids,
                        }
                        trial_edits.append(new_entry)

                    file_edits_only = [e for e in trial_edits if e["file"] == rel]
                    sim_map, sim_errors = _simulate_file_edits(workspace, file_edits_only, file_hint_lines)
                    if sim_errors:
                        raise ValueError("；".join(sim_errors))

                    file_state = sim_map[rel]
                    integrity_errors = check_latex_integrity(rel, file_state["before"], file_state["after"])
                    matched_mode = file_state["applied"][-1]["matchMode"] if file_state["applied"] else "exact"
                    staged_edits = trial_edits

                    unified = "".join(difflib.unified_diff(
                        file_state["before"].splitlines(keepends=True),
                        file_state["after"].splitlines(keepends=True),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                        n=2,
                    ))
                    added = sum(1 for ln in unified.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
                    removed = sum(1 for ln in unified.splitlines() if ln.startswith("-") and not ln.startswith("---"))

                    emit({
                        "type": "edit_staged",
                        "editId": edit_id,
                        "file": rel,
                        "reason": reason,
                        "matchMode": matched_mode,
                        "addedLines": added,
                        "removedLines": removed,
                        "totalStaged": len(staged_edits),
                        "warnings": integrity_errors,
                    })
                    observation = {
                        "staged": True,
                        "editId": edit_id,
                        "file": rel,
                        "matchMode": matched_mode,
                        "fileAddedLines": added,
                        "fileRemovedLines": removed,
                        "totalStagedEdits": len(staged_edits),
                        "integrityWarnings": integrity_errors,
                    }

                elif name == "remove_edit":
                    target_id = str(args.get("edit_id") or "").strip()
                    before_len = len(staged_edits)
                    staged_edits = [e for e in staged_edits if e["id"] != target_id]
                    if len(staged_edits) == before_len:
                        raise ValueError(f"未找到暂存修改 {target_id}。")
                    observation = {"removed": target_id, "remainingEdits": len(staged_edits)}

                elif name == "list_staged_edits":
                    observation = {
                        "count": len(staged_edits),
                        "edits": [
                            {
                                "id": e["id"],
                                "file": e["file"],
                                "reason": e["reason"],
                                "annotation_ids": e.get("annotation_ids", []),
                            }
                            for e in staged_edits
                        ],
                    }

                elif name in {"validate_edits", "finish"}:
                    val_errors = []
                    val_warnings = []
                    if not staged_edits:
                        val_errors.append("尚未暂存任何修改，请先使用 stage_edit 添加至少一条修改。")

                    sim_map, sim_errors = _simulate_file_edits(workspace, staged_edits, file_hint_lines)
                    val_errors.extend(sim_errors)

                    touched_files = []
                    for rel, fstate in sim_map.items():
                        if fstate["before"] != fstate["after"]:
                            touched_files.append(rel)
                            val_errors.extend(check_latex_integrity(rel, fstate["before"], fstate["after"]))

                    if staged_edits and not touched_files and not sim_errors:
                        val_errors.append("所有暂存修改应用后未产生实际文件内容变化。")

                    if name == "finish":
                        summary = str(args.get("summary") or "").strip()
                        raw_responses = args.get("annotation_responses")
                        if not summary:
                            val_errors.append("finish 必须提供非空的 summary。")
                        if not isinstance(raw_responses, list):
                            val_errors.append("finish 的 annotation_responses 必须是数组。")
                        else:
                            resp_by_id = {
                                str(r.get("annotation_id") or "").strip(): r
                                for r in raw_responses
                                if isinstance(r, dict)
                            }
                            missing_ids = [aid for aid in target_ids if aid not in resp_by_id]
                            if missing_ids:
                                val_errors.append(
                                    "annotation_responses 缺少以下待处理批注的回应：" + ", ".join(missing_ids)
                                )

                    valid = not val_errors
                    emit({
                        "type": "validation_result",
                        "valid": valid,
                        "touchedFiles": touched_files,
                        "errorCount": len(val_errors),
                        "errors": val_errors[:6],
                    })
                    observation = {
                        "valid": valid,
                        "touchedFiles": touched_files,
                        "stagedCount": len(staged_edits),
                        "errors": val_errors[:20],
                        "warnings": val_warnings[:10],
                    }
                    if name == "finish" and valid:
                        done = True
                        final_summary = str(args.get("summary") or "").strip()
                        annotation_responses = [
                            {
                                "annotation_id": str(r.get("annotation_id") or "").strip(),
                                "status": str(r.get("status") or "applied").strip(),
                                "explanation": str(r.get("explanation") or "").strip(),
                            }
                            for r in (args.get("annotation_responses") or [])
                            if isinstance(r, dict)
                        ]

                else:
                    raise ValueError(f"未知工具：{name}")

                if name != "report_progress":
                    summary_brief = _tool_result_brief(name, observation)
                    emit({
                        "type": "tool_finished",
                        "tool": name,
                        "label": label,
                        "ok": True,
                        "summary": summary_brief,
                        "round": state["rounds"],
                        "toolCalls": calls,
                    })
                trace.append({"round": state["rounds"], "tool": name, "label": label, "ok": True})

            except Exception as exc:
                err_text = str(exc)[:1000]
                observation = {"error": err_text}
                if name != "report_progress":
                    emit({
                        "type": "tool_finished",
                        "tool": name,
                        "label": label,
                        "ok": False,
                        "summary": err_text,
                        "round": state["rounds"],
                        "toolCalls": calls,
                    })
                trace.append({"round": state["rounds"], "tool": name, "label": label, "ok": False, "error": err_text})

            next_messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(observation, ensure_ascii=False),
            })

        return {
            "messages": next_messages,
            "staged_edits": staged_edits,
            "read_files": read_files,
            "trace": trace,
            "calls": calls,
            "done": done,
            "final_summary": final_summary,
            "annotation_responses": annotation_responses,
        }

    graph = StateGraph(RevisionState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tools_node)
    graph.add_edge(START, "agent")
    graph.add_edge("agent", "tools")
    graph.add_conditional_edges(
        "tools",
        lambda s: "done" if s["done"] else "continue",
        {"done": END, "continue": "agent"},
    )

    try:
        final = await graph.compile().ainvoke(
            {
                "messages": messages,
                "reply": {},
                "rounds": 0,
                "calls": 0,
                "staged_edits": [],
                "read_files": [],
                "trace": [],
                "done": False,
                "final_summary": "",
                "annotation_responses": [],
            },
            {"recursion_limit": MAX_ROUNDS * 2 + 4},
        )
    except GraphRecursionError as exc:
        raise AgentError("LangGraph 修改达到轮数上限，尚未完成校验提交，请分批处理批注后重试。") from exc

    parsed = {
        "summary": final["final_summary"] or "已完成 LangGraph 全文协作修改",
        "annotation_responses": final["annotation_responses"],
        "edits": [
            {
                "file": e["file"],
                "search": e["search"],
                "replace": e["replace"],
                "reason": e["reason"],
            }
            for e in final["staged_edits"]
        ],
    }
    agent_meta = {
        "engine": "langgraph",
        "rounds": final["rounds"],
        "toolCalls": final["calls"],
        "readFiles": final["read_files"],
        "touchedFiles": sorted({e["file"] for e in final["staged_edits"]}),
        "trace": final["trace"],
        "usage": getattr(model, "usage", []),
    }
    return parsed, agent_meta


def _tool_result_brief(name, obs):
    if not isinstance(obs, dict):
        return ""
    if name == "list_project_files":
        return f"共 {obs.get('totalFiles', 0)} 个可编辑文件"
    if name == "read_file":
        return f"已读取 {obs.get('path', '')} L{obs.get('startLine', 1)}-{obs.get('endLine', 1)}/{obs.get('totalLines', 0)}"
    if name == "search_project":
        return f"找到 {obs.get('matchCount', 0)} 处匹配"
    if name == "stage_edit":
        return f"{obs.get('file', '')} (+{obs.get('fileAddedLines', 0)} -{obs.get('fileRemovedLines', 0)}, {obs.get('matchMode', 'exact')})"
    if name == "remove_edit":
        return f"已移除 {obs.get('removed', '')}"
    if name == "list_staged_edits":
        return f"共 {obs.get('count', 0)} 条暂存修改"
    if name in {"validate_edits", "finish"}:
        if obs.get("valid"):
            files = obs.get("touchedFiles") or []
            return f"校验通过（涉及 {len(files)} 个文件）"
        errs = obs.get("errors") or []
        return f"发现 {len(errs)} 项问题待修正"
    return ""


def run_revision_agent(base_dir, payload, *, on_event=None, paper_lantern_dir=None):
    """Run LangGraph revision agent in-process if available, else via the configured LangGraph Python runtime."""
    emit = on_event or (lambda _evt: None)
    try:
        import langgraph.graph  # noqa: F401
        in_process = True
    except ImportError:
        in_process = False

    if in_process:
        conn = payload["connection"]
        model = RevisionAgentModel(
            api_key=conn["apiKey"],
            model=conn["model"],
            base_url=conn["baseUrl"],
            think_mode=conn.get("thinkMode", False),
            custom_prompt=payload.get("customPrompt", ""),
            timeout=150,
        )
        return asyncio.run(run_revision_graph(payload, model, emit=emit))

    from backend.agent_bridge import run_agent_worker

    result = None
    events = run_agent_worker(
        base_dir,
        payload,
        "backend.revision_agent",
        status="正在启动 LangGraph 修改 Agent…",
        timeout=600,
        paper_lantern_dir=paper_lantern_dir,
    )
    try:
        for event in events:
            ev_type = event.get("type")
            if ev_type == "result":
                result = (event["parsed"], event["agentMeta"])
            elif ev_type == "heartbeat":
                emit(event)
            else:
                emit(event)
    finally:
        events.close()

    if result is None:
        raise AgentError("LangGraph 修改 Agent 未返回有效修改方案。")
    return result


def main():
    def emit(event):
        print(json.dumps(event, ensure_ascii=False), flush=True)

    try:
        payload = json.load(sys.stdin)
        conn = payload["connection"]
        model = RevisionAgentModel(
            api_key=conn["apiKey"],
            model=conn["model"],
            base_url=conn["baseUrl"],
            think_mode=conn.get("thinkMode", False),
            custom_prompt=payload.get("customPrompt", ""),
            timeout=150,
        )
        parsed, agent_meta = asyncio.run(run_revision_graph(payload, model, emit=emit))
        emit({"type": "result", "parsed": parsed, "agentMeta": agent_meta})
        emit({"type": "done"})
        return 0
    except ImportError:
        emit({
            "type": "error",
            "errorCode": "missing_langgraph",
            "error": "未找到 LangGraph 依赖，请确保 E:\\openmoonlight\\.cache\\reading-agent-venv 可用或安装 langgraph。",
        })
        return 1
    except AgentError as exc:
        emit({"type": "error", "errorCode": exc.error_code, "error": str(exc)})
        return 1
    except ValueError as exc:
        emit({"type": "error", "error": str(exc)})
        return 1
    except Exception as exc:
        emit({"type": "error", "error": f"LangGraph 修改 Agent 运行失败：{exc}"})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
