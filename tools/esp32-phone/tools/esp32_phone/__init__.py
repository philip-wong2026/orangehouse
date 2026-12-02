"""Host-side controller for an old iPhone paired with an ESP32-S3 BLE HID mouse."""

from .calibration import CalibrationProfile
from .controller import ActionResult, PhoneController, SafetyStopError
from .protocol import MAX_HID_DELTA, ProtocolError, chunk_delta
from .safety import SafetyDecision, SafetyGuard, SafetyPolicy, StopLevel
from .screen_reader import ScreenReader, ScreenSnapshot
from .transport import MockTransport, PySerialTransport, SerialTransport

__all__ = [
    "ActionResult",
    "CalibrationProfile",
    "MAX_HID_DELTA",
    "MockTransport",
    "PhoneController",
    "ProtocolError",
    "PySerialTransport",
    "SafetyDecision",
    "SafetyGuard",
    "SafetyPolicy",
    "SafetyStopError",
    "ScreenReader",
    "ScreenSnapshot",
    "SerialTransport",
    "StopLevel",
    "chunk_delta",
]
