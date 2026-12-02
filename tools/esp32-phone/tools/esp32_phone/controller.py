"""High-level PhoneController running the Observe -> Check -> Act loop."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from . import protocol
from .calibration import CalibrationProfile
from .safety import SafetyDecision, SafetyGuard, StopLevel
from .screen_reader import ScreenReader, ScreenSnapshot
from .transport import SerialTransport, TransportError


class SafetyStopError(RuntimeError):
    """Raised when the SafetyGuard halts or pauses an action."""

    def __init__(self, decision: SafetyDecision):
        super().__init__(f"[{decision.level.value}] {decision.rule_id}: {decision.reason}")
        self.decision = decision


@dataclass(frozen=True)
class ActionResult:
    """Structured record of one controller call."""

    action: str
    executed: bool
    decision: SafetyDecision
    commands_sent: List[str]
    snapshot_fingerprint: str = ""


class PhoneController:
    """Controls a dedicated iPhone via ESP32-S3 with mandatory screen safety checks."""

    def __init__(
        self,
        transport: SerialTransport,
        calibration: CalibrationProfile,
        screen_reader: Optional[ScreenReader] = None,
        safety_guard: Optional[SafetyGuard] = None,
        audit_log_path: Optional[str | Path] = None,
    ):
        self.transport = transport
        self.calibration = calibration
        self.screen_reader = screen_reader
        self.safety_guard = safety_guard or SafetyGuard()
        self.audit_log_path = Path(audit_log_path).expanduser() if audit_log_path else None

    def _send_checked(self, command: str) -> str:
        raw_resp = self.transport.send_command(command)
        ok, detail = protocol.parse_response(raw_resp)
        if not ok:
            raise TransportError(f"ESP32-S3 rejected {command!r}: {detail}")
        return detail

    def _write_audit(
        self,
        action: str,
        executed: bool,
        decision: SafetyDecision,
        commands: List[str],
        snapshot: Optional[ScreenSnapshot] = None,
    ) -> None:
        if self.audit_log_path is None:
            return
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "executed": executed,
            "decision": {
                "level": decision.level.value,
                "rule_id": decision.rule_id,
                "reason": decision.reason,
                "matched_text": decision.matched_text,
            },
            "commands": commands,
            "screen_fingerprint": snapshot.fingerprint if snapshot else "",
            "app_name": snapshot.app_name if snapshot else "",
        }
        with self.audit_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def emergency_stop(self) -> str:
        """Immediately tell ESP32-S3 to release all mouse buttons."""
        return self._send_checked(protocol.cmd_stop())

    def ping(self) -> str:
        """Verify serial and BLE connection status."""
        return self._send_checked(protocol.cmd_ping())

    def home(self) -> str:
        """Push the iOS AssistiveTouch pointer back to top-left (0, 0)."""
        return self._send_checked(protocol.cmd_home())

    def _guard_before_act(
        self,
        action_label: str,
        raise_on_stop: bool = True,
    ) -> tuple[Optional[ScreenSnapshot], SafetyDecision]:
        if self.screen_reader is None:
            kill = self.safety_guard.check_kill_switch()
            if kill is not None:
                self.emergency_stop()
                self._write_audit(action_label, False, kill, [protocol.cmd_stop()])
                if raise_on_stop:
                    raise SafetyStopError(kill)
                return None, kill
            decision = SafetyDecision(
                level=StopLevel.HARD_STOP,
                rule_id="missing_screen_reader",
                reason="No screen_reader attached; blind actions are disabled by default",
            )
            self.emergency_stop()
            self._write_audit(action_label, False, decision, [protocol.cmd_stop()])
            if raise_on_stop:
                raise SafetyStopError(decision)
            return None, decision

        snapshot = self.screen_reader.capture()
        decision = self.safety_guard.evaluate(snapshot, planned_action=action_label)
        if not decision.allowed:
            self.emergency_stop()
            self._write_audit(action_label, False, decision, [protocol.cmd_stop()], snapshot)
            if raise_on_stop:
                raise SafetyStopError(decision)
            return snapshot, decision

        return snapshot, decision

    def tap(self, x: int, y: int, button: str = "L", raise_on_stop: bool = True) -> ActionResult:
        """Observe screen, verify safety rules, move to (x, y), and click."""
        action_label = f"tap({x},{y},{button})"
        dx, dy = self.calibration.point_to_hid_from_origin(x, y)

        snapshot, decision = self._guard_before_act(action_label, raise_on_stop=raise_on_stop)
        if not decision.allowed:
            return ActionResult(
                action=action_label,
                executed=False,
                decision=decision,
                commands_sent=[protocol.cmd_stop()],
                snapshot_fingerprint=snapshot.fingerprint if snapshot else "",
            )

        sent: List[str] = []
        if self.calibration.home_before_tap:
            c_home = protocol.cmd_home()
            self._send_checked(c_home)
            sent.append(c_home)

        for step_x, step_y in protocol.chunk_delta(dx, dy):
            c_move = protocol.cmd_move(step_x, step_y)
            self._send_checked(c_move)
            sent.append(c_move)

        c_click = protocol.cmd_click(button)
        self._send_checked(c_click)
        sent.append(c_click)

        self.safety_guard.record_step()
        self._write_audit(action_label, True, decision, sent, snapshot)
        return ActionResult(
            action=action_label,
            executed=True,
            decision=decision,
            commands_sent=sent,
            snapshot_fingerprint=snapshot.fingerprint if snapshot else "",
        )

    def swipe(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        steps: int = 18,
        delay_ms: int = 12,
        raise_on_stop: bool = True,
    ) -> ActionResult:
        """Observe screen, verify safety rules, move to (x1, y1), and swipe to (x2, y2)."""
        action_label = f"swipe({x1},{y1}->{x2},{y2})"
        start_dx, start_dy = self.calibration.point_to_hid_from_origin(x1, y1)
        self.calibration.validate_point(x2, y2)
        swipe_dx, swipe_dy = self.calibration.delta_to_hid(x2 - x1, y2 - y1)

        snapshot, decision = self._guard_before_act(action_label, raise_on_stop=raise_on_stop)
        if not decision.allowed:
            return ActionResult(
                action=action_label,
                executed=False,
                decision=decision,
                commands_sent=[protocol.cmd_stop()],
                snapshot_fingerprint=snapshot.fingerprint if snapshot else "",
            )

        sent: List[str] = []
        c_home = protocol.cmd_home()
        self._send_checked(c_home)
        sent.append(c_home)

        for step_x, step_y in protocol.chunk_delta(start_dx, start_dy):
            c_move = protocol.cmd_move(step_x, step_y)
            self._send_checked(c_move)
            sent.append(c_move)

        c_swipe = protocol.cmd_swipe(swipe_dx, swipe_dy, steps=steps, delay_ms=delay_ms)
        self._send_checked(c_swipe)
        sent.append(c_swipe)

        self.safety_guard.record_step()
        self._write_audit(action_label, True, decision, sent, snapshot)
        return ActionResult(
            action=action_label,
            executed=True,
            decision=decision,
            commands_sent=sent,
            snapshot_fingerprint=snapshot.fingerprint if snapshot else "",
        )

    def scroll(self, delta: int, raise_on_stop: bool = True) -> ActionResult:
        """Observe screen, verify safety rules, and send a BLE wheel scroll."""
        action_label = f"scroll({delta})"
        c_scroll = protocol.cmd_scroll(delta)

        snapshot, decision = self._guard_before_act(action_label, raise_on_stop=raise_on_stop)
        if not decision.allowed:
            return ActionResult(
                action=action_label,
                executed=False,
                decision=decision,
                commands_sent=[protocol.cmd_stop()],
                snapshot_fingerprint=snapshot.fingerprint if snapshot else "",
            )

        self._send_checked(c_scroll)
        self.safety_guard.record_step()
        self._write_audit(action_label, True, decision, [c_scroll], snapshot)
        return ActionResult(
            action=action_label,
            executed=True,
            decision=decision,
            commands_sent=[c_scroll],
            snapshot_fingerprint=snapshot.fingerprint if snapshot else "",
        )

    def close(self) -> None:
        self.transport.close()
