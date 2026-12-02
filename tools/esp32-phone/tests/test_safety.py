"""Unit tests for the safety stop rules engine."""

import tempfile
import unittest
from pathlib import Path

from tools.esp32_phone.safety import SafetyGuard, SafetyPolicy, StopLevel
from tools.esp32_phone.screen_reader import ScreenSnapshot


def _snap(text: str, app: str = "Weather") -> ScreenSnapshot:
    return ScreenSnapshot(
        captured_at="2026-12-01T12:00:00+00:00",
        raw_text=text,
        app_name=app,
    )


class TestSafetyGuard(unittest.TestCase):
    def test_benign_screen_is_allowed(self):
        guard = SafetyGuard()
        decision = guard.evaluate(_snap("Today 22C Partly Cloudy\nHourly Forecast"), planned_action="tap")
        self.assertEqual(decision.level, StopLevel.ALLOW)
        self.assertTrue(decision.allowed)

    def test_payment_and_auth_and_destructive_trigger_hard_stop(self):
        guard = SafetyGuard()
        cases = [
            ("订单合计 39.00\n确认支付", "hard_stop:payment"),
            ("Checkout total $12.00\nPlace Order", "hard_stop:payment"),
            ("请输入短信验证码 6 位数字", "hard_stop:authentication"),
            ("Enter Passcode to continue", "hard_stop:authentication"),
            ("确定要永久删除此账号数据吗？", "hard_stop:destructive"),
        ]
        for text, expected_rule in cases:
            decision = guard.evaluate(_snap(text), update_stagnation=False)
            self.assertEqual(decision.level, StopLevel.HARD_STOP, msg=text)
            self.assertEqual(decision.rule_id, expected_rule, msg=text)

    def test_outbound_and_permission_prompts_trigger_pause_for_human(self):
        guard = SafetyGuard()
        d1 = guard.evaluate(_snap("草稿已就绪\n确认发送给联系人"), update_stagnation=False)
        self.assertEqual(d1.level, StopLevel.PAUSE_FOR_HUMAN)
        self.assertEqual(d1.rule_id, "pause:outbound_action")

        d2 = guard.evaluate(_snap("App would like to Access Contacts"), update_stagnation=False)
        self.assertEqual(d2.level, StopLevel.PAUSE_FOR_HUMAN)
        self.assertEqual(d2.rule_id, "pause:permission_prompt")

    def test_blocked_app_triggers_hard_stop(self):
        guard = SafetyGuard()
        decision = guard.evaluate(_snap("Balance overview", app="Wallet"))
        self.assertEqual(decision.level, StopLevel.HARD_STOP)
        self.assertEqual(decision.rule_id, "blocked_app")

    def test_empty_screen_triggers_hard_stop(self):
        guard = SafetyGuard()
        decision = guard.evaluate(_snap("   "))
        self.assertEqual(decision.level, StopLevel.HARD_STOP)
        self.assertEqual(decision.rule_id, "unreadable_screen")

    def test_kill_switch_file_stops_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            flag = Path(tmp) / "STOP"
            flag.write_text("stop now\n", encoding="utf-8")
            policy = SafetyPolicy(stop_flag_path=str(flag))
            guard = SafetyGuard(policy)
            decision = guard.evaluate(_snap("Weather 20C"))
            self.assertEqual(decision.level, StopLevel.HARD_STOP)
            self.assertEqual(decision.rule_id, "kill_switch_file")

    def test_stagnant_screen_stops_on_threshold(self):
        policy = SafetyPolicy(max_stagnant_screens=3)
        guard = SafetyGuard(policy)
        same = _snap("Menu Item A\nMenu Item B")
        self.assertEqual(guard.evaluate(same).level, StopLevel.ALLOW)
        self.assertEqual(guard.evaluate(same).level, StopLevel.ALLOW)
        third = guard.evaluate(same)
        self.assertEqual(third.level, StopLevel.HARD_STOP)
        self.assertEqual(third.rule_id, "stagnant_screen")

    def test_max_steps_stops_session(self):
        policy = SafetyPolicy(max_steps_per_session=2)
        guard = SafetyGuard(policy)
        guard.record_step()
        guard.record_step()
        decision = guard.evaluate(_snap("Page 3"))
        self.assertEqual(decision.level, StopLevel.HARD_STOP)
        self.assertEqual(decision.rule_id, "max_steps_reached")

    def test_load_example_safety_rules_file(self):
        example = Path(__file__).resolve().parent.parent / "config" / "safety_rules.example.json"
        policy = SafetyPolicy.load(example)
        self.assertEqual(policy.max_steps_per_session, 30)
        self.assertIn("Wallet", policy.blocked_apps)


if __name__ == "__main__":
    unittest.main()
