"""Screen observation and OCR adapter layer for reading the iPhone display."""

from __future__ import annotations

import hashlib
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence


@dataclass(frozen=True)
class TextBlock:
    """One recognized piece of text on the screen with optional center point."""

    text: str
    x: Optional[int] = None
    y: Optional[int] = None
    confidence: float = 1.0


@dataclass(frozen=True)
class ScreenSnapshot:
    """Structured observation captured from the dedicated iPhone screen."""

    captured_at: str
    raw_text: str
    app_name: str = ""
    image_path: str = ""
    blocks: Sequence[TextBlock] = field(default_factory=tuple)
    fingerprint: str = ""

    def __post_init__(self) -> None:
        if not self.fingerprint:
            normalized = f"{self.app_name.strip().lower()}\n{self.raw_text.strip()}".encode("utf-8")
            digest = hashlib.sha256(normalized).hexdigest()[:16]
            object.__setattr__(self, "fingerprint", digest)

    @property
    def is_empty(self) -> bool:
        return not self.raw_text.strip() and not self.blocks


class ScreenReader(ABC):
    """Abstract interface for capturing and reading the iPhone screen."""

    @abstractmethod
    def capture(self) -> ScreenSnapshot:
        """Observe the current phone screen and return a ScreenSnapshot."""


class StaticScreenReader(ScreenReader):
    """Deterministic reader backed by a sequence of snapshots (for tests/replays)."""

    def __init__(self, snapshots: Sequence[ScreenSnapshot]):
        if not snapshots:
            raise ValueError("StaticScreenReader requires at least one snapshot")
        self._snapshots = list(snapshots)
        self._index = 0

    def capture(self) -> ScreenSnapshot:
        snap = self._snapshots[min(self._index, len(self._snapshots) - 1)]
        self._index += 1
        return snap


class TextFileScreenReader(ScreenReader):
    """Reads pre-extracted OCR text from a local UTF-8 text file."""

    def __init__(self, text_path: str | Path, app_name: str = ""):
        self.text_path = Path(text_path).expanduser()
        self.app_name = app_name

    def capture(self) -> ScreenSnapshot:
        raw = self.text_path.read_text(encoding="utf-8")
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        blocks = tuple(TextBlock(text=line) for line in lines)
        now = datetime.now(timezone.utc).isoformat()
        return ScreenSnapshot(
            captured_at=now,
            raw_text="\n".join(lines),
            app_name=self.app_name,
            image_path="",
            blocks=blocks,
        )


class CommandScreenReader(ScreenReader):
    """Captures a frame via a local capture command and extracts text via an OCR command.

    Example capture commands (macOS):
      - QuickTime / iPhone Mirroring region:
        ["screencapture", "-x", "-R", "0,40,390,844", "{image}"]
      - USB screenshot via libimobiledevice:
        ["idevicescreenshot", "{image}"]

    Example OCR command:
      - Tesseract: ["tesseract", "{image}", "stdout", "-l", "chi_sim+eng"]
    """

    def __init__(
        self,
        output_image: str | Path,
        capture_cmd: Sequence[str],
        ocr_cmd: Sequence[str],
        app_name: str = "",
        runner: Optional[Callable[[Sequence[str]], str]] = None,
    ):
        self.output_image = Path(output_image).expanduser()
        self.capture_cmd = list(capture_cmd)
        self.ocr_cmd = list(ocr_cmd)
        self.app_name = app_name
        self._runner = runner or self._default_runner

    @staticmethod
    def _default_runner(cmd: Sequence[str]) -> str:
        proc = subprocess.run(
            list(cmd),
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
        return proc.stdout

    def _substitute(self, template: Sequence[str]) -> List[str]:
        img = str(self.output_image)
        return [part.replace("{image}", img) for part in template]

    def capture(self) -> ScreenSnapshot:
        self.output_image.parent.mkdir(parents=True, exist_ok=True)
        self._runner(self._substitute(self.capture_cmd))
        raw_out = self._runner(self._substitute(self.ocr_cmd))
        lines = [line.strip() for line in raw_out.splitlines() if line.strip()]
        blocks = tuple(TextBlock(text=line) for line in lines)
        now = datetime.now(timezone.utc).isoformat()
        return ScreenSnapshot(
            captured_at=now,
            raw_text="\n".join(lines),
            app_name=self.app_name,
            image_path=str(self.output_image),
            blocks=blocks,
        )
