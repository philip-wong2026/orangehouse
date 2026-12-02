"""Offline example: run from tools/local-core/ with Python 3.9 or newer."""
import json
from pathlib import Path
import uuid
from orangehouse import evidence, paths, review, routing

ROOT = Path(__file__).resolve().parent
NOW = "2030-01-01T12:01:00+08:00"  # fixed fictional time; not a live quota reading


def load(name):
    return json.loads((ROOT / "examples" / name).read_text(encoding="utf-8"))


def main():
    artifacts = ROOT / "examples/artifacts"
    initial = evidence.create(artifacts, ["result.json", "notes.md"])
    verified = evidence.verify(artifacts, initial)
    state = load("review-state.json")
    reviewer = review.choose("alpha", load("review-config.json"), state["quotas"],
                             state["availability"], 3, NOW)
    scope = load("scope.json")
    permitted = paths.check(artifacts, ["result.json"], scope["grants"], scope["protected"])
    denied = paths.check(artifacts, ["drafts/private/sample.md"], scope["grants"], scope["protected"], "write")
    result = {"evidence_ok": verified["ok"], "reviewer": reviewer["provider"],
              "effort": reviewer["effort"], "read_allowed": permitted["ok"],
              "protected_write_blocked": not denied["ok"],
              "route": routing.plan(load("request.json"), load("route-config.json"), NOW)["worker"],
              "external_calls": 0}
    assert result == {"evidence_ok": True, "reviewer": "beta", "effort": "high", "read_allowed": True,
                      "protected_write_blocked": True, "route": "builder", "external_calls": 0}
    # Unique output directory; previous evidence is never overwritten.
    output = ROOT / "_demo" / uuid.uuid4().hex
    output.mkdir(parents=True)
    (output / "manifest.json").write_text(json.dumps(initial, indent=2) + "\n", encoding="utf-8")
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    print("Saved local demonstration to _demo/" + output.name)


if __name__ == "__main__":
    main()
