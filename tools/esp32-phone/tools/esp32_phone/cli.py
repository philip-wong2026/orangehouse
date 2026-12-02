"""Command-line entrypoint for the ESP32-S3 dedicated iPhone controller."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional, Sequence

from .calibration import CalibrationProfile
from .controller import PhoneController, SafetyStopError
from .safety import SafetyGuard, SafetyPolicy, StopLevel
from .screen_reader import TextFileScreenReader
from .transport import MockTransport, PySerialTransport, SerialTransport


def _build_transport(port: Optional[str], baud: int, dry_run: bool) -> SerialTransport:
    if dry_run or not port:
        return MockTransport(ble_connected=True)
    return PySerialTransport(port=port, baudrate=baud)


def _load_calibration(path: Optional[str]) -> CalibrationProfile:
    if path:
        return CalibrationProfile.load(path)
    return CalibrationProfile()


def _load_policy(path: Optional[str]) -> SafetyPolicy:
    if path:
        return SafetyPolicy.load(path)
    return SafetyPolicy()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="esp32-phone",
        description="Control a dedicated spare iPhone via ESP32-S3 BLE mouse with safety stop rules.",
    )
    parser.add_argument("--port", help="USB serial port (e.g. /dev/cu.usbmodem101)")
    parser.add_argument("--baud", type=int, default=115200, help="Serial baud rate (default: 115200)")
    parser.add_argument("--dry-run", action="store_true", help="Use mock transport without hardware")
    parser.add_argument("--calibration", help="Path to calibration JSON file")
    parser.add_argument("--policy", help="Path to safety rules JSON file")
    parser.add_argument("--audit-log", help="Path to append JSONL audit records")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ping", help="Check ESP32-S3 serial and BLE connection status")
    sub.add_parser("home", help="Reset iOS pointer to top-left corner (0, 0)")
    sub.add_parser("stop", help="Send immediate STOP to release all mouse buttons")

    p_check = sub.add_parser("check-screen", help="Run safety stop rules on an OCR text file")
    p_check.add_argument("--text-file", required=True, help="UTF-8 file containing OCR screen text")
    p_check.add_argument("--app", default="", help="Optional foreground app label")

    p_tap = sub.add_parser("tap", help="Verify screen safety and tap at logical point (x, y)")
    p_tap.add_argument("--x", type=int, required=True)
    p_tap.add_argument("--y", type=int, required=True)
    p_tap.add_argument("--text-file", required=True, help="Current OCR text file for safety check")
    p_tap.add_argument("--app", default="", help="Optional foreground app label")

    p_swipe = sub.add_parser("swipe", help="Verify screen safety and swipe from (x1, y1) to (x2, y2)")
    p_swipe.add_argument("--x1", type=int, required=True)
    p_swipe.add_argument("--y1", type=int, required=True)
    p_swipe.add_argument("--x2", type=int, required=True)
    p_swipe.add_argument("--y2", type=int, required=True)
    p_swipe.add_argument("--steps", type=int, default=18)
    p_swipe.add_argument("--delay-ms", type=int, default=12)
    p_swipe.add_argument("--text-file", required=True, help="Current OCR text file for safety check")
    p_swipe.add_argument("--app", default="", help="Optional foreground app label")

    p_cal = sub.add_parser("calibrate", help="Write a calibration profile JSON file")
    p_cal.add_argument("--output", required=True, help="Destination JSON path")
    p_cal.add_argument("--device", default="spare-iphone")
    p_cal.add_argument("--width", type=int, default=375)
    p_cal.add_argument("--height", type=int, default=812)
    p_cal.add_argument("--scale-x", type=float, default=1.0)
    p_cal.add_argument("--scale-y", type=float, default=1.0)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "calibrate":
        profile = CalibrationProfile(
            device_label=args.device,
            screen_width=args.width,
            screen_height=args.height,
            hid_units_per_pt_x=args.scale_x,
            hid_units_per_pt_y=args.scale_y,
        )
        out_path = profile.save(args.output)
        print(json.dumps({"saved": str(out_path), "device": profile.device_label}, ensure_ascii=False))
        return 0

    if args.command == "check-screen":
        policy = _load_policy(args.policy)
        guard = SafetyGuard(policy)
        reader = TextFileScreenReader(args.text_file, app_name=args.app)
        snapshot = reader.capture()
        decision = guard.evaluate(snapshot, planned_action="check-screen", update_stagnation=False)
        payload = {
            "level": decision.level.value,
            "rule_id": decision.rule_id,
            "reason": decision.reason,
            "matched_text": decision.matched_text,
            "fingerprint": snapshot.fingerprint,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if decision.level == StopLevel.ALLOW else 2

    transport = _build_transport(args.port, args.baud, args.dry_run)
    calibration = _load_calibration(args.calibration)
    policy = _load_policy(args.policy)
    guard = SafetyGuard(policy)

    reader = None
    if getattr(args, "text_file", None):
        reader = TextFileScreenReader(args.text_file, app_name=getattr(args, "app", ""))

    controller = PhoneController(
        transport=transport,
        calibration=calibration,
        screen_reader=reader,
        safety_guard=guard,
        audit_log_path=args.audit_log,
    )

    try:
        if args.command == "ping":
            detail = controller.ping()
            print(json.dumps({"ok": True, "detail": detail}, ensure_ascii=False))
            return 0
        if args.command == "home":
            detail = controller.home()
            print(json.dumps({"ok": True, "detail": detail}, ensure_ascii=False))
            return 0
        if args.command == "stop":
            detail = controller.emergency_stop()
            print(json.dumps({"ok": True, "detail": detail}, ensure_ascii=False))
            return 0
        if args.command == "tap":
            res = controller.tap(args.x, args.y)
            print(
                json.dumps(
                    {
                        "ok": res.executed,
                        "action": res.action,
                        "commands": res.commands_sent,
                        "decision": res.decision.level.value,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == "swipe":
            res = controller.swipe(
                args.x1,
                args.y1,
                args.x2,
                args.y2,
                steps=args.steps,
                delay_ms=args.delay_ms,
            )
            print(
                json.dumps(
                    {
                        "ok": res.executed,
                        "action": res.action,
                        "commands": res.commands_sent,
                        "decision": res.decision.level.value,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
    except SafetyStopError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "level": exc.decision.level.value,
                    "rule_id": exc.decision.rule_id,
                    "reason": exc.decision.reason,
                    "matched_text": exc.decision.matched_text,
                },
                ensure_ascii=False,
            )
        )
        return 2
    finally:
        controller.close()

    return 1


if __name__ == "__main__":
    sys.exit(main())
