import json
from pathlib import Path
from protocol import decode, encode, ProtocolError


def check():
    root = Path(__file__).resolve().parent.parent
    contract = json.loads((root / "contracts/protocol.json").read_text())
    frames = [decode(line, contract) for line in (root / "fixtures/serial.jsonl").read_text().splitlines() if line.strip()]
    if not frames or frames[0]["type"] != "hello":
        raise ValueError("fixture must begin with hello")
    if any(b["seq"] <= a["seq"] or b["timestamp_ms"] < a["timestamp_ms"] for a, b in zip(frames, frames[1:])):
        raise ValueError("fixture sequence or time regressed")
    for frame in frames:
        if decode(encode(frame, contract).decode(), contract) != frame:
            raise ValueError("roundtrip mismatch")
    for broken in ('{}', '{', json.dumps(dict(frames[-1], version=999)), json.dumps(dict(frames[-1], seq=-1)), json.dumps(dict(frames[-1], payload={}))):
        try:
            decode(broken, contract)
        except ProtocolError:
            continue
        raise ValueError("invalid frame was accepted")
    print(json.dumps({"passed": True, "frames": len(frames), "negative_cases": 5, "scope": "offline fixture only", "hardware_verified": False}))


if __name__ == "__main__":
    check()
