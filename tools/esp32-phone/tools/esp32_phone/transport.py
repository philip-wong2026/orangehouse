"""Serial transport layer for talking to the ESP32-S3 firmware."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List, Optional


class TransportError(RuntimeError):
    """Raised when communication with the ESP32-S3 board fails."""


class SerialTransport(ABC):
    """Abstract line-oriented transport to the ESP32-S3 bridge."""

    @abstractmethod
    def send_command(self, command: str) -> str:
        """Send one ASCII command line and return the response line."""

    def close(self) -> None:
        """Release underlying resources if any."""


class MockTransport(SerialTransport):
    """In-memory mock transport for unit tests and --dry-run sessions."""

    def __init__(self, ble_connected: bool = True, responses: Optional[Dict[str, str]] = None):
        self.ble_connected = ble_connected
        self.responses = dict(responses or {})
        self.sent_commands: List[str] = []
        self.closed = False

    def send_command(self, command: str) -> str:
        if self.closed:
            raise TransportError("Transport is already closed")
        cmd = command.strip()
        self.sent_commands.append(cmd)
        if cmd in self.responses:
            return self.responses[cmd]
        verb = cmd.split()[0].upper() if cmd else ""
        if verb == "PING":
            state = "CONNECTED" if self.ble_connected else "DISCONNECTED"
            return f"OK PONG BLE={state}"
        if verb == "STOP":
            return "OK STOPPED"
        if not self.ble_connected:
            return "ERR NOT_CONNECTED"
        return f"OK {verb}"

    def close(self) -> None:
        self.closed = True


class PySerialTransport(SerialTransport):
    """Real USB CDC serial transport using pyserial (imported lazily)."""

    def __init__(self, port: str, baudrate: int = 115200, timeout: float = 2.0):
        try:
            import serial  # type: ignore
        except ImportError as exc:
            raise TransportError(
                "pyserial is not installed. Run `pip install pyserial` or use --dry-run."
            ) from exc

        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        try:
            self._ser = serial.Serial(port=port, baudrate=baudrate, timeout=timeout)
        except Exception as exc:
            raise TransportError(f"Failed to open serial port {port}: {exc}") from exc

    def send_command(self, command: str) -> str:
        payload = (command.strip() + "\n").encode("ascii")
        try:
            self._ser.write(payload)
            self._ser.flush()
            raw = self._ser.readline()
        except Exception as exc:
            raise TransportError(f"Serial I/O error on {self.port}: {exc}") from exc
        if not raw:
            raise TransportError(f"Timed out waiting for response to {command!r}")
        return raw.decode("ascii", errors="replace").strip()

    def close(self) -> None:
        if getattr(self, "_ser", None) is not None:
            self._ser.close()
            self._ser = None
