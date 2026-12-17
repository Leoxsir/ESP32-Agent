"""Model settings: config on disk, secrets in process or OS keychain only."""
import json
import os
import threading
from urllib.parse import urlparse

_guard = threading.RLock()
SERVICE = "HardwareAgentForge"


def hydrate_credentials(root):
    config = json.loads((root / "config/providers.json").read_text(encoding="utf-8"))
    try:
        import keyring
        for provider in config.values():
            name = provider.get("api_key_env")
            if name and not os.environ.get(name):
                value = keyring.get_password(SERVICE, name)
                if value:
                    os.environ[name] = value
    except Exception:
        # OS keychain may be absent/locked (e.g. Linux/Docker). Env/session still work.
        pass


def public_settings(root):
    data = json.loads((root / "config/providers.json").read_text(encoding="utf-8"))
    return [{"id": k, "model": v.get("model", ""), "base_url": v.get("base_url", ""),
             "protocol": v["protocol"], "key_ready": bool(os.environ.get(v.get("api_key_env", ""))),
             "needs_key": bool(v.get("api_key_env"))} for k, v in data.items()]


def update_provider(root, provider, model, base_url=None, api_key=None, remember=False):
    with _guard:
        path = root / "config/providers.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if provider not in data or provider == "mock":
            raise ValueError("请选择真实模型供应商")
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ValueError("请填写账户可用的模型 ID")
        conf = data[provider]
        if base_url is not None:
            parsed = urlparse(base_url)
            local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
            if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
                raise ValueError("远程 API 地址必须使用 HTTPS")
            if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("API 地址不能包含凭据、查询参数或片段")
            conf["base_url"] = base_url.rstrip("/")
        if api_key:
            name = conf.get("api_key_env")
            if not name or not isinstance(api_key, str) or len(api_key) > 4096 or "\n" in api_key or "\r" in api_key:
                raise ValueError("API Key 格式或供应商不合法")
            if remember:
                try:
                    import keyring
                    keyring.set_password(SERVICE, name, api_key)
                except Exception:
                    raise ValueError("系统凭据库不可用；取消保存到系统凭据库后可仅用于本次会话") from None
            os.environ[name] = api_key
        conf["model"] = model.strip()
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
        return {"ok": True, "provider": provider, "secret_storage": "system_keychain" if api_key and remember else "session_or_unchanged"}
