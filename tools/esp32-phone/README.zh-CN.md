# 专用手机控制教程（旧 iPhone + ESP32-S3 蓝牙鼠标 + 读屏与安全停手）

English documentation: [README.md](README.md).

这套工具把闲置的旧 iPhone 和一块 ESP32-S3 开发板做成电脑可控的专用手机。ESP32-S3 通过 USB 连电脑，通过低功耗蓝牙（BLE）模拟鼠标连手机，配合 iOS 自带的辅助触控（AssistiveTouch）完成点击和滑动。电脑端脚本在每次操作前先读屏，命中安全停手规则就立刻中止并松开按键。

## 为什么选外接硬件

iOS 不允许普通应用替用户点别的软件，越狱又会影响系统更新和稳定性。用 ESP32-S3 伪装成标准蓝牙鼠标，走的是系统原生辅助功能，不需要越狱，不需要开发者签名，旧手机恢复出厂设置后直接能用。

## 工作流程

每次动作按四步执行：

1. **读屏**：用 QuickTime、iPhone 镜像或 `idevicescreenshot` 截取画面，再调用本地文字识别（OCR）拿到当前屏幕文字。
2. **安全检查**：把当前应用名和屏幕文字交给 `SafetyGuard`。命中硬停词、人工确认词、急停文件、黑名单应用或连续卡屏时，控制器立刻给 ESP32-S3 发送 `STOP` 并退出动作。
3. **发指令**：先把光标归位到屏幕左上角（`HOME`），再把目标位移拆成不超过 `[-127, 127]` 的蓝牙鼠标步长发给小板，完成点击、滑动或滚轮操作。
4. **留记录**：把每次判定结果、发出的串口指令和屏幕指纹追加写进本地 JSONL 日志，方便事后核对。

## 目录结构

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

## 硬件准备

- 一台闲置的旧 iPhone，系统建议 iOS 15 及以上（不要用平时装满个人资料的主力机）
- 一块带 USB-C 接口的 ESP32-S3 开发板（常见型号如 ESP32-S3-DevKitC-1 或 XIAO ESP32S3）
- 一根支持数据传输的 USB 线，用于连接电脑和 ESP32-S3
- 一个手机支架和一根数据线（如果通过电脑有线投屏读屏）

烧录固件、手机蓝牙配对、开启辅助触控和校准坐标的步骤见 [docs/hardware-setup.md](docs/hardware-setup.md)。

## 无硬件预演（本地先跑通）

本页命令都在仓库的 `tools/esp32-phone` 目录里运行：

```bash
cd tools/esp32-phone
```

核心 Python 代码只依赖标准库，手头还没买小板时可以先跑通测试和安全检查。

1. 跑单元测试：

```bash
python3 -m unittest discover -s tests -v
```

2. 测试模拟串口连通性：

```bash
python3 -m tools.esp32_phone.cli --dry-run ping
```

3. 用普通页面文字测试安全放行（退出码 `0`）：

```bash
mkdir -p ~/your-space/phone-agent
printf "今日天气\n晴 22度\n" > ~/your-space/phone-agent/safe.txt
python3 -m tools.esp32_phone.cli check-screen --text-file ~/your-space/phone-agent/safe.txt
```

4. 用付款页面文字测试硬停拦截（退出码 `2`）：

```bash
printf "商品结算\n确认支付 29.00元\n" > ~/your-space/phone-agent/pay.txt
python3 -m tools.esp32_phone.cli check-screen --text-file ~/your-space/phone-agent/pay.txt
```

5. 预演一次带安全检查的点击并写审计日志：

```bash
python3 -m tools.esp32_phone.cli --dry-run \
  --calibration config/calibration.example.json \
  --policy config/safety_rules.example.json \
  --audit-log ~/your-space/phone-agent/audit.jsonl \
  tap --x 180 --y 320 --text-file ~/your-space/phone-agent/safe.txt
```

## 接上真实 ESP32-S3 小板

接入真机串口前，在电脑上安装 `pyserial`：

```bash
pip install pyserial
```

用 PlatformIO 或 Arduino IDE 把 `firmware/esp32s3_ble_mouse/` 烧进 ESP32-S3，在旧 iPhone 蓝牙设置里配对 `ESP32S3-TouchMouse`，打开辅助触控，然后指定串口号检查连接：

```bash
python3 -m tools.esp32_phone.cli --port /dev/cu.usbmodem101 ping
```

## 安全停手规则概要

控制器默认禁止盲点，没有读到有效屏幕内容时直接拒动。每步操作前会检查以下五类规则：

- **本地急停文件**：只要目录里出现 `~/your-space/phone-agent/STOP`，程序立刻停手。
- **硬停关键词**：屏幕出现付款、转账、验证码、密码、面容支付、永久删除、恢复出厂等字样时，返回 `HARD_STOP` 并发送 `STOP` 给小板。
- **人工确认暂停**：屏幕出现确认发送、立即发布、提交订单、拨打电话或通讯录照片权限弹窗时，返回 `PAUSE_FOR_HUMAN`，交给人来点。
- **禁止应用名单**：前台处于钱包、密码、手机银行等应用时直接拦截。
- **防跑飞限制**：单次会话步数达到上限，或连续多次截屏文字完全相同（卡屏、黑屏），自动停机。

专用手机的账号隔离原则和规则自定义写法见 [docs/safety-rules.md](docs/safety-rules.md)。

## 使用边界

- iOS 蓝牙鼠标采用相对位移，校准完成后不要再改系统里的指针跟踪速度。
- 读屏结果依赖截屏清晰度和本地 OCR 识别率，黑屏或识别为空时程序会主动停手。
- 本仓库只提供硬件固件、坐标校准、读屏接口与安全停手控制器，不包含具体业务自动化脚本。
