"""Unit tests for ESP32-S3 serial protocol encoding and validation."""

import unittest

from tools.esp32_phone import protocol
from tools.esp32_phone.protocol import ProtocolError, chunk_delta


class TestProtocol(unittest.TestCase):
    def test_chunk_delta_splits_large_moves_into_hid_bounds(self):
        steps = chunk_delta(300, -140)
        self.assertEqual(steps, [(127, -127), (127, -13), (46, 0)])
        self.assertEqual(sum(x for x, _ in steps), 300)
        self.assertEqual(sum(y for _, y in steps), -140)
        for sx, sy in steps:
            self.assertLessEqual(abs(sx), 127)
            self.assertLessEqual(abs(sy), 127)

    def test_chunk_delta_zero_returns_empty(self):
        self.assertEqual(chunk_delta(0, 0), [])

    def test_command_builders(self):
        self.assertEqual(protocol.cmd_ping(), "PING")
        self.assertEqual(protocol.cmd_stop(), "STOP")
        self.assertEqual(protocol.cmd_home(), "HOME")
        self.assertEqual(protocol.cmd_move(10, -25), "MOVE 10 -25")
        self.assertEqual(protocol.cmd_click("l"), "CLICK L")
        self.assertEqual(protocol.cmd_click("R"), "CLICK R")
        self.assertEqual(protocol.cmd_double_click(), "DOUBLE_CLICK")
        self.assertEqual(protocol.cmd_press("L"), "PRESS L")
        self.assertEqual(protocol.cmd_release("ALL"), "RELEASE ALL")
        self.assertEqual(protocol.cmd_scroll(-5), "SCROLL -5")
        self.assertEqual(protocol.cmd_swipe(0, -300, steps=20, delay_ms=10), "SWIPE 0 -300 20 10")

    def test_invalid_inputs_raise_protocol_error(self):
        with self.assertRaises(ProtocolError):
            protocol.cmd_click("M")
        with self.assertRaises(ProtocolError):
            protocol.cmd_scroll(128)
        with self.assertRaises(ProtocolError):
            protocol.cmd_move(True, 0)  # type: ignore[arg-type]
        with self.assertRaises(ProtocolError):
            protocol.cmd_swipe(0, -100, steps=0)
        with self.assertRaises(ProtocolError):
            protocol.cmd_swipe(0, -100, delay_ms=2)

    def test_parse_response(self):
        self.assertEqual(protocol.parse_response("OK PONG BLE=CONNECTED\n"), (True, "PONG BLE=CONNECTED"))
        self.assertEqual(protocol.parse_response("ERR NOT_CONNECTED"), (False, "NOT_CONNECTED"))
        with self.assertRaises(ProtocolError):
            protocol.parse_response("   ")
        with self.assertRaises(ProtocolError):
            protocol.parse_response("GARBAGE")


if __name__ == "__main__":
    unittest.main()
