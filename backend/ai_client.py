"""OpenAI-compatible AI client with LaTeX-safe JSON repair (reused from Paper Lantern)."""

import io
import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

from backend.config_store import get_ai_credentials, load_config, unprotect_secret

DEFAULT_API_BASE_URL = "https://api.openai.com/v1"
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_JSON_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


class AIResponseError(RuntimeError):
    def __init__(self, message, raw=None):
        super().__init__(message)
        self.raw = raw


def build_chat_completions_url(base_url):
    cleaned = str(base_url or DEFAULT_API_BASE_URL).strip().rstrip("/")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    return f"{cleaned}/chat/completions"


def build_models_url(base_url):
    parts = urlparse(str(base_url).strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("请填写有效的 HTTP 或 HTTPS 接口地址。")
    path = parts.path.rstrip("/")
    if path.endswith("/chat/completions"):
        path = path[:-len("/chat/completions")]
    if not path.endswith("/models"):
        path += "/models"
    return parts._replace(path=path, fragment="").geturl()


def repair_model_json_backslashes(text):
    r"""Escape lone LaTeX backslashes inside JSON strings (e.g. \frac, \theta, \section)."""
    repaired = []
    in_string = False
    math_delimiter = ""
    index = 0
    length = len(text)

    while index < length:
        char = text[index]
        if not in_string:
            repaired.append(char)
            if char == '"':
                in_string = True
            index += 1
            continue

        if char == '"':
            repaired.append(char)
            in_string = False
            math_delimiter = ""
            index += 1
            continue

        if char == "$":
            delimiter = "$$" if text.startswith("$$", index) else "$"
            repaired.append(delimiter)
            if not math_delimiter:
                math_delimiter = delimiter
            elif math_delimiter == delimiter:
                math_delimiter = ""
            index += len(delimiter)
            continue

        if char != "\\":
            repaired.append(char)
            index += 1
            continue

        if index + 1 >= length:
            repaired.append("\\\\")
            index += 1
            continue

        escape = text[index + 1]
        if escape == "\\":
            repaired.append("\\\\")
            index += 2
            continue

        if escape in "([":
            repaired.append("\\\\")
            math_delimiter = f"\\{escape}"
            index += 1
            continue

        matching_open = {")": "\\(", "]": "\\["}.get(escape)
        if matching_open and math_delimiter == matching_open:
            repaired.append("\\\\")
            math_delimiter = ""
            index += 1
            continue

        unicode_escape_is_valid = (
            escape == "u"
            and index + 5 < length
            and all(ch in _JSON_HEX_DIGITS for ch in text[index + 2:index + 6])
        )
        structural_escape_is_valid = escape in '"/'
        # In LaTeX strings, \textbf, \begin, \frac, \ref, \node start with valid JSON escape letters
        # (t, b, f, r, n). Treat them as LaTeX commands when followed by more ASCII letters,
        # except common \n / \t used as JSON whitespace escapes when NOT part of a LaTeX macro.
        next_is_alpha = index + 2 < length and text[index + 2].isascii() and text[index + 2].isalpha()
        is_latex_macro = escape in "bfnrt" and next_is_alpha and (
            math_delimiter
            or escape in "bfr"
            or (escape == "t" and text[index:index + 5] in {"\\text", "\\tabl", "\\titl", "\\thet", "\\time", "\\top", "\\tiny", "\\to"})
            or (escape == "n" and text[index:index + 5] in {"\\newc", "\\newp", "\\node", "\\norm", "\\not", "\\numb", "\\nabl"})
        )
        control_escape_is_valid = escape in "bfnrt" and not is_latex_macro

        if not (unicode_escape_is_valid or structural_escape_is_valid or control_escape_is_valid):
            repaired.append("\\\\")
            index += 1
            continue

        repaired.append(text[index:index + (6 if unicode_escape_is_valid else 2)])
        index += 6 if unicode_escape_is_valid else 2

    return "".join(repaired)


def parse_model_json_response(content):
    text = str(content or "")
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    repaired = repair_model_json_backslashes(text)
    try:
        return json.loads(repaired)
    except json.JSONDecodeError as exc:
        if exc.msg != "Invalid control character at":
            raise
        return json.loads(repaired, strict=False)


def apply_ai_think_mode(payload, think_mode=False, chat_completions_url=""):
    next_payload = dict(payload)
    model = str(next_payload.get("model", "")).strip().lower()
    endpoint = str(chat_completions_url or "").strip().lower()
    is_deepseek = "deepseek" in model or "deepseek" in endpoint
    if is_deepseek:
        next_payload["thinking"] = {"type": "enabled" if think_mode else "disabled"}
    if think_mode:
        next_payload.setdefault("reasoning_effort", "high" if is_deepseek else "medium")
    else:
        next_payload.pop("reasoning_effort", None)
    return next_payload


def open_ai_request(request, timeout):
    """Try direct HTTPS once when a configured proxy resets the connection."""
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except (urllib.error.URLError, ConnectionResetError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        reset = isinstance(reason, ConnectionResetError) or getattr(reason, "winerror", None) == 10054
        proxy = urllib.request.getproxies().get(urlparse(request.full_url).scheme)
        if not reset or not proxy or urllib.request.proxy_bypass(urlparse(request.full_url).hostname):
            raise
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        direct = urllib.request.Request(
            request.full_url,
            data=request.data,
            headers={
                key: value for key, value in request.header_items()
                if key.lower() not in {"proxy-authorization", "host", "content-length"}
            },
            method=request.get_method(),
        )
        return opener.open(direct, timeout=timeout)


def open_chat_completion_request(request, timeout):
    """Retry if provider rejects explicit temperature parameter."""
    try:
        return open_ai_request(request, timeout)
    except urllib.error.HTTPError as exc:
        if exc.code != 400:
            raise
        body = exc.read()
        detail = body.decode("utf-8", errors="replace").lower()
        payload = json.loads(request.data.decode("utf-8"))
        if "temperature" not in payload or "temperature" not in detail or not any(
            marker in detail for marker in ("only", "unsupported", "not supported", "invalid", "not allowed")
        ):
            raise urllib.error.HTTPError(exc.url, exc.code, exc.msg, exc.headers, io.BytesIO(body)) from exc
        payload.pop("temperature")
        retry = urllib.request.Request(
            request.full_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                key: value for key, value in request.header_items()
                if key.lower() not in {"content-length", "transfer-encoding"}
            },
            method=request.get_method(),
        )
        return open_ai_request(retry, timeout)


def parse_chat_completion_response(response):
    body = response.read().decode("utf-8-sig", errors="replace").strip()
    if not body:
        raise ValueError("AI 接口返回了空响应，请检查接口地址或稍后重试。")
    try:
        result = json.loads(body)
    except json.JSONDecodeError as exc:
        if body.startswith(("<", "<!")):
            message = "AI 接口返回了网页而非 JSON，请检查 Base URL 是否包含 /v1 路径。"
        elif body.startswith(("data:", ":", "event:")):
            message = "AI 接口在非流式请求中返回了事件流，请检查 Chat Completions 兼容配置。"
        else:
            message = "AI 接口返回了无法解析的非 JSON 响应，请检查 API 服务或代理配置。"
        raise ValueError(message) from exc
    if not isinstance(result, dict):
        raise ValueError("AI 接口响应格式不正确。")
    if result.get("error") or not isinstance(result.get("choices"), list) or not result["choices"]:
        err = result.get("error")
        err_msg = err.get("message") if isinstance(err, dict) else str(err or "")
        raise ValueError(f"AI 接口未返回有效的 choices：{err_msg}" if err_msg else "AI 接口未返回有效的 choices。")
    return result


def send_chat_completion(api_key, chat_completions_url, payload, timeout=180):
    request = urllib.request.Request(
        chat_completions_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with open_chat_completion_request(request, timeout) as response:
        return parse_chat_completion_response(response)


def call_json_completion(base_dir, messages, *, module="revise", profile_id=None, temperature=0.15, timeout=180):
    api_key, model, base_url, think_mode, custom_prompt = get_ai_credentials(base_dir, module=module, profile_id=profile_id)
    if not api_key or api_key in {"sk-your-api-key", "sk-your-real-api-key"}:
        raise ValueError("尚未配置 AI API 密钥，请先点击设置填写接口地址与密钥（也可从 Paper Lantern 一键导入）。")
    final_messages = list(messages)
    if custom_prompt:
        instruction = "个性化写作要求（请在不破坏 JSON 输出格式与 LaTeX 编译正确性的前提下遵守）：\n" + custom_prompt
        if final_messages and final_messages[0].get("role") == "system" and isinstance(final_messages[0].get("content"), str):
            final_messages[0] = {**final_messages[0], "content": final_messages[0]["content"] + "\n\n" + instruction}
        else:
            final_messages.insert(0, {"role": "system", "content": instruction})

    url = build_chat_completions_url(base_url)
    payload = apply_ai_think_mode({
        "model": model,
        "temperature": temperature,
        "response_format": {"type": "json_object"},
        "messages": final_messages,
    }, think_mode=think_mode, chat_completions_url=url)

    try:
        raw = send_chat_completion(api_key, url, payload, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 400 and "response_format" in payload:
            fallback = dict(payload)
            fallback.pop("response_format", None)
            raw = send_chat_completion(api_key, url, fallback, timeout=timeout)
        else:
            body = exc.read().decode("utf-8", errors="replace")[:400]
            raise AIResponseError(f"AI 接口返回 HTTP {exc.code}：{body}") from exc

    content = raw["choices"][0]["message"].get("content", "")
    try:
        parsed = parse_model_json_response(content)
    except json.JSONDecodeError as exc:
        raise AIResponseError(f"AI 返回内容不是有效 JSON：{exc}", raw=content) from exc
    return parsed, raw


def resolve_ai_settings_input(base_dir, payload):
    if not isinstance(payload, dict):
        raise ValueError("AI 配置必须是对象。")
    config = load_config(base_dir)
    ai_payload = payload.get("ai", {}) if isinstance(payload.get("ai"), dict) else {}
    saved_ai = config.get("ai", {})
    if ai_payload.get("id"):
        saved_ai = next((p for p in saved_ai.get("profiles", []) if p["id"] == ai_payload["id"]), {})
    api_key = str(ai_payload.get("apiKey", "")).strip() or unprotect_secret(saved_ai.get("apiKey", "")).strip()
    model = str(ai_payload.get("model", "")).strip() or str(saved_ai.get("model", "")).strip() or "gpt-4o-mini"
    base_url = str(ai_payload.get("baseUrl", "")).strip() or str(saved_ai.get("baseUrl", "")).strip() or DEFAULT_API_BASE_URL
    think_mode = bool(ai_payload.get("thinkMode", saved_ai.get("thinkMode", False)))
    return api_key, model, base_url, think_mode


def list_ai_models(base_dir, payload):
    api_key, _model, base_url, _think_mode = resolve_ai_settings_input(base_dir, payload)
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(build_models_url(base_url), headers=headers, method="GET")
    with open_ai_request(request, timeout=20) as response:
        raw = response.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("模型列表过大，请手动填写模型 ID。")
    data = json.loads(raw.decode("utf-8-sig"))
    entries = data.get("data") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError("接口未返回有效的模型列表，仍可手动填写模型 ID。")
    models = {item["id"].strip() for item in entries if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()}
    return sorted(models, key=lambda m: (m.casefold(), m))


def test_ai_api(base_dir, payload):
    api_key, model, base_url, think_mode = resolve_ai_settings_input(base_dir, payload)
    if not api_key or api_key in {"sk-your-api-key", "sk-your-real-api-key"}:
        raise ValueError("缺少 AI API 密钥，请先输入密钥。")
    url = build_chat_completions_url(base_url)
    upstream_payload = apply_ai_think_mode({
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": "You are testing an AI API connection. Reply with exactly: OK"},
            {"role": "user", "content": "Connection test."},
        ],
    }, think_mode=think_mode, chat_completions_url=url)
    raw = send_chat_completion(api_key, url, upstream_payload, timeout=30)
    content = raw.get("choices", [{}])[0].get("message", {}).get("content", "")
    return {
        "ok": True,
        "baseUrl": base_url.rstrip("/"),
        "model": raw.get("model") or model,
        "message": str(content or "").strip()[:200],
    }
