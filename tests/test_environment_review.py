import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import environment_review as review


class EnvironmentReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root/"projects/test"
        self.protocol = self.project/"contracts/protocol.json"
        self.protocol.parent.mkdir(parents=True)
        self.demo = review.ROOT/"projects/demo"
        self.protocol.write_bytes((self.demo/"contracts/protocol.json").read_bytes())
        self.raw = b"synthetic fixture"
        mock = patch.object(review, "PDF_SHA", hashlib.sha256(self.raw).hexdigest())
        mock.start()
        self.addCleanup(mock.stop)

    def test_preserve_gate_and_recheck_saved_file(self):
        result = review.prepare(self.root, "test", self.raw)
        self.assertFalse(result["validation"]["ready_for_review"])
        self.assertEqual(len(result["deliverable"]["blocking_items"]), 2)
        self.assertFalse((self.root/".forge/state.sqlite").exists())
        source = self.project/result["deliverable"]["sources"][0]["path"]
        source.write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "hash"):
            review.prepare(self.root, "test", self.raw)
        self.assertEqual(source.read_bytes(), b"modified")

    def test_wrong_manual_or_protocol(self):
        with self.assertRaisesRegex(ValueError, "版本"):
            review.prepare(self.root, "test", b"wrong version")
        self.protocol.write_text('{"version":2}')
        with self.assertRaisesRegex(ValueError, "协议"):
            review.prepare(self.root, "test", self.raw)
        self.assertFalse((self.project/"sources").exists())

    def test_example_decodes_with_host(self):
        spec = importlib.util.spec_from_file_location("host_codec", self.demo/"host/protocol.py")
        codec = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(codec)
        line = review.REPORT.read_text(encoding="utf-8").split("```json\n")[1].splitlines()[0]
        frame = codec.decode(line, json.loads(self.protocol.read_text()))
        self.assertTrue(frame["payload"]["simulated"])
        self.assertEqual(frame["payload"]["humidity_rh"],54.2)
        self.assertEqual(frame["payload"]["temperature_c"],23.4)
