"""Validation and enforcement for one-sentence private conclusions."""

from __future__ import annotations

from dataclasses import dataclass
import re

from .config import ConclusionPolicy

# Common abbreviations whose dots should not count as sentence endings.
_ABBREV_RE = re.compile(
    r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|a\.m|p\.m)\.",
    re.IGNORECASE,
)
_DECIMAL_RE = re.compile(r"(?<=\d)\.(?=\d)")
_SENTENCE_SPLIT_RE = re.compile(r"[.!?。！？]+")

VALID_VERDICT_PREFIXES: dict[str, str] = {
    "yes": "Yes",
    "no": "No",
    "conflict": "Conflict",
    "unavailable": "Unavailable",
}


class ConclusionViolationError(ValueError):
    """Raised when a private assistant reply breaks the one-sentence contract."""

    def __init__(self, reasons: list[str]) -> None:
        self.reasons = reasons
        super().__init__("; ".join(reasons))


@dataclass(frozen=True)
class ConclusionCheckResult:
    """Result of validating a one-sentence conclusion."""

    ok: bool
    text: str
    reasons: tuple[str, ...]


def count_sentences(text: str) -> int:
    """Count sentences in English or Chinese prose without tripping on decimals or common abbreviations."""
    normalized = text.strip()
    if not normalized:
        return 0
    masked = _DECIMAL_RE.sub("_", normalized)
    masked = _ABBREV_RE.sub(lambda m: m.group(0).replace(".", "_"), masked)
    parts = [segment.strip() for segment in _SENTENCE_SPLIT_RE.split(masked) if segment.strip()]
    return len(parts)


def validate_conclusion(
    text: str,
    policy: ConclusionPolicy | None = None,
) -> ConclusionCheckResult:
    """Validate that a reply is a single, bounded, non-leaking sentence."""
    active_policy = policy if policy is not None else ConclusionPolicy()
    reasons: list[str] = []

    if not isinstance(text, str) or not text.strip():
        return ConclusionCheckResult(ok=False, text="", reasons=("Conclusion must not be empty.",))

    if not active_policy.allow_newlines and ("\n" in text or "\r" in text):
        reasons.append("Conclusion must be a single line with no line breaks.")

    cleaned = " ".join(text.split())
    if len(cleaned) > active_policy.max_chars:
        reasons.append(
            f"Conclusion length {len(cleaned)} exceeds limit of {active_policy.max_chars} characters."
        )

    sentence_total = count_sentences(cleaned)
    if sentence_total > active_policy.max_sentences:
        reasons.append(
            f"Conclusion contains {sentence_total} sentences; maximum allowed is {active_policy.max_sentences}."
        )

    for pattern in active_policy.forbidden_patterns:
        if re.search(pattern, cleaned):
            reasons.append(f"Conclusion matched forbidden sensitive pattern: {pattern}")

    return ConclusionCheckResult(
        ok=len(reasons) == 0,
        text=cleaned,
        reasons=tuple(reasons),
    )


def enforce_conclusion(
    raw_text: str,
    policy: ConclusionPolicy | None = None,
) -> str:
    """Return a clean one-sentence conclusion or fail closed to the policy fallback."""
    active_policy = policy if policy is not None else ConclusionPolicy()
    result = validate_conclusion(raw_text, policy=active_policy)
    if result.ok:
        return result.text
    return active_policy.fallback_message


def format_verdict(
    status: str,
    reason: str,
    policy: ConclusionPolicy | None = None,
) -> str:
    """Build and validate a short one-sentence verdict for cross-boundary handoff."""
    key = status.strip().lower()
    if key not in VALID_VERDICT_PREFIXES:
        allowed = ", ".join(sorted(VALID_VERDICT_PREFIXES))
        raise ValueError(f"Unsupported verdict status '{status}'. Expected one of: {allowed}.")
    detail = " ".join(reason.strip().split())
    if not detail:
        raise ValueError("Verdict reason must not be empty.")
    if detail[-1] not in ".!?。！？":
        detail = f"{detail}."
    candidate = f"{VALID_VERDICT_PREFIXES[key]}: {detail}"
    result = validate_conclusion(candidate, policy=policy)
    if not result.ok:
        raise ConclusionViolationError(list(result.reasons))
    return result.text
