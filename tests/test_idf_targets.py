import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import check_idf_targets as matrix


class TargetChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name)/"src"
        self.source.mkdir()
        (self.source/"main.c").write_text("fixture")
        self.report = Path(temp.name)/"matrix.json"
        sdk = patch.object(matrix.idf, "activate", return_value=(
            dict(version="fixture", targets=["esp32c3","esp32s3"]), ["idf.py"], {}))
        sdk.start()
        self.addCleanup(sdk.stop)

    @patch.object(matrix.subprocess, "run")
    def test_reject_unknown_target(self, run):
        with self.assertRaises(ValueError):
            matrix.verify(self.source, ["unknown"], self.report)
        run.assert_not_called()
        self.assertFalse(self.report.exists())

    @patch.object(matrix.idf, "images", return_value={"0x00":{"sha256":"a"*64}})
    @patch.object(matrix.subprocess, "run")
    def test_collect_failure_continue_and_no_flash(self, run, images):
        run.side_effect = [subprocess.CalledProcessError(1,"fixture"), None]
        self.assertFalse(matrix.verify(self.source, [], self.report))
        rows = json.loads(self.report.read_text())["targets"]
        self.assertFalse(rows["esp32c3"]["built"])
        self.assertTrue(rows["esp32s3"]["built"])
        self.assertEqual([c.args[0] for c in run.call_args_list],
                         [["idf.py","-DIDF_TARGET="+t,"build"] for t in rows])
        for call in run.call_args_list:
            self.assertFalse(call.kwargs["cwd"].exists())
