import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install  # noqa: E402


def fake_repo(root: Path, parts=("kickoff", "writing-check", "dispatch-lite", "esp32-phone"), failing=()):
    for name in parts:
        tests = root / "tools" / name / "tests"
        tests.mkdir(parents=True)
        (tests / "__init__.py").write_text("")
        result = "False" if name in failing else "True"
        (tests / "test_ok.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(%s)\n" % result
        )
    return root


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.repo = fake_repo(self.root / "repo")
        self.target = self.root / "space"
        self.said = []

    def answers_file(self, **extra):
        data = {"target": str(self.target), "ai": ["A"]}
        data.update(extra)
        path = self.root / ("answers-%d.json" % len(list(self.root.glob("answers-*"))))
        path.write_text(json.dumps(data))
        return str(path)

    def run_main(self, *argv, replies=()):
        queue = list(replies)
        return install.main(list(argv), read=lambda prompt: queue.pop(0), say=self.said.append, repo=self.repo)

    def test_recommendation_follows_answers(self):
        parts = install.available(self.repo)
        self.assertEqual(install.recommend({"ai": ["A"]}, parts), ["kickoff", "writing-check"])
        both = install.recommend({"ai": ["A", "B"], "phone": True}, parts)
        self.assertEqual(both, ["kickoff", "writing-check", "dispatch-lite", "esp32-phone"])

    def test_only_parts_present_are_offered(self):
        self.assertNotIn("status-board", install.available(self.repo))

    def test_install_copies_tests_and_reports(self):
        self.assertEqual(self.run_main("--answers", self.answers_file(), "--yes"), 0)
        base = self.target / "orangehouse"
        self.assertTrue((base / "kickoff" / "tests" / "test_ok.py").exists())
        self.assertIn("| kickoff | installed | ok |", (base / "INSTALL-REPORT.md").read_text())

    def test_second_run_never_overwrites(self):
        answers = self.answers_file()
        self.run_main("--answers", answers, "--yes")
        mine = self.target / "orangehouse" / "kickoff" / "mine.txt"
        mine.write_text("keep")
        self.assertEqual(self.run_main("--answers", answers, "--yes"), 0)
        self.assertEqual(mine.read_text(), "keep")
        second = self.target / "orangehouse" / "INSTALL-REPORT-2.md"
        self.assertIn("| kickoff | skipped |", second.read_text())

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.run_main("--answers", self.answers_file(), "--dry-run"), 0)
        self.assertFalse(self.target.exists())

    def test_conversation_can_drop_a_part_and_decline(self):
        replies = [str(self.target), "", "", "", "", "", "", "", "1", "n"]
        self.assertEqual(self.run_main(replies=replies), 0)
        self.assertFalse(self.target.exists())

    def test_conversation_installs_after_yes(self):
        replies = [str(self.target), "", "A, B", "", "", "", "", "", "1", "y"]
        self.assertEqual(self.run_main(replies=replies), 0)
        base = self.target / "orangehouse"
        self.assertFalse((base / "kickoff").exists())
        self.assertTrue((base / "dispatch-lite").exists())

    def test_failing_part_gives_nonzero_exit(self):
        self.repo = fake_repo(self.root / "bad", failing=("kickoff",))
        self.assertEqual(self.run_main("--answers", self.answers_file(), "--yes"), 1)

    def test_unknown_part_and_target_inside_repo_are_refused(self):
        self.assertEqual(self.run_main("--answers", self.answers_file(parts=["nope"]), "--yes"), 2)
        self.target = self.repo / "inside"
        self.assertEqual(self.run_main("--answers", self.answers_file(), "--yes"), 2)
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
