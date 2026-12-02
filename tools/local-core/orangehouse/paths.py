"""Structured file scopes; prose is never interpreted as permission."""
from pathlib import Path, PurePosixPath, PureWindowsPath


def relative_name(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("invalid relative path")
    if "\\" in value or "\x00" in value or ":" in value:
        raise ValueError("portable relative paths must use forward slashes")
    parts = value.split("/")
    if any(p in ("", ".", "..") for p in parts) or PureWindowsPath(value).drive:
        raise ValueError("empty, absolute or traversal path")
    if PurePosixPath(value).is_absolute() or any(c in value for c in "*?[]\r\n"):
        raise ValueError("patterns are not file permissions")
    return value


def member(root, name, must_exist=True):
    name = relative_name(name)
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("root is not a directory")
    current = root
    for part in name.split("/"):
        current = current / part
        if current.is_symlink():
            raise ValueError("symlinks are not allowed")
    resolved = current.resolve(strict=must_exist)
    if root not in resolved.parents:
        raise ValueError("outside root")
    return current


def covers(grant, name):
    path = relative_name(grant["path"])
    kind = grant.get("kind")
    if kind not in ("file", "directory"):
        raise ValueError("scope kind must be file or directory")
    return name == path or (kind == "directory" and name.startswith(path + "/"))


def check(root, requested, grants, protected=(), action="read"):
    """Return decisions only. Never create a file or infer a grant from text."""
    if action not in ("read", "write"):
        raise ValueError("unsupported action")
    if not requested:
        raise ValueError("empty requested scope")
    decisions = []
    # Validate every rule, including unused ones, before making any decision.
    for rule in list(grants) + list(protected):
        relative_name(rule["path"])
        if rule.get("kind") not in ("file", "directory"):
            raise ValueError("invalid scope rule")
    for value in requested:
        name = relative_name(value)
        member(root, name, must_exist=(action == "read"))
        denied = any(covers(rule, name) or (action == "write" and rule["path"].startswith(name + "/"))
                     for rule in protected)
        granted = any(covers(rule, name) and rule.get(action) is True for rule in grants)
        decisions.append({"path": name, "allowed": granted and not denied,
                          "reason": "protected" if denied else "granted" if granted else "not-granted"})
    return {"ok": all(d["allowed"] for d in decisions), "decisions": decisions}
