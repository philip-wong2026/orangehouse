"""Evidence fingerprints. Hashes prove byte equality, not correctness or authorship."""
import datetime as dt
import hashlib
import json
import re
from .paths import member, relative_name


def fingerprint(root, name):
    path = member(root, name)
    if not path.is_file():
        raise ValueError("evidence must be a regular file")
    raw = path.read_bytes()
    return {"path": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def create(root, names):
    if not names or len(set(names)) != len(names):
        raise ValueError("evidence list must be nonempty and unique")
    return {"schema": 1, "created_at": dt.datetime.now().astimezone().isoformat(),
            "files": [fingerprint(root, relative_name(n)) for n in sorted(names)]}


def verify(root, manifest):
    if manifest.get("schema") != 1 or not isinstance(manifest.get("files"), list) or not manifest["files"]:
        raise ValueError("unsupported or empty evidence manifest")
    seen, changes = set(), []
    for expected in manifest["files"]:
        name = relative_name(expected["path"])
        size = expected.get("bytes")
        if (name in seen or isinstance(size, bool) or not isinstance(size, int) or size < 0
                or not re.fullmatch(r"[0-9a-f]{64}", str(expected.get("sha256", "")))):
            raise ValueError("invalid or duplicate evidence entry")
        seen.add(name)
        try:
            actual = fingerprint(root, name)
        except FileNotFoundError:
            changes.append({"path": name, "reason": "missing"})
            continue
        if actual != {k: expected[k] for k in ("path", "bytes", "sha256")}:
            changes.append({"path": name, "reason": "changed"})
    return {"ok": not changes, "checked": len(seen), "changes": changes}


def check_result(root, name, field, expected):
    """A small explicit JSON assertion, independent of the model's explanation."""
    result = json.loads(member(root, name).read_text(encoding="utf-8"))
    if not isinstance(result, dict) or field not in result:
        return {"ok": False, "path": name, "reason": "field-missing"}
    actual = result[field]
    return {"ok": type(actual) is type(expected) and actual == expected, "path": name,
            "reason": "matched" if type(actual) is type(expected) and actual == expected else "mismatch"}
