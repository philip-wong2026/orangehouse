"""ASCII serial protocol encoder and validator for ESP32-S3 BLE HID bridge."""

from __future__ import annotations

from typing import List, Tuple

MAX_HID_DELTA = 127
MAX_TOTAL_MOVE = 4000
MAX_SWIPE_STEPS = 120
MIN_SWIPE_DELAY_MS = 5
MAX_SWIPE_DELAY_MS = 200
VALID_BUTTONS = frozenset({"L", "R"})


class ProtocolError(ValueError):
    """Raised when a command or response violates the bridge protocol."""


def _validate_int(name: str, value: int, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProtocolError(f"{name} must be an integer, got {type(value).__name__}")
    if value < low or value > high:
        raise ProtocolError(f"{name}={value} out of range [{low}, {high}]")
    return value


def chunk_delta(dx: int, dy: int, max_step: int = MAX_HID_DELTA) -> List[Tuple[int, int]]:
    """Split a relative movement into HID-safe steps within [-max_step, max_step]."""
    _validate_int("dx", dx, -MAX_TOTAL_MOVE, MAX_TOTAL_MOVE)
    _validate_int("dy", dy, -MAX_TOTAL_MOVE, MAX_TOTAL_MOVE)
    _validate_int("max_step", max_step, 1, MAX_HID_DELTA)

    if dx == 0 and dy == 0:
        return []

    steps: List[Tuple[int, int]] = []
    rem_x, rem_y = dx, dy
    while rem_x != 0 or rem_y != 0:
        step_x = max(-max_step, min(max_step, rem_x))
        step_y = max(-max_step, min(max_step, rem_y))
        steps.append((step_x, step_y))
        rem_x -= step_x
        rem_y -= step_y
    return steps


def cmd_ping() -> str:
    return "PING"


def cmd_stop() -> str:
    return "STOP"


def cmd_home() -> str:
    return "HOME"


def cmd_move(dx: int, dy: int) -> str:
    _validate_int("dx", dx, -MAX_TOTAL_MOVE, MAX_TOTAL_MOVE)
    _validate_int("dy", dy, -MAX_TOTAL_MOVE, MAX_TOTAL_MOVE)
    return f"MOVE {dx} {dy}"


def cmd_click(button: str = "L") -> str:
    btn = button.upper()
    if btn not in VALID_BUTTONS:
        raise ProtocolError(f"Unsupported button: {button!r}")
    return f"CLICK {btn}"


def cmd_double_click() -> str:
    return "DOUBLE_CLICK"


def cmd_press(button: str = "L") -> str:
    btn = button.upper()
    if btn not in VALID_BUTTONS:
        raise ProtocolError(f"Unsupported button: {button!r}")
    return f"PRESS {btn}"


def cmd_release(button: str = "ALL") -> str:
    btn = button.upper()
    if btn not in (VALID_BUTTONS | {"ALL"}):
        raise ProtocolError(f"Unsupported release target: {button!r}")
    return f"RELEASE {btn}"


def cmd_scroll(delta: int) -> str:
    _validate_int("delta", delta, -MAX_HID_DELTA, MAX_HID_DELTA)
    return f"SCROLL {delta}"


def cmd_swipe(dx: int, dy: int, steps: int = 18, delay_ms: int = 12) -> str:
    _validate_int("dx", dx, -MAX_TOTAL_MOVE, MAX_TOTAL_MOVE)
    _validate_int("dy", dy, -MAX_TOTAL_MOVE, MAX_TOTAL_MOVE)
    _validate_int("steps", steps, 1, MAX_SWIPE_STEPS)
    _validate_int("delay_ms", delay_ms, MIN_SWIPE_DELAY_MS, MAX_SWIPE_DELAY_MS)
    return f"SWIPE {dx} {dy} {steps} {delay_ms}"


def parse_response(line: str) -> Tuple[bool, str]:
    """Parse a response line from the ESP32-S3 firmware.

    Returns (ok, detail). Raises ProtocolError on empty or malformed frames.
    """
    cleaned = line.strip()
    if not cleaned:
        raise ProtocolError("Empty response from ESP32-S3")
    if cleaned.startswith("OK"):
        detail = cleaned[2:].strip()
        return True, detail
    if cleaned.startswith("ERR"):
        detail = cleaned[3:].strip()
        return False, detail
    raise ProtocolError(f"Unexpected firmware response: {cleaned!r}")
