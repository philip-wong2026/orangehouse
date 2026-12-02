"""Unit tests for the one-sentence conclusion validator and formatter."""

from __future__ import annotations

import unittest

from tools.assistant_isolation.conclusion import (
    ConclusionViolationError,
    count_sentences,
    enforce_conclusion,
    format_verdict,
    validate_conclusion,
)
from tools.assistant_isolation.config import ConclusionPolicy


class TestConclusion(unittest.TestCase):
    def test_valid_english_and_chinese_single_sentences(self) -> None:
        en = validate_conclusion("Yes: Thursday evening is free after 19:00.")
        self.assertTrue(en.ok)

        zh = validate_conclusion("可以，周四晚上七点后没有私人安排。")
        self.assertTrue(zh.ok)

    def test_decimals_and_abbreviations_do_not_split_sentences(self) -> None:
        self.assertEqual(count_sentences("Yes: Dr. Lee confirmed the 3.5 hour slot at 7 p.m."), 1)
        res = validate_conclusion("Yes: the 2.5 hour window on Thursday evening is free.")
        self.assertTrue(res.ok)

    def test_rejects_multiple_sentences(self) -> None:
        res_en = validate_conclusion("Thursday is free. Friday is also free.")
        self.assertFalse(res_en.ok)
        self.assertTrue(any("2 sentences" in r for r in res_en.reasons))

        res_zh = validate_conclusion("周四晚上有空。周五已经约了看牙。")
        self.assertFalse(res_zh.ok)

    def test_rejects_newlines_and_excess_length(self) -> None:
        nl = validate_conclusion("Line one\nLine two")
        self.assertFalse(nl.ok)

        long_text = "Yes: " + ("a" * 160) + "."
        too_long = validate_conclusion(long_text)
        self.assertFalse(too_long.ok)

    def test_rejects_sensitive_data_leaks(self) -> None:
        samples = [
            "Budget has $2,400 left this month.",
            "账上还剩 3500 元，可以买。",
            "See ~/your-space/private/ledger.md for details.",
            "Contact alex.personal" + "@" + "example.com for confirmation.",
            "Call 555-123-4567 to reschedule.",
            "Account number 1234567890 is active.",
            "Token sk-1234567890abcdef is valid.",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                res = validate_conclusion(sample)
                self.assertFalse(res.ok, f"Expected rejection for: {sample}")

    def test_enforce_conclusion_fails_closed(self) -> None:
        policy = ConclusionPolicy(fallback_message="Cannot confirm safely.")
        safe = enforce_conclusion("Balance is $500. Do not spend.", policy=policy)
        self.assertEqual(safe, "Cannot confirm safely.")

        ok = enforce_conclusion("No: Thursday evening has a conflict.", policy=policy)
        self.assertEqual(ok, "No: Thursday evening has a conflict.")

    def test_format_verdict_builds_and_validates(self) -> None:
        verdict = format_verdict("conflict", "Thursday evening already has a personal appointment")
        self.assertEqual(verdict, "Conflict: Thursday evening already has a personal appointment.")

        with self.assertRaises(ConclusionViolationError):
            format_verdict("yes", "Balance is $900 so go ahead")


if __name__ == "__main__":
    unittest.main()
