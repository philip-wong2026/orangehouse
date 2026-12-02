"""Run every part's tests, then install everything into a fresh temporary folder."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
failed = []


def run(label, command, cwd=ROOT):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = (result.stdout + result.stderr).strip().splitlines()
    print("==", label, "exit", result.returncode, flush=True)
    for line in tail[-4:] if result.returncode == 0 else tail[-60:]:
        print("  ", line.encode("ascii", "backslashreplace").decode())
    if result.returncode != 0:
        failed.append(label)


for folder in sorted((ROOT / "tools").iterdir()) + [ROOT / "houserules"]:
    if (folder / "tests").is_dir():
        run(folder.name, [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"], folder)

work = Path(tempfile.mkdtemp())
for language in ("en", "zh-CN"):
    answers = work / ("answers-%s.json" % language)
    answers.write_text(json.dumps({
        "target": str(work / ("space-" + language)), "name": "Alex", "ai": ["A", "B"],
        "always_on": True, "chat": True, "reading": True, "private": True, "phone": True,
    }), encoding="utf-8")
    run("install " + language, [sys.executable, "-B", "tools/installer/install.py",
                                "--language", language, "--answers", str(answers), "--yes"])

print("FAILED:", ", ".join(failed) if failed else "none")
sys.exit(1 if failed else 0)
