"""Configuration schema and loader for two-assistant isolation."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

DEFAULT_FORBIDDEN_PATTERNS: tuple[str, ...] = (
    # Private/home filesystem paths
    r"(?:^|\s)(?:~/(?:your-space/)?private\b|/Users/[^\s]+|/home/[^\s]+|[A-Za-z]:\\[^\s]+)",
    # Email addresses
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    # Phone-like sequences (international or local with separators)
    r"(?<!\d)(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3,4}[-.\s]?\d{4}(?!\d)",
    # Long numeric identifiers (bank cards, ID numbers, account numbers)
    r"(?<!\d)\d{8,}(?!\d)",
    # Currency figures (USD, CNY, EUR, GBP, JPY)
    r"(?:[$€£¥]\s?\d[\d,]*(?:\.\d+)?|\b(?:USD|CNY|RMB|EUR|GBP|JPY)\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*(?:元|块|美元|人民币))",
    # Common secret / token prefixes
    r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,}|xox[baprs]-[A-Za-z0-9-]{10,}|bot\d+:[A-Za-z0-9_-]{10,})\b",
)


@dataclass(frozen=True)
class AssistantSpec:
    """Configuration for a single assistant runtime."""

    name: str
    role: str
    workspace_dir: str
    config_dir: str
    session_dir: str
    os_user: str = ""
    channel_plugin: str = ""
    allowed_paths: tuple[str, ...] = ()
    denied_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConclusionPolicy:
    """Policy governing one-sentence replies from the private assistant."""

    max_chars: int = 140
    max_sentences: int = 1
    allow_newlines: bool = False
    forbidden_patterns: tuple[str, ...] = DEFAULT_FORBIDDEN_PATTERNS
    fallback_message: str = "Unable to confirm without exposing private details."


@dataclass(frozen=True)
class IsolationConfig:
    """Top-level two-assistant isolation configuration."""

    work: AssistantSpec
    private: AssistantSpec
    handoff_dir: str
    conclusion_policy: ConclusionPolicy = field(default_factory=ConclusionPolicy)


def expand_path(
    raw_path: str,
    *,
    base_dir: Path | None = None,
    home_dir: Path | None = None,
) -> Path:
    """Expand a user-relative or workspace-relative path deterministically."""
    if not raw_path or not raw_path.strip():
        raise ValueError("Path must not be empty.")
    cleaned = raw_path.strip()
    if cleaned == "~":
        target = home_dir if home_dir is not None else Path.home()
        return target.resolve(strict=False)
    if cleaned.startswith("~/") or cleaned.startswith("~\\"):
        root = home_dir if home_dir is not None else Path.home()
        target = root / cleaned[2:]
        return target.resolve(strict=False)
    path = Path(cleaned)
    if not path.is_absolute() and base_dir is not None:
        path = base_dir / path
    return path.resolve(strict=False)


def _parse_assistant(data: dict[str, Any], expected_role: str) -> AssistantSpec:
    required = ("name", "role", "workspace_dir", "config_dir", "session_dir")
    missing = [key for key in required if not data.get(key)]
    if missing:
        raise ValueError(f"{expected_role} assistant missing required fields: {', '.join(missing)}")
    role = str(data["role"]).strip()
    if role != expected_role:
        raise ValueError(f"Expected role '{expected_role}', got '{role}'.")
    return AssistantSpec(
        name=str(data["name"]).strip(),
        role=role,
        workspace_dir=str(data["workspace_dir"]).strip(),
        config_dir=str(data["config_dir"]).strip(),
        session_dir=str(data["session_dir"]).strip(),
        os_user=str(data.get("os_user", "")).strip(),
        channel_plugin=str(data.get("channel_plugin", "")).strip(),
        allowed_paths=tuple(str(p).strip() for p in data.get("allowed_paths", []) if str(p).strip()),
        denied_paths=tuple(str(p).strip() for p in data.get("denied_paths", []) if str(p).strip()),
    )


def _parse_conclusion_policy(data: dict[str, Any] | None) -> ConclusionPolicy:
    if not data:
        return ConclusionPolicy()
    max_chars = int(data.get("max_chars", 140))
    max_sentences = int(data.get("max_sentences", 1))
    if max_chars < 10:
        raise ValueError("conclusion_policy.max_chars must be at least 10.")
    if max_sentences < 1:
        raise ValueError("conclusion_policy.max_sentences must be at least 1.")
    patterns_raw = data.get("forbidden_patterns")
    if patterns_raw is None:
        patterns = DEFAULT_FORBIDDEN_PATTERNS
    else:
        patterns = tuple(str(p) for p in patterns_raw if str(p))
    return ConclusionPolicy(
        max_chars=max_chars,
        max_sentences=max_sentences,
        allow_newlines=bool(data.get("allow_newlines", False)),
        forbidden_patterns=patterns,
        fallback_message=str(
            data.get(
                "fallback_message",
                "Unable to confirm without exposing private details.",
            )
        ).strip(),
    )


def config_from_dict(raw: dict[str, Any]) -> IsolationConfig:
    """Build an IsolationConfig from a parsed JSON dictionary."""
    if not isinstance(raw, dict):
        raise ValueError("Top-level configuration must be a JSON object.")
    for section in ("work", "private", "handoff_dir"):
        if section not in raw:
            raise ValueError(f"Missing required configuration key: '{section}'.")
    work = _parse_assistant(raw["work"], expected_role="work")
    private = _parse_assistant(raw["private"], expected_role="private")
    handoff_dir = str(raw["handoff_dir"]).strip()
    if not handoff_dir:
        raise ValueError("handoff_dir must not be empty.")
    policy = _parse_conclusion_policy(raw.get("conclusion_policy"))
    return IsolationConfig(
        work=work,
        private=private,
        handoff_dir=handoff_dir,
        conclusion_policy=policy,
    )


def load_config(path: str | Path) -> IsolationConfig:
    """Load and validate an IsolationConfig from a JSON file."""
    file_path = Path(path)
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    return config_from_dict(raw)


def default_config_dict(root: str = "~/your-space") -> dict[str, Any]:
    """Return a generic two-assistant isolation configuration dictionary."""
    base = root.rstrip("/")
    return {
        "work": {
            "name": "alex",
            "role": "work",
            "workspace_dir": f"{base}/work",
            "config_dir": f"{base}/config/claude-work",
            "session_dir": f"{base}/sessions/work",
            "os_user": "work-assistant",
            "channel_plugin": "telegram@claude-plugins-official",
            "allowed_paths": [
                f"{base}/work",
                f"{base}/handoff",
            ],
            "denied_paths": [
                f"{base}/private",
                f"{base}/config/claude-private",
                f"{base}/sessions/private",
            ],
        },
        "private": {
            "name": "maya",
            "role": "private",
            "workspace_dir": f"{base}/private",
            "config_dir": f"{base}/config/claude-private",
            "session_dir": f"{base}/sessions/private",
            "os_user": "private-assistant",
            "channel_plugin": "local-only",
            "allowed_paths": [
                f"{base}/private",
                f"{base}/handoff",
            ],
            "denied_paths": [
                f"{base}/work",
                f"{base}/config/claude-work",
                f"{base}/sessions/work",
            ],
        },
        "handoff_dir": f"{base}/handoff",
        "conclusion_policy": {
            "max_chars": 140,
            "max_sentences": 1,
            "allow_newlines": False,
            "fallback_message": "Unable to confirm without exposing private details.",
        },
    }
