import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

from helpers import SpaceCase, run


class TaskBase(SpaceCase):
    def t(self, *args):
        r = run(self.space, "tasks.py", *args)
        try:
            return r.returncode, json.loads(r.stdout)
        except ValueError:
            self.fail(r.stdout + r.stderr)

    def new(self, title="write the weekly note", *extra):
        code, out = self.t("new", "--title", title, *extra)
        self.assertEqual(code, 0, out)
        return out["id"]


class TicketFlow(TaskBase):
    def test_short_id_uses_project_code_and_date(self):
        tid = self.new("a", "--project", "work")
        self.assertRegex(tid, r"^W\d{4}-1$")
        self.assertRegex(self.new("b", "--project", "work"), r"^W\d{4}-2$")
        self.assertRegex(self.new("c"), r"^T\d{4}-1$")

    def test_full_flow_with_history_and_tasks_md(self):
        tid = self.new("tidy the work README")
        for args in (["claim", tid, "--who", "codex"], ["start", tid, "--who", "codex"],
                     ["submit", tid, "--who", "codex", "--evidence", "README updated, see work/README.md"],
                     ["done", tid, "--who", "claude", "--evidence", "read it, links work"]):
            code, out = self.t(*args)
            self.assertEqual(code, 0, out)
        code, out = self.t("show", tid)
        task = out["task"]
        self.assertEqual(task["status"], "done")
        self.assertEqual([h["action"] for h in task["history"]], ["new", "claim", "start", "submit", "done"])
        md = (self.space / "TASKS.md").read_text(encoding="utf-8")
        self.assertIn(tid, md)
        self.assertIn("Recently closed", md)

    def test_wrong_order_is_refused(self):
        tid = self.new()
        code, out = self.t("done", tid, "--who", "claude", "--evidence", "x")
        self.assertEqual(code, 1)
        self.assertIn("cannot done", out["error"])

    def test_submit_and_done_need_evidence_and_who(self):
        tid = self.new()
        self.t("start", tid, "--who", "codex")
        self.assertEqual(self.t("submit", tid, "--who", "codex")[0], 1)
        self.assertEqual(self.t("submit", tid, "--evidence", "x")[0], 1)

    def test_dispatched_ticket_cannot_be_self_reviewed(self):
        tid = self.new("refactor the backup tool")  # 'refactor' = long work -> dispatch -> review required
        self.t("start", tid, "--who", "codex")
        self.t("submit", tid, "--who", "codex", "--evidence", "done, tests pass")
        code, out = self.t("done", tid, "--who", "Codex", "--evidence", "I checked myself")
        self.assertEqual(code, 1)
        self.assertIn("independent review", out["error"])
        self.assertEqual(self.t("done", tid, "--who", "claude", "--evidence", "ran the tests")[0], 0)

    def test_retry_and_cancel(self):
        tid = self.new()
        self.t("start", tid, "--who", "codex")
        self.assertEqual(self.t("fail", tid, "--who", "codex", "--reason", "blocked")[0], 0)
        self.assertEqual(self.t("retry", tid, "--who", "claude")[0], 0)
        self.assertEqual(self.t("cancel", tid, "--who", "claude")[0], 0)
        self.assertEqual(self.t("start", tid, "--who", "codex")[0], 1)

    def test_list_open_and_all(self):
        a, b = self.new("a"), self.new("b")
        self.t("cancel", b, "--who", "me")
        self.assertEqual([x["id"] for x in self.t("list")[1]["tasks"]], [a])
        self.assertEqual(len(self.t("list", "--all")[1]["tasks"]), 2)

    def test_unknown_project_and_executor(self):
        self.assertEqual(self.t("new", "--title", "x", "--project", "nope")[0], 1)
        self.assertEqual(self.t("new", "--title", "x", "--executor", "robot")[0], 1)

    def test_from_session_does_not_create_for_small_work(self):
        code, out = self.t("new", "--title", "fix a typo in work/README.md", "--from-session")
        self.assertEqual(code, 0)
        self.assertFalse(out["created"])
        self.assertFalse((self.space / ".space" / "tasks" / "tasks.json").exists())
        code, out = self.t("new", "--title", "fix a typo", "--from-session", "--mode", "dispatch")
        self.assertTrue(out["created"])

    def test_parallel_creation_never_reuses_an_id(self):
        script = str(self.space / ".space" / "tasks.py")
        def make(i):
            r = subprocess.run([sys.executable, script, "new", "--title", f"job {i}"], capture_output=True,
                               text=True, encoding="utf-8", cwd=str(self.space), timeout=60)
            return json.loads(r.stdout)["id"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(make, range(16)))
        self.assertEqual(len(set(ids)), 16)
        self.assertFalse((self.space / ".space" / "tasks" / ".lock").exists())


class Triage(TaskBase):
    def mode(self, title, note=""):
        return self.t("triage", "--title", title, "--note", note)[1]

    def test_small_edit_is_session(self):
        self.assertEqual(self.mode("fix a typo in the notes")["mode"], "session")

    def test_stop_list_hits_dispatch(self):
        for title in ("buy a domain", "log in to the bank site", "publish the post", "delete old drafts",
                      "change the VPN settings", "scrape 500 product pages", "refactor everything",
                      "edit the cron schedule", "rotate the api_key"):
            out = self.mode(title)
            self.assertEqual(out["mode"], "dispatch", title)
            self.assertTrue(out["independent_review"])

    def test_negation_is_not_a_hit(self):
        self.assertEqual(self.mode("tidy the folder", "no deleting, nothing to publish")["mode"], "session")
        self.assertEqual(self.mode("tidy the folder", "without spending money")["mode"], "session")
        self.assertEqual(self.mode("tidy the folder", "then delete the old copy")["mode"], "dispatch")

    def test_no_permission_and_urgent(self):
        out = self.mode("update the notes", "needs approval first")
        self.assertEqual(out["mode"], "dispatch")
        self.assertIn("ask the user", out["next"])
        self.assertEqual(self.t("triage", "--title", "x", "--urgent")[1]["mode"], "urgent")

    def test_stop_list_is_configurable(self):
        self.config(tasks={"stop_list": [{"key": "boss", "en": "boss topic", "zh": "老板", "pattern": "pricing"}]})
        self.assertEqual(self.mode("change the pricing page")["mode"], "dispatch")
        self.assertEqual(self.mode("delete old drafts")["mode"], "session")


class ChineseTasks(TaskBase):
    language = "zh-CN"

    def test_chinese_triage_and_negation(self):
        self.assertEqual(self.t("triage", "--title", "改一下工作 README 的错字")[1]["mode"], "session")
        out = self.t("triage", "--title", "清理旧草稿")[1]
        self.assertEqual(out["mode"], "dispatch")
        self.assertIn("删除", out["hits"])
        self.assertEqual(self.t("triage", "--title", "整理文件夹", "--note", "不涉及删除，不花钱")[1]["mode"], "session")
        self.assertEqual(self.t("triage", "--title", "跑一个 3 小时的整理")[1]["mode"], "dispatch")

    def test_chinese_messages_and_tasks_md(self):
        tid = self.new("写周报", "--project", "general")
        code, out = self.t("done", tid, "--who", "claude", "--evidence", "x")
        self.assertIn("不能", out["error"])
        self.assertIn("没结的单", (self.space / "TASKS.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
