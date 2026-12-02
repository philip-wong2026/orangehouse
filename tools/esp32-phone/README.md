# Dedicated Spare iPhone Controller (ESP32-S3 + Screen Reading)

中文说明见 [README.zh-CN.md](README.zh-CN.md)。

This project turns a retired iPhone and an ESP32-S3 development board into a dedicated phone controller driven from a computer over USB. The ESP32-S3 pairs with the iPhone as a Bluetooth Low Energy (BLE) HID mouse. On the host side, a Python controller reads the phone screen before every tap or swipe and stops whenever a safety rule triggers.

## Why Use Hardware Instead of Jailbreaking

iOS blocks standard apps from sending touch events to other apps. Jailbreaking breaks system updates and creates security risks. Pairing an ESP32-S3 board as a standard Bluetooth mouse works on stock iOS through built-in AssistiveTouch, requires no developer certificate, and leaves the phone unmodified.

## How the System Works

Every automated action runs in four stages:

1. **Observe**: Capture the iPhone screen through QuickTime, iPhone Mirroring, or `idevicescreenshot`, then extract text with local OCR.
2. **Check safety**: Pass the current app label and screen text to `SafetyGuard`. If any hard-stop rule, human-confirmation rule, kill-switch file, or frozen-screen limit matches, the controller sends `STOP` to the ESP32-S3 and aborts.
3. **Act**: Reset the iOS pointer to the top-left corner (`HOME`), move by calibrated HID deltas split into `[-127, 127]` chunks, and perform the tap, swipe, or scroll.
4. **Log**: Append the decision, commands sent, and screen fingerprint to a local JSONL audit file.

## Repository Layout

```text
.
├── README.md
├── README.zh-CN.md
├── config/
│   ├── calibration.example.json
│   └── safety_rules.example.json
├── docs/
│   ├── hardware-setup.md
│   └── safety-rules.md
├── firmware/
│   └── esp32s3_ble_mouse/
│       ├── esp32s3_ble_mouse.ino
│       └── platformio.ini
├── tests/
│   ├── test_calibration.py
│   ├── test_controller.py
│   ├── test_protocol.py
│   └── test_safety.py
└── tools/
    └── esp32_phone/
        ├── calibration.py
        ├── cli.py
        ├── controller.py
        ├── protocol.py
        ├── safety.py
        ├── screen_reader.py
        └── transport.py
```

## Hardware Requirements

- One spare iPhone running iOS 15 or newer (do not use your daily personal phone)
- One ESP32-S3 board with USB-C (for example, ESP32-S3-DevKitC-1 or Seeed XIAO ESP32S3)
- One USB data cable connecting the ESP32-S3 to your host computer
- One phone stand plus a USB cable to the computer if you read the screen over QuickTime or `idevicescreenshot`

Full flashing, iOS AssistiveTouch setup, and pointer calibration instructions are in [docs/hardware-setup.md](docs/hardware-setup.md).

## Quick Start (Dry Run Without Hardware)

Run every command on this page from the `tools/esp32-phone` folder of the repository:

```bash
cd tools/esp32-phone
```

The core Python package uses the Python 3 standard library. You can verify the controller and safety stop engine before buying or flashing hardware.

1. Run the test suite:

```bash
python3 -m unittest discover -s tests -v
```

2. Ping the mock bridge:

```bash
python3 -m tools.esp32_phone.cli --dry-run ping
```

3. Test the safety stop rules against sample screen text:

```bash
mkdir -p ~/your-space/phone-agent
printf "Weather Today\n22C Clear\n" > ~/your-space/phone-agent/safe.txt
python3 -m tools.esp32_phone.cli check-screen --text-file ~/your-space/phone-agent/safe.txt
```

4. Try a payment screen sample to verify the hard stop (returns exit code `2`):

```bash
printf "Order Summary\nConfirm Payment 29.00\n" > ~/your-space/phone-agent/pay.txt
python3 -m tools.esp32_phone.cli check-screen --text-file ~/your-space/phone-agent/pay.txt
```

5. Run a calibrated tap in dry-run mode:

```bash
python3 -m tools.esp32_phone.cli --dry-run \
  --calibration config/calibration.example.json \
  --policy config/safety_rules.example.json \
  --audit-log ~/your-space/phone-agent/audit.jsonl \
  tap --x 180 --y 320 --text-file ~/your-space/phone-agent/safe.txt
```

## Running With a Real ESP32-S3 Board

Install `pyserial` on the host machine when ready to connect over USB:

```bash
pip install pyserial
```

Flash `firmware/esp32s3_ble_mouse/` with PlatformIO or Arduino IDE, pair the iPhone to `ESP32S3-TouchMouse` in iOS Bluetooth settings, turn on AssistiveTouch, and pass the USB serial port:

```bash
python3 -m tools.esp32_phone.cli --port /dev/cu.usbmodem101 ping
```

## Safety Stop Rules Summary

The controller refuses blind clicks by default. Every action checks:

- **Emergency kill-switch file**: Creating `~/your-space/phone-agent/STOP` halts all actions immediately.
- **Hard-stop keywords**: Payment, checkout, verification codes, passcodes, Face ID, Touch ID, account deletion, and factory reset prompts trigger `HARD_STOP` and send `STOP` to the ESP32-S3.
- **Human confirmation pauses**: Outbound messages, publishing actions, form submissions, and privacy permission dialogs trigger `PAUSE_FOR_HUMAN`.
- **Blocked apps**: Apps such as Wallet, Passwords, and Banking are blocked by app label.
- **Runaway protection**: Exceeding `max_steps_per_session` or seeing identical screen text for `max_stagnant_screens` consecutive checks stops the session.

See [docs/safety-rules.md](docs/safety-rules.md) for dedicated-device isolation rules and customization details.

## Limitations

- iOS AssistiveTouch uses relative pointer movement, so pointer speed must stay fixed after calibration.
- Screen reading depends on the quality of your capture source and local OCR tool; dark screens or blurred captures cause the guard to stop by design.
- This repository focuses on hardware wiring, firmware, safe motion control, and stop rules. Task-specific planners stay outside this package.
