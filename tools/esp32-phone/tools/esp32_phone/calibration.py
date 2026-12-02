"""Screen-point to BLE HID movement calibration for iOS AssistiveTouch."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Tuple


class CalibrationError(ValueError):
    """Raised when screen coordinates or calibration settings are invalid."""


@dataclass
class CalibrationProfile:
    """Maps logical iPhone screen points (pt) to ESP32-S3 HID mouse deltas.

    iOS AssistiveTouch treats a BLE mouse as a relative pointer. Resetting to
    the top-left corner (`HOME`) gives a repeatable (0, 0) reference before
    moving to a target point `(x, y)`.
    """

    device_label: str = "spare-iphone"
    screen_width: int = 375
    screen_height: int = 812
    hid_units_per_pt_x: float = 1.0
    hid_units_per_pt_y: float = 1.0
    origin_offset_x: int = 0
    origin_offset_y: int = 0
    home_before_tap: bool = True

    def __post_init__(self) -> None:
        if self.screen_width <= 0 or self.screen_height <= 0:
            raise CalibrationError("screen_width and screen_height must be positive")
        if self.hid_units_per_pt_x <= 0 or self.hid_units_per_pt_y <= 0:
            raise CalibrationError("hid_units_per_pt_x and hid_units_per_pt_y must be positive")

    def validate_point(self, x: int, y: int) -> None:
        if x < 0 or x > self.screen_width or y < 0 or y > self.screen_height:
            raise CalibrationError(
                f"Point ({x}, {y}) outside screen bounds "
                f"[0..{self.screen_width}] x [0..{self.screen_height}]"
            )

    def point_to_hid_from_origin(self, x: int, y: int) -> Tuple[int, int]:
        """Convert logical screen point (x, y) to HID deltas from top-left (0, 0)."""
        self.validate_point(x, y)
        dx = round(x * self.hid_units_per_pt_x) + self.origin_offset_x
        dy = round(y * self.hid_units_per_pt_y) + self.origin_offset_y
        return int(dx), int(dy)

    def delta_to_hid(self, dx_pt: int, dy_pt: int) -> Tuple[int, int]:
        """Convert a relative point delta into HID delta units."""
        return (
            int(round(dx_pt * self.hid_units_per_pt_x)),
            int(round(dy_pt * self.hid_units_per_pt_y)),
        )

    def save(self, path: str | Path) -> Path:
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return target

    @classmethod
    def load(cls, path: str | Path) -> "CalibrationProfile":
        src = Path(path).expanduser()
        data = json.loads(src.read_text(encoding="utf-8"))
        return cls(**data)
