"""Atomic JSON persistence and append-only JSONL archiving for board state."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

from .models import BoardConfig, BoardState


class StoreError(RuntimeError):
    """Raised when reading or writing the board state fails."""


class BoardStore:
    """Persist BoardState atomically to a local JSON file with file locking."""

    def __init__(self, state_path: str | Path, archive_path: str | Path | None = None) -> None:
        self.state_path = Path(state_path).expanduser()
        if archive_path is None:
            self.archive_path = self.state_path.with_name(f"{self.state_path.stem}.archive.jsonl")
        else:
            self.archive_path = Path(archive_path).expanduser()
        self.lock_path = self.state_path.with_name(f"{self.state_path.name}.lock")

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Acquire an exclusive advisory lock around state mutations."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.lock_path, "a+", encoding="utf-8") as lock_file:
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def exists(self) -> bool:
        return self.state_path.exists()

    def load(self, default_config: BoardConfig | None = None) -> BoardState:
        """Load board state from disk, or return a fresh state if missing."""
        if not self.state_path.exists():
            return BoardState(config=default_config or BoardConfig())
        try:
            raw_text = self.state_path.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
        except (OSError, json.JSONDecodeError) as exc:
            raise StoreError(f"Failed to read board state at {self.state_path}: {exc}") from exc
        if not isinstance(payload, dict):
            raise StoreError(f"Board state at {self.state_path} must be a JSON object")
        try:
            return BoardState.from_dict(payload)
        except (KeyError, TypeError, ValueError) as exc:
            raise StoreError(f"Invalid board state schema at {self.state_path}: {exc}") from exc

    def save(self, state: BoardState) -> None:
        """Write board state atomically via a temporary file and os.replace."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(state.to_dict(), ensure_ascii=False, indent=2) + "\n"
        tmp_path: Path | None = None
        try:
            fd, raw_tmp = tempfile.mkstemp(
                prefix=f".{self.state_path.name}.",
                suffix=".tmp",
                dir=str(self.state_path.parent),
            )
            tmp_path = Path(raw_tmp)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.state_path)
            tmp_path = None
        except OSError as exc:
            raise StoreError(f"Failed to save board state at {self.state_path}: {exc}") from exc
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def append_archive(self, records: list[dict[str, Any]]) -> int:
        """Append swept items or card retirement records to the JSONL archive."""
        if not records:
            return 0
        self.archive_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.archive_path, "a", encoding="utf-8") as handle:
                for record in records:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
        except OSError as exc:
            raise StoreError(f"Failed to append archive at {self.archive_path}: {exc}") from exc
        return len(records)

    def read_archive(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Read archive records (most recent `limit` entries if specified)."""
        if not self.archive_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        try:
            with open(self.archive_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    stripped = line.strip()
                    if stripped:
                        entries.append(json.loads(stripped))
        except (OSError, json.JSONDecodeError) as exc:
            raise StoreError(f"Failed to read archive at {self.archive_path}: {exc}") from exc
        if limit is not None and limit >= 0:
            return entries[-limit:] if limit > 0 else []
        return entries
