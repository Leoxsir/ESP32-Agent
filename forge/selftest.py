"""Executed by the packaged binary: validates resources + subprocess dispatch + engine."""
import json
import tempfile
from pathlib import Path
from .runtime import prepare_workspace
from .engine import Engine


def self_test():
    with tempfile.TemporaryDirectory() as directory:
        root = prepare_workspace(Path(directory))
        engine = Engine(root)
        run = engine.create("packaged app offline workflow self-test")
        run = engine.advance(run["id"])
        approvals = 0
        while run["status"] == "waiting_approval" and approvals < 3:
            engine.approve(run["id"])
            run = engine.advance(run["id"])
            approvals += 1
        from .projects import Projects
        from .chat import ChatSession
        from .editor import Editor
        project=Projects(root).create("Packaged workspace self-test")
        session=ChatSession(root,project=project["id"])
        session.send("Offline packaged workspace check")
        code=Editor(root).read(project["id"],"firmware/main/main.c")
        saved=Editor(root).save(project["id"],session.id,code["path"],code["code"]+"\n// packaged check\n",code["sha256"])
        workspace_ok = saved["sha256"] != code["sha256"] and (root/"web/simulation.js").is_file()
        # Some manufacturer PDFs use AES even when they open without a password.
        from io import BytesIO
        from pypdf import PdfReader, PdfWriter
        buffer = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("", algorithm="AES-256")
        writer.write(buffer)
        buffer.seek(0)
        pdf_ok = len(PdfReader(buffer).pages) == 1
        from . import chips
        selector_ok = ("ESP32-C6FH4" in session.command("/chips ESP32-C6")
                       and chips.document_key("ESP32-C2") == "ESP8684"
                       and chips.document_key("ESP32-S31NRV16") == "ESP32-S31")
        passed = selector_ok and pdf_ok and workspace_ok and run["status"] == "completed" and run["results"].get("protocol", {}).get("passed") is True
        result = {"passed": passed, "status": run["status"], "steps": run["index"], "approvals": approvals, "error": run.get("error"), "workspace_and_editor": workspace_ok, "pdf_aes": pdf_ok, "chip_selector": selector_ok}
        if getattr(__import__("sys"), "stdout", None):
            print(json.dumps(result), flush=True)
        import os
        if os.environ.get("FORGE_SELF_TEST_OUTPUT"):
            Path(os.environ["FORGE_SELF_TEST_OUTPUT"]).write_text(json.dumps(result), encoding="utf-8")
        if not passed:
            raise SystemExit(1)
