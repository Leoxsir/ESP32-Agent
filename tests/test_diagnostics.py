import json
import unittest
from forge.bench import Bench
from forge.diagnostics import diagnose, pin_checks


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(lambda _: None)
        self.design = dict(approved=True, chip="ESP32-S3R8", run_id="test",
                           pins=[dict(package_pin="12", pin_name="GPIO0", gpio=0, net="BUS_SDA")],
                           components=[dict(ref="U2", pins=[dict(net="BUS_SDA")])])

    def report(self):
        return diagnose(dict(bench=self.bench.snapshot(), connected=True, connection="log",
                             port="PTY", baud=115200), self.design,
                        dict(code="", path="main.c", sha256="test"))

    def test_fragmented_and_bounded_events(self):
        self.bench.feed("Guru Medit")
        self.bench.feed("ation Error: private text\nI2C transaction failed\n")
        self.bench.feed('{"log":"invalid gpio"}\n'+"x"*4097+"invalid header: bad\n")
        self.bench.feed("Task watchdog got triggered\nBrownout detector was triggered\n")
        self.bench.feed("invalid header: bad\ninvalid GPIO\n")
        report = self.report()
        self.assertEqual(report["events"], dict(panic=1, i2c=1, watchdog=1, power=1, boot=1, gpio=1))
        self.assertNotIn("private text", json.dumps(report))

    def test_gpio_zero_and_commented_code(self):
        rows, _ = pin_checks(self.design, "/*\n#define SDA_PIN 1\n*/\n#define I2C_SDA_GPIO (GPIO_NUM_4) // board")
        self.assertEqual(rows, [dict(line=4, macro="I2C_SDA_GPIO", actual=4, expected=0,
                                     net="BUS_SDA", refs=["U2"], mismatch=True)])

    def test_unapproved_ambiguous_and_unknown(self):
        code = "#define SDA_PIN 12"
        self.assertFalse(pin_checks({}, code)[0])
        self.design["pins"][0].update(pin_name="MTDI", gpio=None)
        self.assertFalse(pin_checks(self.design, code)[0])
        self.design["pins"].append(dict(net="ALT_SDA", gpio=12, pin_name="GPIO12"))
        self.assertFalse(pin_checks(self.design, code)[0])

    def test_family_and_failed_probe(self):
        self.bench.sample = dict(target="esp32s3")
        self.assertFalse(self.report()["findings"])
        self.bench.sample = dict(target="esp32s31")
        self.bench.begin("match", command="PRIVATE", expected="OK")
        self.bench.finish(False,"等待有效回包超时")
        report = self.report()
        self.assertEqual(len(report["findings"]), 2)
        self.assertNotIn("PRIVATE", json.dumps(report))

    def test_model_receives_only_selected_context(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from forge.diagnostics import review
        with TemporaryDirectory() as temp, patch("forge.providers.make_provider") as factory:
            root = Path(temp)
            (root/"config").mkdir()
            (root/"config/providers.json").write_text('{"test":{}, "mock":{}}')
            self.bench.sample = dict(target="untrusted_device_text", heap_bytes=1024)
            self.bench.feed("I2C timeout secret_log\n")
            report = self.report()
            source = dict(code="void app_main(void) {}")
            with self.assertRaises(ValueError):
                review(root, "mock", report, source, self.design)
            factory.assert_not_called()
            factory.return_value.complete.return_value = ("建议复测", {})
            self.assertEqual(review(root,"test",report,source,self.design), "建议复测")
            payload = factory.return_value.complete.call_args.args[0][1]["content"]
            for token in ("secret_log", "untrusted_device_text", "PTY"):
                self.assertNotIn(token, payload)
            for token in ("BUS_SDA", "app_main", "i2c", "1024"):
                self.assertIn(token, payload)
