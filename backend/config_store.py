"""Configuration and DPAPI secret storage (reused and adapted from Paper Lantern)."""

import base64
import ctypes
import json
import os
import tempfile
import threading
import uuid
from ctypes import wintypes
from pathlib import Path

CONFIG_FILE_NAME = "marktotex_config.json"
LEGACY_CONFIG_FILE_NAME = "latexlantern_config.json"
CONFIG_LOCK = threading.RLock()

AI_MODULES = (
    ("revise", "批注改写", "根据 PDF 框选批注汇总修改 LaTeX 源码"),
    ("fixCompile", "编译纠错", "根据 LaTeX 编译错误日志自动定位并修复语法问题"),
    ("polish", "学术润色", "对选中段落进行学术表达优化与语法检查"),
)

AI_PROFILE_FIELDS = ("baseUrl", "model", "thinkMode", "apiKey", "apiKeyTail")


def config_path(base_dir):
    return Path(base_dir) / ".env" / CONFIG_FILE_NAME


def default_config():
    return {
        "ai": {
            "baseUrl": os.environ.get("AI_API_BASE_URL", os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")),
            "model": os.environ.get("AI_MODEL", "gpt-4o-mini"),
            "thinkMode": os.environ.get("AI_THINK_MODE", "").lower() in {"1", "true", "yes", "on"},
            "apiKey": protect_secret(os.environ.get("AI_API_KEY", "")),
            "apiKeyTail": secret_tail(os.environ.get("AI_API_KEY", "")),
        },
        "latex": {
            "compiler": os.environ.get("LATEX_COMPILER", "auto"),
            "texBinDir": os.environ.get("TEX_BIN_DIR", ""),
            "timeoutSeconds": 120,
            "autoCompileAfterAi": True,
            "sendRegionImage": False,
            "remoteCompilerUrl": "",
        },
    }


def load_config(base_dir):
    path = config_path(base_dir)
    if not path.exists():
        path = path.with_name(LEGACY_CONFIG_FILE_NAME)
    if not path.exists():
        config = default_config()
        normalize_ai_profiles(config)
        return config
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    merged = default_config()
    for section in ("ai", "latex"):
        if isinstance(data.get(section), dict):
            merged[section].update(data[section])
    normalize_ai_profiles(merged)
    return merged


def normalize_ai_profiles(config):
    """Keep legacy AI fields synchronized with the selected profile."""
    ai = config.setdefault("ai", {})
    profiles = ai.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        profiles = [{
            "id": "default",
            "name": "默认配置",
            **{key: ai.get(key, False if key == "thinkMode" else "") for key in AI_PROFILE_FIELDS},
        }]
    ai["profiles"] = profiles
    active = next((profile for profile in profiles if profile["id"] == ai.get("activeProfileId")), profiles[0])
    ai["activeProfileId"] = active["id"]
    for key in AI_PROFILE_FIELDS:
        ai[key] = active.get(key, False if key == "thinkMode" else "")
    saved_modules = ai.get("modules") if isinstance(ai.get("modules"), dict) else {}
    profile_ids = {profile["id"] for profile in profiles}
    modules = {}
    for module_id, _name, _description in AI_MODULES:
        setting = saved_modules.get(module_id, {})
        setting = setting if isinstance(setting, dict) else {}
        profile_id = setting.get("profileId", "")
        modules[module_id] = {
            "profileId": profile_id if profile_id in profile_ids else "",
            "thinkMode": bool(setting.get("thinkMode", ai.get("thinkMode", False))),
            "customPrompt": setting.get("customPrompt", "") if isinstance(setting.get("customPrompt", ""), str) else "",
        }
    ai["modules"] = modules


def update_ai_profile(profile, payload):
    for key in ("name", "baseUrl", "model"):
        if key in payload:
            profile[key] = str(payload[key] or "").strip()
    if "thinkMode" in payload:
        profile["thinkMode"] = bool(payload["thinkMode"])
    api_key = str(payload.get("apiKey") or "").strip()
    if api_key:
        profile["apiKey"] = protect_secret(api_key)
        profile["apiKeyTail"] = secret_tail(api_key)


def save_ai_profiles(current, payload):
    ai = current["ai"]
    if "profiles" in payload:
        incoming = payload["profiles"]
        if not isinstance(incoming, list) or not incoming:
            raise ValueError("至少保留一组 AI 配置。")
        existing = {profile["id"]: profile for profile in ai["profiles"]}
        profiles = []
        seen = set()
        for item in incoming:
            if not isinstance(item, dict):
                raise ValueError("AI 配置必须是对象。")
            profile_id = str(item.get("id") or uuid.uuid4().hex).strip()
            if not profile_id or profile_id in seen:
                raise ValueError("AI 配置 ID 不能为空或重复。")
            seen.add(profile_id)
            profile = dict(existing.get(profile_id, {
                "id": profile_id,
                "name": "新配置",
                "baseUrl": "",
                "model": "",
                "thinkMode": False,
                "apiKey": "",
                "apiKeyTail": "",
            }))
            update_ai_profile(profile, item)
            profiles.append(profile)
        ai["profiles"] = profiles
    elif any(key in payload for key in (*AI_PROFILE_FIELDS, "name")):
        active = next(profile for profile in ai["profiles"] if profile["id"] == ai["activeProfileId"])
        update_ai_profile(active, payload)
    if "activeProfileId" in payload:
        profile_id = str(payload["activeProfileId"])
        if not any(profile["id"] == profile_id for profile in ai["profiles"]):
            raise ValueError("当前 AI 配置不存在。")
        ai["activeProfileId"] = profile_id
    if "modules" in payload:
        if not isinstance(payload["modules"], dict):
            raise ValueError("模块配置必须是对象。")
        valid_modules = {item[0] for item in AI_MODULES}
        profile_ids = {profile["id"] for profile in ai["profiles"]}
        for module_id, setting in payload["modules"].items():
            if module_id not in valid_modules or not isinstance(setting, dict):
                raise ValueError("未知模块或无效的模块配置。")
            current_setting = dict(ai["modules"].get(module_id, {}))
            if "profileId" in setting:
                profile_id = str(setting["profileId"] or "")
                if profile_id and profile_id not in profile_ids:
                    raise ValueError("模块所选的 AI 配置不存在。")
                current_setting["profileId"] = profile_id
            if "thinkMode" in setting:
                current_setting["thinkMode"] = bool(setting["thinkMode"])
            if "customPrompt" in setting:
                if not isinstance(setting["customPrompt"], str):
                    raise ValueError("个性化提示词必须是文本。")
                current_setting["customPrompt"] = setting["customPrompt"]
            ai["modules"][module_id] = current_setting
    normalize_ai_profiles(current)


def save_config(base_dir, payload):
    with CONFIG_LOCK:
        return _save_config(base_dir, payload)


def _save_config(base_dir, payload):
    current = load_config(base_dir)
    if isinstance(payload.get("ai"), dict):
        save_ai_profiles(current, payload["ai"])
    if isinstance(payload.get("latex"), dict):
        lx = payload["latex"]
        if "compiler" in lx:
            current["latex"]["compiler"] = str(lx["compiler"] or "auto").strip()
        if "texBinDir" in lx:
            current["latex"]["texBinDir"] = str(lx["texBinDir"] or "").strip()
        if "timeoutSeconds" in lx:
            try:
                current["latex"]["timeoutSeconds"] = max(15, min(600, int(lx["timeoutSeconds"])))
            except (TypeError, ValueError):
                pass
        if "autoCompileAfterAi" in lx:
            current["latex"]["autoCompileAfterAi"] = bool(lx["autoCompileAfterAi"])
        if "sendRegionImage" in lx:
            current["latex"]["sendRegionImage"] = bool(lx["sendRegionImage"])
        if "remoteCompilerUrl" in lx:
            current["latex"]["remoteCompilerUrl"] = str(lx["remoteCompilerUrl"] or "").strip()
    ensure_secret_tails(current)
    path = config_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(current, temporary, ensure_ascii=False, indent=2)
        os.replace(temporary_path, path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()
    return current


def import_paper_lantern_ai_config(base_dir, paper_lantern_dir=r"E:\openmoonlight"):
    """Optionally import AI profiles from a local Paper Lantern installation."""
    src_path = Path(paper_lantern_dir) / ".env" / "paperlantern_config.json"
    if not src_path.exists():
        raise FileNotFoundError(f"未找到 Paper Lantern 配置文件：{src_path}")
    raw = json.loads(src_path.read_text(encoding="utf-8"))
    src_ai = raw.get("ai")
    if not isinstance(src_ai, dict):
        raise ValueError("Paper Lantern 配置文件中不包含 AI 配置。")
    profiles = src_ai.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        profiles = [{
            "id": "paperlantern-default",
            "name": "Paper Lantern 默认配置",
            "baseUrl": src_ai.get("baseUrl", ""),
            "model": src_ai.get("model", ""),
            "thinkMode": bool(src_ai.get("thinkMode", False)),
            "apiKey": src_ai.get("apiKey", ""),
            "apiKeyTail": src_ai.get("apiKeyTail", ""),
        }]
    with CONFIG_LOCK:
        current = load_config(base_dir)
        imported = []
        for item in profiles:
            if not isinstance(item, dict):
                continue
            secret = unprotect_secret(item.get("apiKey", ""))
            imported.append({
                "id": str(item.get("id") or uuid.uuid4().hex),
                "name": str(item.get("name") or "导入配置"),
                "baseUrl": str(item.get("baseUrl") or ""),
                "model": str(item.get("model") or ""),
                "thinkMode": bool(item.get("thinkMode", False)),
                "apiKey": protect_secret(secret) if secret else "",
                "apiKeyTail": secret_tail(secret),
            })
        if not imported:
            raise ValueError("未读取到有效的 AI 配置。")
        current["ai"]["profiles"] = imported
        active_id = src_ai.get("activeProfileId")
        current["ai"]["activeProfileId"] = active_id if any(p["id"] == active_id for p in imported) else imported[0]["id"]
        normalize_ai_profiles(current)
        path = config_path(base_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        return current


def public_config(config):
    normalize_ai_profiles(config)
    return {
        "ai": {
            "modules": config["ai"]["modules"],
            "moduleDefinitions": [
                {"id": key, "name": name, "description": description}
                for key, name, description in AI_MODULES
            ],
            "activeProfileId": config["ai"]["activeProfileId"],
            "profiles": [public_ai_profile(profile) for profile in config["ai"]["profiles"]],
            "baseUrl": config.get("ai", {}).get("baseUrl", ""),
            "model": config.get("ai", {}).get("model", ""),
            "thinkMode": bool(config.get("ai", {}).get("thinkMode", False)),
            "hasApiKey": bool(unprotect_secret(config.get("ai", {}).get("apiKey", ""))),
            "apiKeyTail": config.get("ai", {}).get("apiKeyTail", "") or secret_tail(unprotect_secret(config.get("ai", {}).get("apiKey", ""))),
        },
        "latex": {
            "compiler": config.get("latex", {}).get("compiler", "auto"),
            "texBinDir": config.get("latex", {}).get("texBinDir", ""),
            "timeoutSeconds": int(config.get("latex", {}).get("timeoutSeconds", 120)),
            "autoCompileAfterAi": bool(config.get("latex", {}).get("autoCompileAfterAi", True)),
            "sendRegionImage": bool(config.get("latex", {}).get("sendRegionImage", False)),
            "remoteCompilerUrl": config.get("latex", {}).get("remoteCompilerUrl", ""),
        },
    }


def public_ai_profile(profile):
    secret = unprotect_secret(profile.get("apiKey", ""))
    return {
        "id": profile["id"],
        "name": profile.get("name", ""),
        "baseUrl": profile.get("baseUrl", ""),
        "model": profile.get("model", ""),
        "thinkMode": bool(profile.get("thinkMode", False)),
        "hasApiKey": bool(secret),
        "apiKeyTail": profile.get("apiKeyTail", "") or secret_tail(secret),
    }


def get_ai_credentials(base_dir, module=None, profile_id=None):
    """Resolve (api_key, model, base_url, think_mode, custom_prompt) for a call."""
    config = load_config(base_dir)
    ai = config.get("ai", {})
    profiles = {p["id"]: p for p in ai.get("profiles", [])}
    chosen_id = profile_id or ""
    custom_prompt = ""
    think_override = None

    if module:
        mod_cfg = ai.get("modules", {}).get(module, {})
        if not chosen_id:
            chosen_id = mod_cfg.get("profileId", "")
        custom_prompt = str(mod_cfg.get("customPrompt", "") or "").strip()
        if "thinkMode" in mod_cfg:
            think_override = bool(mod_cfg["thinkMode"])

    profile = profiles.get(chosen_id) or profiles.get(ai.get("activeProfileId")) or (next(iter(profiles.values())) if profiles else {})
    api_key = unprotect_secret(profile.get("apiKey", "")).strip()
    model = str(profile.get("model", "") or "gpt-4o-mini").strip()
    base_url = str(profile.get("baseUrl", "") or "https://api.openai.com/v1").strip()
    think_mode = bool(profile.get("thinkMode", False)) if think_override is None else think_override
    return api_key, model, base_url, think_mode, custom_prompt


def secret_tail(value):
    text = str(value or "")
    return text[-4:] if text else ""


def ensure_secret_tails(config):
    for profile in config.get("ai", {}).get("profiles", []):
        secret = unprotect_secret(profile.get("apiKey", ""))
        profile["apiKeyTail"] = secret_tail(secret)
    normalize_ai_profiles(config)
    ai_secret = unprotect_secret(config.get("ai", {}).get("apiKey", ""))
    if ai_secret and not config["ai"].get("apiKeyTail"):
        config["ai"]["apiKeyTail"] = secret_tail(ai_secret)


def protect_secret(value):
    if not value:
        return ""
    raw = str(value).encode("utf-8")
    protected = dpapi_protect(raw)
    if protected:
        return "dpapi:" + base64.b64encode(protected).decode("ascii")
    return "b64:" + base64.b64encode(raw).decode("ascii")


def unprotect_secret(value):
    if not value:
        return ""
    text = str(value)
    try:
        if text.startswith("dpapi:"):
            raw = dpapi_unprotect(base64.b64decode(text[6:]))
            return raw.decode("utf-8") if raw else ""
        if text.startswith("b64:"):
            return base64.b64decode(text[4:]).decode("utf-8")
    except Exception:
        return ""
    return text


class DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_protect(data):
    if os.name != "nt":
        return None
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob = DataBlob(len(data), ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_char)))
    out_blob = DataBlob()
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        return None
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def dpapi_unprotect(data):
    if os.name != "nt":
        return None
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob = DataBlob(len(data), ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_char)))
    out_blob = DataBlob()
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        return None
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
