"""File-based handoff queue enforcing one-sentence conclusions across the boundary."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

from .conclusion import ConclusionViolationError, enforce_conclusion, validate_conclusion
from .config import ConclusionPolicy

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class HandoffRequest:
    """Question submitted from the work zone to the private assistant."""

    request_id: str
    topic: str
    question: str
    requester: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.request_id,
            "topic": self.topic,
            "question": self.question,
            "requester": self.requester,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class HandoffResponse:
    """One-sentence conclusion returned from the private assistant."""

    request_id: str
    status: str
    conclusion: str
    responded_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.request_id,
            "status": self.status,
            "conclusion": self.conclusion,
            "responded_at": self.responded_at,
        }


def _validate_request_id(request_id: str) -> str:
    cleaned = request_id.strip()
    if not _SAFE_ID_RE.match(cleaned):
        raise ValueError(
            "request_id must be 1-64 chars of letters, digits, '-' or '_', starting with alphanumeric."
        )
    return cleaned


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def submit_request(
    handoff_dir: str | Path,
    *,
    request_id: str,
    topic: str,
    question: str,
    requester: str = "alex",
) -> Path:
    """Write a work-side question into handoff_dir/requests/<id>.json."""
    safe_id = _validate_request_id(request_id)
    cleaned_topic = topic.strip()
    cleaned_question = question.strip()
    if not cleaned_topic:
        raise ValueError("topic must not be empty.")
    if not cleaned_question:
        raise ValueError("question must not be empty.")

    req_dir = Path(handoff_dir).expanduser() / "requests"
    req_dir.mkdir(parents=True, exist_ok=True)
    record = HandoffRequest(
        request_id=safe_id,
        topic=cleaned_topic,
        question=cleaned_question,
        requester=requester.strip() or "alex",
        created_at=_now_iso(),
    )
    target = req_dir / f"{safe_id}.json"
    target.write_text(json.dumps(record.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def write_response(
    handoff_dir: str | Path,
    *,
    request_id: str,
    conclusion: str,
    status: str = "answered",
    policy: ConclusionPolicy | None = None,
    fail_closed: bool = False,
) -> Path:
    """Validate and write a single-sentence private response into handoff_dir/responses/<id>.json."""
    safe_id = _validate_request_id(request_id)
    active_policy = policy if policy is not None else ConclusionPolicy()
    check = validate_conclusion(conclusion, policy=active_policy)
    if check.ok:
        final_text = check.text
        final_status = status.strip() or "answered"
    elif fail_closed:
        final_text = enforce_conclusion(conclusion, policy=active_policy)
        final_status = "redacted"
    else:
        raise ConclusionViolationError(list(check.reasons))

    resp_dir = Path(handoff_dir).expanduser() / "responses"
    resp_dir.mkdir(parents=True, exist_ok=True)
    record = HandoffResponse(
        request_id=safe_id,
        status=final_status,
        conclusion=final_text,
        responded_at=_now_iso(),
    )
    target = resp_dir / f"{safe_id}.json"
    target.write_text(json.dumps(record.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def read_response(
    handoff_dir: str | Path,
    request_id: str,
    *,
    policy: ConclusionPolicy | None = None,
) -> HandoffResponse:
    """Read and re-validate a response before surfacing it to the work assistant."""
    safe_id = _validate_request_id(request_id)
    target = Path(handoff_dir).expanduser() / "responses" / f"{safe_id}.json"
    raw = json.loads(target.read_text(encoding="utf-8"))
    allowed_keys = {"id", "status", "conclusion", "responded_at"}
    extra_keys = set(raw.keys()) - allowed_keys
    if extra_keys:
        raise ConclusionViolationError(
            [f"Response contains disallowed extra fields: {', '.join(sorted(extra_keys))}"]
        )
    conclusion = str(raw.get("conclusion", ""))
    check = validate_conclusion(conclusion, policy=policy)
    if not check.ok:
        raise ConclusionViolationError(list(check.reasons))
    return HandoffResponse(
        request_id=str(raw.get("id", safe_id)),
        status=str(raw.get("status", "answered")),
        conclusion=check.text,
        responded_at=str(raw.get("responded_at", "")),
    )
