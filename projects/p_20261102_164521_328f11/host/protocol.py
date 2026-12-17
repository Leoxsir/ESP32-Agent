"""Transport-independent codec shared by host CLI and future UI/device model."""
import json


class ProtocolError(ValueError):
    pass


def decode(line, contract):
    if len(line.encode("utf-8")) > contract["transport"]["max_frame_bytes"]:
        raise ProtocolError("frame too large")
    try:
        obj = json.loads(line)
    except ValueError:
        raise ProtocolError("invalid JSON") from None
    if not isinstance(obj, dict) or any(k not in obj for k in contract["required"]):
        raise ProtocolError("missing envelope fields")
    if type(obj["version"]) is not int or obj["version"] != contract["version"] or obj["type"] not in contract["types"]:
        raise ProtocolError("unsupported version or type")
    if any(type(obj[k]) is not int or obj[k] < 0 for k in ("seq", "timestamp_ms")):
        raise ProtocolError("invalid sequence or timestamp")
    if not isinstance(obj["payload"], dict):
        raise ProtocolError("payload must be an object")
    payload = obj["payload"]
    if obj["type"] == "telemetry" and (type(payload.get("uptime_ms")) is not int or payload["uptime_ms"] < 0):
        raise ProtocolError("invalid uptime_ms")
    if obj["type"] == "command" and not isinstance(payload.get("op"), str):
        raise ProtocolError("command requires op")
    return obj


def encode(obj, contract):
    line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    decode(line, contract)
    return (line + "\n").encode("utf-8")
