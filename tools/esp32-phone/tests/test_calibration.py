"""Unit tests for screen-to-HID calibration profiles."""

import tempfile
import unittest
from pathlib import Path

from tools.esp32_phone.calibration import CalibrationError, CalibrationProfile


class TestCalibration(unittest.TestCase):
    def test_point_to_hid_conversion(self):
        profile = CalibrationProfile(
            device_label="spare-iphone",
            screen_width=375,
            screen_height=812,
            hid_units_per_pt_x=0.92,
            hid_units_per_pt_y=0.92,
            origin_offset_x=2,
            origin_offset_y=-1,
        )
        self.assertEqual(profile.point_to_hid_from_origin(100, 200), (94, 183))
        self.assertEqual(profile.delta_to_hid(-50, 100), (-46, 92))

    def test_out_of_bounds_point_raises(self):
        profile = CalibrationProfile(screen_width=375, screen_height=812)
        with self.assertRaises(CalibrationError):
            profile.point_to_hid_from_origin(-1, 10)
        with self.assertRaises(CalibrationError):
            profile.point_to_hid_from_origin(376, 10)
        with self.assertRaises(CalibrationError):
            profile.point_to_hid_from_origin(10, 900)

    def test_invalid_profile_parameters_raise(self):
        with self.assertRaises(CalibrationError):
            CalibrationProfile(screen_width=0, screen_height=812)
        with self.assertRaises(CalibrationError):
            CalibrationProfile(hid_units_per_pt_x=0.0)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cal.json"
            original = CalibrationProfile(
                device_label="demo-phone",
                screen_width=390,
                screen_height=844,
                hid_units_per_pt_x=0.95,
                hid_units_per_pt_y=0.94,
                home_before_tap=True,
            )
            original.save(path)
            loaded = CalibrationProfile.load(path)
            self.assertEqual(loaded, original)

    def test_load_example_config_file(self):
        example = Path(__file__).resolve().parent.parent / "config" / "calibration.example.json"
        profile = CalibrationProfile.load(example)
        self.assertEqual(profile.screen_width, 375)
        self.assertEqual(profile.screen_height, 812)


if __name__ == "__main__":
    unittest.main()
