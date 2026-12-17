"""Host transport CLI: offline replay by default; optional real serial read."""
import argparse
import json
from pathlib import Path
from protocol import decode, ProtocolError


def display(line, contract):
    try:
        print(json.dumps(decode(line, contract), ensure_ascii=False))
    except ProtocolError as exc:
        print("Rejected frame: " + str(exc))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", help="真实串口；打开设备可能触发复位")
    p.add_argument("--seconds", type=float, default=5)
    a = p.parse_args()
    root = Path(__file__).resolve().parent.parent
    contract = json.loads((root / "contracts/protocol.json").read_text())
    if not a.port:
        for line in (root / "fixtures/serial.jsonl").read_text().splitlines():
            display(line, contract)
        return
    import serial
    import time
    with serial.Serial(a.port, contract["transport"]["baud"], timeout=.2) as dev:
        end = time.monotonic() + min(max(a.seconds, 1), 60)
        buffer = bytearray()
        limit = contract["transport"]["max_frame_bytes"]
        dropping = False
        while time.monotonic() < end:
            for byte in dev.read(min(dev.in_waiting or 1, 1024)):
                if byte == 10:
                    if buffer and not dropping:
                        try:
                            display(buffer.decode("utf-8"), contract)
                        except UnicodeDecodeError:
                            print("Rejected frame: invalid UTF-8")
                    buffer.clear()
                    dropping = False
                elif not dropping:
                    buffer.append(byte)
                    if len(buffer) > limit:
                        buffer.clear()
                        dropping = True
                        print("Rejected frame: oversized frame")


if __name__ == "__main__":
    main()
