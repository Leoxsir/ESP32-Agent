"""Small protocol adapters; no provider SDK or vendor-specific orchestration."""
import json
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse


class ProviderError(RuntimeError):
    pass


def request_json(url, payload, key, headers=None, timeout=90):
    parsed = urlparse(url)
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")):
        raise ProviderError("API 地址必须为 HTTPS；仅本地模型允许 HTTP")
    request_headers = {"Content-Type": "application/json"}
    if key:
        request_headers["Authorization"] = "Bearer " + key
    request_headers.update(headers or {})
    for attempt in range(3):
        req = urllib.request.Request(url, json.dumps(payload).encode(), request_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            # Never put provider error bodies, which may contain credentials, in logs.
            raise ProviderError("模型 API HTTP %s，请检查额度、模型名及协议配置" % exc.code) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise ProviderError("模型网络请求失败或响应不是有效 JSON") from None


class RemoteProvider:
    def __init__(self, config):
        self.config = config

    def complete(self, messages):
        c = self.config
        key = os.environ.get(c.get("api_key_env", ""), "")
        if c.get("api_key_env") and not key:
            raise ProviderError("请设置环境变量 " + c["api_key_env"])
        if not c.get("model"):
            raise ProviderError("请先在 config/providers.json 中填写账户可用的 model")
        protocol = c["protocol"]
        base = c["base_url"].rstrip("/")
        payload = {"model": c["model"]}
        headers = {}
        if protocol == "responses":
            endpoint = "/responses"
            payload.update(input=messages, max_output_tokens=c.get("max_tokens", 3000), store=False)
        elif protocol == "anthropic":
            endpoint = "/messages"
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
            payload.update(system="\n".join(m["content"] for m in messages if m["role"] == "system"),
                           messages=[m for m in messages if m["role"] != "system"],
                           max_tokens=c.get("max_tokens", 3000))
            key = ""
        elif protocol == "openai-compatible":
            endpoint = "/chat/completions"
            payload["messages"] = messages
            payload[c.get("token_parameter", "max_tokens")] = c.get("max_tokens", 3000)
        else:
            raise ProviderError("未知 API 协议: " + protocol)
        payload.update(c.get("parameters", {}))
        data = request_json(base + endpoint, payload, key, headers, c.get("timeout", 90))
        try:
            if protocol == "responses":
                if data.get("status") not in (None, "completed"):
                    raise ProviderError("模型响应未完成（可能达到 token 上限）")
                content = "".join(p["text"] for item in data["output"] for p in item.get("content", []) if p.get("type") == "output_text")
            elif protocol == "anthropic":
                if data.get("stop_reason") == "max_tokens":
                    raise ProviderError("模型输出达到 token 上限")
                content = "".join(p["text"] for p in data["content"] if p.get("type") == "text")
            else:
                choice = data["choices"][0]
                if choice.get("finish_reason") == "length":
                    raise ProviderError("模型输出达到 token 上限")
                content = choice["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ProviderError("模型没有返回文本")
            return content, data.get("usage", {})
        except (KeyError, IndexError, TypeError):
            raise ProviderError("模型响应与所选协议不匹配") from None


class MockProvider:
    """Deterministic offline demo. Every response is explicitly marked simulated."""
    def complete(self, messages):
        context = json.loads(messages[1]["content"])
        step = context["step"]
        if not any(m["role"] == "assistant" for m in messages):
            return json.dumps({"summary": "读取协议基线", "calls": [
                {"name": "files.read", "args": {"path": "contracts/protocol.json"}}
            ]}, ensure_ascii=False), {}
        if step.get("design_phase"):
            return json.dumps({"summary": "模拟设计草稿（不可批准）", "calls": [], "deliverable": {
                "phase": step["design_phase"], "simulated": True, "sources": [],
                "report_markdown": "这是离线 Mock 示例，不包含真实选型、引脚或嘉立创料号。请切换真实模型并导入官方数据手册/目录证据后，使用 /revise 重新生成当前方案。",
                "blocking_items": ["需要实际需求、器件官方资料和嘉立创目录核验"]}}, ensure_ascii=False), {}
        report = {"mode": "mock", "role": step["role"], "step": step["id"],
                  "summary": "模拟阶段产物：" + step["title"],
                  "verified": False,
                  "pending": ["确认器件和官方数据手册", "执行真实构建", "连接实物并运行测试"],
                  "contract": "contracts/protocol.json"}
        return json.dumps({"summary": report["summary"], "calls": [], "deliverable": report}, ensure_ascii=False), {}


def make_provider(config):
    return MockProvider() if config["protocol"] == "mock" else RemoteProvider(config)
