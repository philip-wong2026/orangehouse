"""Scan every reachable Git file version and metadata, or a local directory.

Only locations and categories are returned. No excerpts or matched values are logged.
This is a candidate detector, not a guarantee that arbitrary personal data is absent.
"""
import os
from pathlib import Path
import re
import subprocess
import unicodedata

RULES = (
    ("email", r"(?<![\w@])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ("phone", r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d{9}(?!\d)"),
    ("identity-number", r"(?<!\w)\d{17}[\dXx](?!\w)"),
    ("long-number", r"(?<!\w)\d{12,19}(?!\w)"),
    ("private-key", r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    ("token", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|xox[abprs]-[A-Za-z0-9-]{10,}|\d{8,10}:[A-Za-z0-9_-]{35})\b"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
    ("credential-assignment", r"(?i)\b(?:password|passwd|api[_-]?key|access[_-]?token|auth[_-]?token|secret|cookie)\s*[:=]\s*[\x27\x22][^\x27\x22\n]{8,}"),
    ("local-path", r"(?:/Users/|/home/|[A-Z]:\\Users\\|/Volumes/)[\w.-]+(?:[/\\][^\s\x27\x22<>]*)?"),
    ("ip-address", r"(?<![\w])(?:\d{1,3}\.){3}\d{1,3}(?![\w])"),
    ("internal-host", r"[\w.-]+\.(?:local|internal|lan|ts\.net)\b"),
    ("address-candidate", r"[\u4e00-\u9fff]{2,}(?:街道|小区|号楼)|\d+\s*单元|\d+\s*号楼"),
)


def normalize(value):
    return unicodedata.normalize("NFKC", value).casefold()


def terms_from(path):
    if path is None:
        return []
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    terms = [normalize(line.strip()) for line in lines if line.strip() and not line.lstrip().startswith("#")]
    if not terms:
        raise ValueError("empty private terms file")
    return list(dict.fromkeys(terms))


def scan_text(text, location, terms):
    result = []
    for number, line in enumerate(text.splitlines(), 1):
        normal = normalize(line)
        kinds = [name for name, pattern in RULES if re.search(pattern, normal, re.I)]
        if any(term in normal for term in terms):
            kinds.append("private-term")
        # Noreply and other author identities remain findings; no automatic exemption.
        if re.match(r"^(?:author|committer|tagger) .+ <.*> \d+ [+-]\d+", line):
            kinds.append("identity-metadata")
        for kind in sorted(set(kinds)):
            result.append(dict(location, line=number, type=kind))
    return result


def finish(hits, unchecked, **coverage):
    return {"ok": not hits and not unchecked, "hits": hits, "unchecked": unchecked,
            "coverage": coverage, "limitation": "No matches do not prove absence; review findings and supply private terms."}


def directory(root, terms=()):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("scan root is not a directory")
    hits, unchecked, count = [], [], 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "__pycache__"))
        for d in list(dirs):
            p = Path(folder) / d
            if p.is_symlink():
                unchecked.append({"path": p.relative_to(root).as_posix(), "type": "symlink"})
                dirs.remove(d)
        for name in sorted(files):
            p = Path(folder) / name
            rel = p.relative_to(root).as_posix()
            loc = {"path": rel}
            hits.extend(scan_text(rel, dict(loc, area="filename"), terms))
            if p.is_symlink():
                unchecked.append(dict(loc, type="symlink"))
                continue
            try:
                raw = p.read_bytes()
                text = raw.decode("utf-8")
                if b"\x00" in raw:
                    raise UnicodeError()
                if text.startswith("version https://git-lfs.github.com/spec/v1"):
                    unchecked.append(dict(loc, type="lfs-pointer"))
                hits.extend(scan_text(text, loc, terms))
                count += 1
            except UnicodeError:
                unchecked.append(dict(loc, type="binary-or-non-utf8"))
            except OSError:
                unchecked.append(dict(loc, type="unreadable"))
    return finish(hits, unchecked, files=count, private_terms_supplied=bool(terms))


def history(git_dir, terms=()):
    git_dir = Path(git_dir).resolve(strict=True)
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")

    def git(*args):
        return subprocess.check_output(["git", "--git-dir", str(git_dir), *args],
                                       env=env, stderr=subprocess.PIPE)

    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("shallow history is incomplete; use a full local mirror")
    # A replace/graft changes the meaning of history and is not accepted for release audit.
    refs = git("for-each-ref", "--format=%(refname)").decode("utf-8").splitlines()
    if any(r.startswith("refs/replace/") for r in refs) or (git_dir / "info/grafts").exists():
        raise ValueError("replace refs or grafts make history ambiguous")
    commits = git("rev-list", "--all", "--reverse").decode().split()
    if not refs:
        raise ValueError("no Git refs to audit")
    hits, unchecked, blobs, version_count, paths = [], [], {}, 0, set()
    for ref in refs:
        hits.extend(scan_text(ref, {"path": "[ref]", "ref": ref}, terms))
        oid = git("rev-parse", ref).decode().strip()
        if git("cat-file", "-t", oid).strip() == b"tag":
            hits.extend(scan_text(git("cat-file", "tag", oid).decode("utf-8"),
                                  {"path": "[tag metadata]", "ref": ref}, terms))
    for commit in commits:
        hits.extend(scan_text(git("cat-file", "commit", commit).decode("utf-8"),
                              {"path": "[commit metadata]", "commit": commit}, terms))
        for row in git("ls-tree", "-rz", commit).split(b"\0"):
            if not row:
                continue
            metadata, path_raw = row.split(b"\t", 1)
            mode, kind, oid = metadata.decode().split()
            path = path_raw.decode("utf-8")
            loc = {"path": path, "commit": commit}
            paths.add(path)
            version_count += 1
            hits.extend(scan_text(path, dict(loc, area="filename"), terms))
            if kind != "blob" or mode == "120000":
                unchecked.append(dict(loc, type="submodule-or-symlink"))
                continue
            if oid not in blobs:
                raw = git("cat-file", "blob", oid)
                try:
                    text = raw.decode("utf-8")
                    if b"\x00" in raw:
                        raise UnicodeError()
                    blobs[oid] = (scan_text(text, {}, terms),
                                  "lfs-pointer" if text.startswith("version https://git-lfs.github.com/spec/v1") else None)
                except UnicodeError:
                    blobs[oid] = ([], "binary-or-non-utf8")
            matches, problem = blobs[oid]
            hits.extend(dict(loc, **match) for match in matches)
            if problem:
                unchecked.append(dict(loc, type=problem))
    # Tags pointing directly to trees/blobs are uncommon and require a separate manual review.
    for ref in refs:
        kind = git("cat-file", "-t", ref + "^{}").strip()
        if kind != b"commit":
            unchecked.append({"path": "[ref target]", "ref": ref, "type": "non-commit-target"})
    return finish(hits, unchecked, refs=len(refs), commits=len(commits), unique_paths=len(paths),
                  unique_blobs=len(blobs), file_versions=version_count, private_terms_supplied=bool(terms))
