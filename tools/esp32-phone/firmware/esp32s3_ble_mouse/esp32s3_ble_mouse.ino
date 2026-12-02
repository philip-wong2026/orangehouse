/*
 * ESP32-S3 BLE HID Mouse Bridge for Dedicated iPhone Control
 *
 * Receives newline-delimited ASCII commands over USB CDC Serial and translates
 * them into Bluetooth Low Energy (BLE) HID mouse reports paired with iOS
 * AssistiveTouch.
 *
 * Protocol (115200 baud, LF-terminated):
 *   PING
 *   STOP
 *   HOME
 *   MOVE <dx> <dy>
 *   CLICK [L|R]
 *   DOUBLE_CLICK
 *   PRESS [L|R]
 *   RELEASE [L|R|ALL]
 *   SCROLL <delta>
 *   SWIPE <dx> <dy> <steps> <delay_ms>
 *
 * Safety notes:
 *   - Every individual BLE HID delta is clamped to [-127, 127].
 *   - STOP immediately releases all mouse buttons and aborts pending motion.
 *   - If BLE is disconnected, motion commands return ERR NOT_CONNECTED.
 */

#include <Arduino.h>
#include <BleMouse.h>

static const char* kDeviceName = "ESP32S3-TouchMouse";
static const char* kManufacturer = "OpenPhoneBridge";
static const int kMaxHidDelta = 127;
static const int kMaxSwipeSteps = 120;
static const int kMaxStepDelayMs = 200;
static const int kHomeSweepSteps = 12;

BleMouse bleMouse(kDeviceName, kManufacturer, 100);
String g_lineBuffer;

static int clampInt(int value, int minVal, int maxVal) {
  if (value < minVal) return minVal;
  if (value > maxVal) return maxVal;
  return value;
}

static uint8_t parseButton(const String& token) {
  if (token == "R" || token == "RIGHT") {
    return MOUSE_RIGHT;
  }
  return MOUSE_LEFT;
}

static void releaseAllButtons() {
  if (bleMouse.isConnected()) {
    bleMouse.release(MOUSE_LEFT);
    bleMouse.release(MOUSE_RIGHT);
    bleMouse.release(MOUSE_MIDDLE);
  }
}

static void moveChunked(int totalDx, int totalDy) {
  int remX = totalDx;
  int remY = totalDy;
  while (remX != 0 || remY != 0) {
    int stepX = clampInt(remX, -kMaxHidDelta, kMaxHidDelta);
    int stepY = clampInt(remY, -kMaxHidDelta, kMaxHidDelta);
    bleMouse.move(static_cast<signed char>(stepX), static_cast<signed char>(stepY), 0);
    remX -= stepX;
    remY -= stepY;
    delay(8);
  }
}

static void moveHomeOrigin() {
  // Push pointer firmly to top-left (0, 0) regardless of starting coordinate.
  for (int i = 0; i < kHomeSweepSteps; ++i) {
    bleMouse.move(-kMaxHidDelta, -kMaxHidDelta, 0);
    delay(6);
  }
}

static void handleCommand(String line) {
  line.trim();
  if (line.length() == 0) {
    return;
  }

  // Split up to 5 space-separated tokens.
  String tokens[5];
  int tokenCount = 0;
  int start = 0;
  while (tokenCount < 5 && start < static_cast<int>(line.length())) {
    int spaceIdx = line.indexOf(' ', start);
    if (spaceIdx == -1) {
      tokens[tokenCount++] = line.substring(start);
      break;
    }
    if (spaceIdx > start) {
      tokens[tokenCount++] = line.substring(start, spaceIdx);
    }
    start = spaceIdx + 1;
  }

  String cmd = tokens[0];
  cmd.toUpperCase();

  if (cmd == "PING") {
    Serial.print("OK PONG BLE=");
    Serial.println(bleMouse.isConnected() ? "CONNECTED" : "DISCONNECTED");
    return;
  }

  if (cmd == "STOP") {
    releaseAllButtons();
    Serial.println("OK STOPPED");
    return;
  }

  if (!bleMouse.isConnected()) {
    Serial.println("ERR NOT_CONNECTED");
    return;
  }

  if (cmd == "HOME") {
    releaseAllButtons();
    moveHomeOrigin();
    Serial.println("OK HOME");
    return;
  }

  if (cmd == "MOVE" && tokenCount >= 3) {
    int dx = tokens[1].toInt();
    int dy = tokens[2].toInt();
    moveChunked(dx, dy);
    Serial.println("OK MOVE");
    return;
  }

  if (cmd == "CLICK") {
    uint8_t btn = (tokenCount >= 2) ? parseButton(tokens[1]) : MOUSE_LEFT;
    bleMouse.click(btn);
    Serial.println("OK CLICK");
    return;
  }

  if (cmd == "DOUBLE_CLICK") {
    bleMouse.click(MOUSE_LEFT);
    delay(70);
    bleMouse.click(MOUSE_LEFT);
    Serial.println("OK DOUBLE_CLICK");
    return;
  }

  if (cmd == "PRESS") {
    uint8_t btn = (tokenCount >= 2) ? parseButton(tokens[1]) : MOUSE_LEFT;
    bleMouse.press(btn);
    Serial.println("OK PRESS");
    return;
  }

  if (cmd == "RELEASE") {
    if (tokenCount < 2 || tokens[1] == "ALL") {
      releaseAllButtons();
    } else {
      bleMouse.release(parseButton(tokens[1]));
    }
    Serial.println("OK RELEASE");
    return;
  }

  if (cmd == "SCROLL" && tokenCount >= 2) {
    int delta = clampInt(tokens[1].toInt(), -kMaxHidDelta, kMaxHidDelta);
    bleMouse.move(0, 0, static_cast<signed char>(delta));
    Serial.println("OK SCROLL");
    return;
  }

  if (cmd == "SWIPE" && tokenCount >= 5) {
    int dx = tokens[1].toInt();
    int dy = tokens[2].toInt();
    int steps = clampInt(tokens[3].toInt(), 1, kMaxSwipeSteps);
    int stepDelay = clampInt(tokens[4].toInt(), 5, kMaxStepDelayMs);

    bleMouse.press(MOUSE_LEFT);
    delay(30);
    int movedX = 0;
    int movedY = 0;
    for (int i = 1; i <= steps; ++i) {
      int targetX = (dx * i) / steps;
      int targetY = (dy * i) / steps;
      int segX = targetX - movedX;
      int segY = targetY - movedY;
      moveChunked(segX, segY);
      movedX = targetX;
      movedY = targetY;
      delay(stepDelay);
    }
    bleMouse.release(MOUSE_LEFT);
    Serial.println("OK SWIPE");
    return;
  }

  Serial.println("ERR UNKNOWN_CMD");
}

void setup() {
  Serial.begin(115200);
  g_lineBuffer.reserve(128);
  bleMouse.begin();
}

void loop() {
  while (Serial.available() > 0) {
    char c = static_cast<char>(Serial.read());
    if (c == '\r') {
      continue;
    }
    if (c == '\n') {
      handleCommand(g_lineBuffer);
      g_lineBuffer = "";
    } else if (g_lineBuffer.length() < 120) {
      g_lineBuffer += c;
    }
  }
  delay(2);
}
