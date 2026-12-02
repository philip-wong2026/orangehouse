"""Fresh-copy verification test for dispatch-lite.

Copies tools/dispatch-lite/ into a brand-new temporary directory (never deleting
existing files) and runs both `python3 -B demo.py` and
`python3 -B -m unittest discover -s tests -v` from inside that fresh copy.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOL_DIR = Path(__file__).resolve().parent.parent


class FreshCopyTestCase(unittest.TestCase):
    def test_demo_and_unit_tests_pass_in_fresh_copy(self) -> None:
        if os.environ.get("DISPATCH_LITE_SKIP_FRESH_COPY") == "1":
            self.skipTest("Already executing inside fresh-copy verification.")

        fresh_root = Path(tempfile.mkdtemp(prefix="dispatch-lite-fresh-copy-"))
        fresh_tool = fresh_root / "dispatch-lite"
        shutil.copytree(
            TOOL_DIR,
            fresh_tool,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

        demo_proc = subprocess.run(
            [sys.executable, "-B", "demo.py"],
            cwd=str(fresh_tool),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            demo_proc.returncode,
            0,
            f"demo.py failed in fresh copy:\nSTDOUT:\n{demo_proc.stdout}\nSTDERR:\n{demo_proc.stderr}",
        )
        self.assertIn("Demo completed successfully.", demo_proc.stdout)

        env = dict(os.environ)
        env["DISPATCH_LITE_SKIP_FRESH_COPY"] = "1"
        test_proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=str(fresh_tool),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            test_proc.returncode,
            0,
            f"unittest failed in fresh copy:\nSTDOUT:\n{test_proc.stdout}\nSTDERR:\n{test_proc.stderr}",
        )
        self.assertIn("OK", test_proc.stderr)


if __name__ == "__main__":
    unittest.main()
