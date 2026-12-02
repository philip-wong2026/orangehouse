# 硬件搭建与坐标校准指南

本文记录把旧 iPhone 和 ESP32-S3 小板搭成专用受控手机的完整硬件步骤。所有路径均使用 `~/your-space` 作为示例目录。

## 1. 物料清单

| 物品 | 说明 | 参考预算 |
|---|---|---|
| 旧 iPhone | iOS 15 及以上，屏幕触控正常即可，电池老化可插电常亮 | 闲置旧机 |
| ESP32-S3 开发板 | 带原生 USB 和低功耗蓝牙（如 ESP32-S3-DevKitC-1、XIAO ESP32S3） | 20 至 50 元 |
| USB 数据线 | 必须带数据通信功能，纯充电线无法识别串口 | 10 元 |
| 手机支架与充电线 | 保持手机固定供电、避免休眠黑屏 | 20 元 |

## 2. 烧录 ESP32-S3 蓝牙鼠标固件

固件源码位于 `firmware/esp32s3_ble_mouse/`。可以用 PlatformIO 或 Arduino IDE 烧录。

### 方式 A：PlatformIO

1. 用 USB 数据线把 ESP32-S3 接到电脑。
2. 进入固件目录并编译上传：

```bash
cd firmware/esp32s3_ble_mouse
pio run -t upload
```

3. 烧录完成后，记下电脑上出现的串口名（macOS 通常为 `/dev/cu.usbmodem*`，Linux 通常为 `/dev/ttyACM0`）。

### 方式 B：Arduino IDE

1. 在开发板管理器安装 `esp32`（Espressif Systems）支持包。
2. 安装库 `ESP32 BLE Mouse`。
3. 打开 `firmware/esp32s3_ble_mouse/esp32s3_ble_mouse.ino`，开发板选 `ESP32S3 Dev Module`，确认开启 `USB CDC On Boot`，点击上传。

## 3. 串口协议核对

固件启动后以 `115200` 波特率监听串口，每条指令以换行符 `\n` 结尾。可用串口监视器或命令行验证：

```bash
python3 -m tools.esp32_phone.cli --port /dev/cu.usbmodem101 ping
```

未配对蓝牙时返回 `OK PONG BLE=DISCONNECTED`，配对成功后返回 `OK PONG BLE=CONNECTED`。

常用指令一览：

- `PING`：查询串口与蓝牙连接状态
- `STOP`：立刻松开所有鼠标按键
- `HOME`：连续向左上角推送，将光标归位到 `(0, 0)`
- `MOVE <dx> <dy>`：按相对位移移动光标，固件内部自动拆分到 `[-127, 127]`
- `CLICK L` / `CLICK R`：单击左键或右键
- `SWIPE <dx> <dy> <steps> <delay_ms>`：按住左键分段拖动，完成后松开

## 4. 旧 iPhone 蓝牙配对与辅助触控设置

在旧 iPhone 上按顺序完成以下设置，避免指针漂移或锁屏打断操作：

1. **开启辅助触控**：打开 `设置 -> 辅助功能 -> 触控 -> 辅助触控`，打开开关。
2. **连接蓝牙鼠标**：打开 `设置 -> 蓝牙`，找到并配对 `ESP32S3-TouchMouse`。连接后屏幕会出现圆形鼠标光标。
3. **固定指针速度**：进入 `设置 -> 辅助功能 -> 触控 -> 辅助触控 -> 跟踪灵敏度`，调到偏低且固定的位置（例如大约 25% 处），以后不要再动。
4. **关闭自动隐藏光标干扰**：在辅助触控设置里，把 `光标样式` 设为高对比度，便于校准时肉眼核对落点。
5. **关闭自动锁定**：进入 `设置 -> 显示与亮度 -> 自动锁定`，设为 `永不`，并长期插电。

## 5. 搭建读屏链路

电脑端需要能随时拿到旧 iPhone 当前画面的文字。常见有两种纯本地读屏方式：

- **有线投屏截屏**：旧 iPhone 用数据线连到 Mac，打开 QuickTime Player 选 `新建影片录制` 并把画面源切成这台 iPhone，窗口固定在屏幕一角，再配置 `CommandScreenReader` 用 `screencapture -x -R <区域> {image}` 截屏。
- **USB 直接截屏**：安装 `libimobiledevice` 后，用 `idevicescreenshot {image}` 直接拉取手机截图，不占电脑桌面窗口。

截到图片后，接入本地 OCR 工具（例如 `tesseract {image} stdout -l chi_sim+eng` 或 macOS Vision 命令行封装）即可生成纯文本快照，交给 `SafetyGuard` 检查。

## 6. 坐标校准步骤

因为蓝牙鼠标发送的是相对位移，每次换手机型号或改动灵敏度后，都需要做一次校准：

1. 查出旧 iPhone 的逻辑点分辨率（例如 iPhone 12 mini 为 `375 x 812`，iPhone 14 为 `390 x 844`）。
2. 生成初始校准文件：

```bash
python3 -m tools.esp32_phone.cli calibrate \
  --output ~/your-space/phone-agent/calibration.json \
  --device spare-iphone \
  --width 375 --height 812 \
  --scale-x 0.92 --scale-y 0.92
```

3. 打开一个无风险的纯展示页面（例如系统天气或空白备忘录），先执行一次 `home` 让光标回到左上角，再用 `tap` 指向屏幕中心 `(188, 406)`。
4. 观察光标实际落点：
   - 落点偏左，按比例调大 `hid_units_per_pt_x`；偏右则调小。
   - 落点偏上，按比例调大 `hid_units_per_pt_y`；偏下则调小。
5. 重复微调两次，直到屏幕中心和右下角测试点误差都在 5 逻辑点以内，保存配置即可投入使用。
