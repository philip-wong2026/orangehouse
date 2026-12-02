"""Integration tests for PhoneController, CommandScreenReader, and CLI."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools.esp32_phone import cli
from tools.esp32_phone.calibration import CalibrationProfile
from tools.esp32_phone.controller import PhoneController, SafetyStopError
from tools.esp32_phone.safety import SafetyGuard, SafetyPolicy, StopLevel
from tools.esp32_phone.screen_reader import (
    CommandScreenReader,
    ScreenSnapshot,
    StaticScreenReader,
)
from tools.esp32_phone.transport import MockTransport, TransportError


def _snap(text: str, app: str = "Notes") -> ScreenSnapshot:
    return ScreenSnapshot(
        captured_at="2026-12-01T12:00:00+00:00",
        raw_text=text,
        app_name=app,
    )


class TestPhoneController(unittest.TestCase):
    def test_tap_executes_home_move_click_and_writes_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = Path(tmp) / "audit.jsonl"
            transport = MockTransport(ble_connected=True)
            cal = CalibrationProfile(screen_width=375, screen_height=812, hid_units_per_pt_x=1.0, hid_units_per_pt_y=1.0)
            reader = StaticScreenReader([_snap("Daily Reading List\nChapter 1")])
            ctrl = PhoneController(transport, cal, reader, SafetyGuard(), audit_log_path=audit_path)

            res = ctrl.tap(200, 300)
            self.assertTrue(res.executed)
            self.assertEqual(
                transport.sent_commands,
                ["HOME", "MOVE 127 127", "MOVE 73 127", "MOVE 0 46", "CLICK L"],
            )

            records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(records), 1)
            self.assertTrue(records[0]["executed"])
            self.assertEqual(records[0]["decision"]["level"], "ALLOW")

    def test_safety_stop_sends_emergency_stop_and_blocks_click(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = Path(tmp) / "audit.jsonl"
            transport = MockTransport(ble_connected=True)
            cal = CalibrationProfile()
            reader = StaticScreenReader([_snap("输入验证码完成登录")])
            ctrl = PhoneController(transport, cal, reader, SafetyGuard(), audit_log_path=audit_path)

            with self.assertRaises(SafetyStopError) as ctx:
                ctrl.tap(180, 400)

            self.assertEqual(ctx.exception.decision.level, StopLevel.HARD_STOP)
            self.assertEqual(transport.sent_commands, ["STOP"])

            records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(records), 1)
            self.assertFalse(records[0]["executed"])
            self.assertEqual(records[0]["decision"]["rule_id"], "hard_stop:authentication")

    def test_blind_action_without_screen_reader_is_refused(self):
        transport = MockTransport(ble_connected=True)
        ctrl = PhoneController(transport, CalibrationProfile(), screen_reader=None)
        res = ctrl.tap(100, 100, raise_on_stop=False)
        self.assertFalse(res.executed)
        self.assertEqual(res.decision.rule_id, "missing_screen_reader")
        self.assertEqual(transport.sent_commands, ["STOP"])

    def test_swipe_and_scroll_work_when_safe(self):
        transport = MockTransport(ble_connected=True)
        cal = CalibrationProfile(hid_units_per_pt_x=1.0, hid_units_per_pt_y=1.0)
        reader = StaticScreenReader([_snap("Article Page 1"), _snap("Article Page 2")])
        ctrl = PhoneController(transport, cal, reader)

        r1 = ctrl.swipe(190, 600, 190, 200, steps=20, delay_ms=10)
        self.assertTrue(r1.executed)
        self.assertEqual(transport.sent_commands[-1], "SWIPE 0 -400 20 10")

        r2 = ctrl.scroll(-8)
        self.assertTrue(r2.executed)
        self.assertEqual(transport.sent_commands[-1], "SCROLL -8")

    def test_ble_disconnected_raises_transport_error(self):
        transport = MockTransport(ble_connected=False)
        reader = StaticScreenReader([_snap("Weather Today")])
        ctrl = PhoneController(transport, CalibrationProfile(), reader)
        self.assertEqual(ctrl.ping(), "PONG BLE=DISCONNECTED")
        with self.assertRaises(TransportError):
            ctrl.tap(50, 50)

    def test_command_screen_reader_substitutes_image_path(self):
        calls = []

        def fake_runner(cmd):
            calls.append(list(cmd))
            if cmd[0] == "ocr":
                return "Line One\n\nLine Two\n"
            return ""

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "frame.png"
            reader = CommandScreenReader(
                output_image=img,
                capture_cmd=["cap", "{image}"],
                ocr_cmd=["ocr", "{image}"],
                app_name="Reader",
                runner=fake_runner,
            )
            snap = reader.capture()
            self.assertEqual(calls, [["cap", str(img)], ["ocr", str(img)]])
            self.assertEqual(snap.raw_text, "Line One\nLine Two")
            self.assertEqual(len(snap.blocks), 2)


class TestCLI(unittest.TestCase):
    def _run_cli(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(argv)
        return code, json.loads(buf.getvalue())

    def test_cli_ping_and_calibrate(self):
        code, data = self._run_cli(["--dry-run", "ping"])
        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertIn("PONG", data["detail"])

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "cal.json"
            code, data = self._run_cli(["calibrate", "--output", str(out), "--width", "390", "--height", "844"])
            self.assertEqual(code, 0)
            self.assertTrue(out.exists())

    def test_cli_check_screen_and_tap_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            safe_txt = Path(tmp) / "safe.txt"
            safe_txt.write_text("天气预报 晴 24度\n", encoding="utf-8")

            pay_txt = Path(tmp) / "pay.txt"
            pay_txt.write_text("商品结算\n确认支付 88元\n", encoding="utf-8")

            code, data = self._run_cli(["check-screen", "--text-file", str(safe_txt)])
            self.assertEqual(code, 0)
            self.assertEqual(data["level"], "ALLOW")

            code, data = self._run_cli(["check-screen", "--text-file", str(pay_txt)])
            self.assertEqual(code, 2)
            self.assertEqual(data["level"], "HARD_STOP")

            code, data = self._run_cli(
                ["--dry-run", "tap", "--x", "180", "--y", "320", "--text-file", str(safe_txt)]
            )
            self.assertEqual(code, 0)
            self.assertTrue(data["ok"])

            code, data = self._run_cli(
                ["--dry-run", "tap", "--x", "180", "--y", "320", "--text-file", str(pay_txt)]
            )
            self.assertEqual(code, 2)
            self.assertFalse(data["ok"])
            self.assertEqual(data["level"], "HARD_STOP")


if __name__ == "__main__":
    unittest.main()
