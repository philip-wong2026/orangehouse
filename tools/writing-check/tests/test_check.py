"""Tests for writing-check. Run from the repository root:

    python3 -m unittest discover -s tools/writing-check/tests -v
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import check  # noqa: E402

CHECK_PY = TOOL / "check.py"


def run_cli(*args):
    return subprocess.run([sys.executable, str(CHECK_PY), *args], capture_output=True, text=True)


class PatternListTests(unittest.TestCase):
    def test_both_lists_load_and_compile(self):
        for lang in ("zh", "en"):
            rules = check.load_patterns(lang)
            self.assertGreater(len(rules), 10, lang)
            self.assertTrue({level for _, level, _ in rules} <= {"block", "warn"})

    def test_each_list_has_both_levels(self):
        for lang in ("zh", "en"):
            levels = {level for _, level, _ in check.load_patterns(lang)}
            self.assertEqual(levels, {"block", "warn"}, lang)

    def test_bad_row_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "en.tsv").write_text("only-two-columns\tblock\n", encoding="utf-8")
            with self.assertRaises(check.PatternError):
                check.load_patterns("en", tmp)

    def test_bad_regex_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "en.tsv").write_text("(unclosed\tblock\tx\n", encoding="utf-8")
            with self.assertRaises(check.PatternError):
                check.load_patterns("en", tmp)

    def test_comments_and_blank_lines_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "en.tsv").write_text("# note\n\nfoo\tblock\tadvice\n", encoding="utf-8")
            self.assertEqual(len(check.load_patterns("en", tmp)), 1)


class EnglishTests(unittest.TestCase):
    def hits(self, text, level=None):
        found = check.check_text(text)
        return [h for h in found if level is None or h["level"] == level]

    def test_stock_phrases_are_blocked(self):
        samples = [
            "Let's delve into the details.",
            "A seamless way to connect your tools.",
            "We leverage cutting-edge methods.",
            "It's worth noting that the file is small.",
            "Furthermore, the setup is short.",
            "I hope this helps.",
            "Great question, here it is.",
        ]
        for sample in samples:
            self.assertTrue(self.hits(sample, "block"), sample)

    def test_plain_sentence_passes(self):
        self.assertEqual(self.hits("The script reads one file and prints the line numbers."), [])

    def test_warn_level_only_warns(self):
        found = self.hits("A robust design.")
        self.assertTrue(found)
        self.assertEqual({h["level"] for h in found}, {"warn"})

    def test_match_is_case_insensitive(self):
        self.assertTrue(self.hits("MOREOVER the thing works.", "block"))

    def test_word_boundaries_avoid_false_hits(self):
        self.assertEqual(self.hits("The notable pause was short."), [])
        self.assertEqual(self.hits("Release notes are in the notebook."), [])


class ChineseTests(unittest.TestCase):
    def hits(self, text, level=None):
        return [h for h in check.check_text(text) if level is None or h["level"] == level]

    def test_stock_phrases_are_blocked(self):
        samples = [
            "这个工具赋能每一个团队。",
            "总而言之，它很好用。",
            "本文将介绍三个步骤。",
            "这不仅是一次更新，更是一次飞跃。",
            "希望这对你有帮助。",
            "随着技术不断发展，写作变了。",
        ]
        for sample in samples:
            self.assertTrue(self.hits(sample, "block"), sample)

    def test_plain_sentence_passes(self):
        self.assertEqual(self.hits("脚本读一个文件，打印出每处问题的行号。"), [])

    def test_warn_level_only_warns(self):
        found = self.hits("这套做法形成了闭环。")
        self.assertTrue(found)
        self.assertEqual({h["level"] for h in found}, {"warn"})


class SkippingTests(unittest.TestCase):
    def test_fenced_code_is_skipped_and_line_numbers_hold(self):
        text = "Intro line.\n\n```\nwe delve into things\n```\n\nWe delve here.\n"
        found = check.check_text(text)
        self.assertEqual([h["line"] for h in found], [7])

    def test_tilde_fence_is_skipped(self):
        self.assertEqual(check.check_text("~~~\nseamless\n~~~\n"), [])

    def test_inline_code_link_target_url_and_tag_are_skipped(self):
        text = "Use `seamless` here, see [docs](https://example.com/seamless), <span class=\"seamless\">ok</span>."
        self.assertEqual(check.check_text(text), [])

    def test_html_comment_is_skipped(self):
        self.assertEqual(check.check_text("<!-- we delve here -->\nFine line.\n"), [])

    def test_allow_mark_skips_only_its_line(self):
        text = "A seamless join. <!-- writing-check: allow -->\nA seamless join again.\n"
        self.assertEqual([h["line"] for h in check.check_text(text)], [2])


class StyleCounterTests(unittest.TestCase):
    def test_dense_dashes_warn(self):
        text = "One—two—three—four—five. Short text."
        found = check.check_text(text)
        self.assertTrue(any("dashes" in h["match"] for h in found))

    def test_many_exclamation_marks_warn(self):
        found = check.check_text("Yes! No! Yes! No! Yes!")
        self.assertTrue(any("exclamation" in h["match"] for h in found))

    def test_many_emoji_warn(self):
        found = check.check_text("Done " + "\U0001F680" * 8)
        self.assertTrue(any("emoji" in h["match"] for h in found))


class MixedLanguageTests(unittest.TestCase):
    def test_each_line_uses_its_own_list(self):
        text = "We delve into it.\n这个工具赋能团队。\n"
        found = check.check_text(text)
        self.assertEqual(sorted(h["line"] for h in found), [1, 2])

    def test_forced_language_applies_to_every_line(self):
        found = check.check_text("We delve into it.\n", lang="zh")
        self.assertEqual(found, [])


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        path = Path(self.tmp.name, name)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_clean_file_exits_zero(self):
        result = run_cli(self.write("ok.md", "The script prints a list.\n"))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("pass", result.stdout)

    def test_block_hit_exits_two(self):
        result = run_cli(self.write("bad.md", "We delve into it.\n"))
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("[block] line 1", result.stdout)

    def test_warn_only_exits_zero(self):
        result = run_cli(self.write("warn.md", "A robust design.\n"))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("[warn]", result.stdout)

    def test_worst_file_decides_the_exit_code(self):
        result = run_cli(self.write("a.md", "Fine text.\n"), self.write("b.md", "Moreover, it works.\n"))
        self.assertEqual(result.returncode, 2)

    def test_missing_file_exits_one(self):
        result = run_cli(str(Path(self.tmp.name, "nope.md")))
        self.assertEqual(result.returncode, 1)

    def test_no_arguments_exits_one(self):
        self.assertEqual(run_cli().returncode, 1)

    def test_unknown_option_exits_one_not_two(self):
        self.assertEqual(run_cli("--nonsense").returncode, 1)

    def test_json_output_parses(self):
        path = self.write("bad.md", "We delve into it.\n")
        result = run_cli(path, "--json")
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertEqual(report[path][0]["level"], "block")
        self.assertEqual(report[path][0]["line"], 1)

    def test_lang_option_forces_a_list(self):
        path = self.write("x.md", "We delve into it.\n")
        self.assertEqual(run_cli(path, "--lang", "zh").returncode, 0)
        self.assertEqual(run_cli(path, "--lang", "en").returncode, 2)


class SourcesTests(unittest.TestCase):
    """The four guides keep their author and licence."""
    EXPECTED = {
        "blader_humanizer": "Siqi Chen",
        "hardikpandya_stop-slop": "Hardik Pandya",
        "Lanqingsong_humanize-chinese-writing": "LanQS",
        "op7418_Humanizer-zh": "歸藏",
    }

    def test_each_source_has_licence_and_guide(self):
        for folder, holder in self.EXPECTED.items():
            base = TOOL / "sources" / folder
            licence = (base / "LICENSE").read_text(encoding="utf-8")
            self.assertIn("MIT License", licence, folder)
            self.assertIn(holder, licence, folder)
            self.assertTrue((base / "SKILL.md").stat().st_size > 1000, folder)

    def test_notice_names_every_source(self):
        notice = (TOOL / "NOTICE.md").read_text(encoding="utf-8")
        for folder in self.EXPECTED:
            self.assertIn(folder, notice)


class OwnDocsTests(unittest.TestCase):
    def test_own_readmes_pass_the_check(self):
        for name in ("README.md", "README.zh-CN.md", "NOTICE.md"):
            result = run_cli(str(TOOL / name))
            self.assertEqual(result.returncode, 0, name + "\n" + result.stdout)


if __name__ == "__main__":
    unittest.main()
