# 安全停手规则与专用手机隔离规范

让电脑通过蓝牙鼠标替人操作手机，最大的风险在于页面突然跳出付款、验证码、删除或对外发送弹窗，而脚本继续按旧坐标盲点。这套方案把硬件隔离和软件停手做成两道防线。

## 1. 专用手机四条物理隔离原则

软件规则之外，旧手机本身要做到资产隔离：

1. **单独注册测试账号**：不要登录个人主力 Apple 账号，不要同步 iCloud 照片、通讯录、备忘录和钥匙串。
2. **不绑支付方式**：不要安装手机银行，不要在 Apple 钱包或第三方应用里绑定银行卡、信用卡或免密支付。
3. **只装任务所需应用**：把无关应用和消息通知关掉，减少弹窗遮挡屏幕的概率。
4. **物理断电即停**：ESP32-S3 通过 USB 线连电脑，遇到任何异常直接拔掉 USB 线就能立刻切断输入。

## 2. 三级安全判定

`tools/esp32_phone/safety.py` 在每次点击、滑动或滚轮动作前，对当前屏幕快照输出三级结论之一：

| 级别 | 含义 | 控制器行为 |
|---|---|---|
| `ALLOW` | 未命中任何停手条件 | 正常发送移动与点击指令，步数加 1 |
| `PAUSE_FOR_HUMAN` | 命中对外发送或系统权限弹窗 | 立刻向小板发 `STOP`，不执行本次动作，等待人工接管 |
| `HARD_STOP` | 命中高危词、黑名单应用、急停文件、空屏或卡屏上限 | 立刻向小板发 `STOP`，中止会话并记录审计日志 |

## 3. 五类默认停手规则

默认策略定义在 `tools/esp32_phone/safety.py`，配置示例见 `config/safety_rules.example.json`：

1. **本地急停开关文件（`stop_flag_path`）**
   只要设定的路径（例如 `~/your-space/phone-agent/STOP`）存在，控制器在读屏之前就会直接硬停。平时想随时喊停，在终端执行：

   ```bash
   touch ~/your-space/phone-agent/STOP
   ```

   确认安全后删除该文件即可恢复运行。

2. **高危硬停词（`hard_stop_keywords`）**
   默认覆盖三类场景的中英文关键词：
   - 支付与下单：确认支付、立即付款、转账、Apple Pay、Confirm Payment、Place Order、Checkout
   - 身份验证：验证码、短信验证码、输入密码、锁屏密码、双重认证、Verification Code、Password、Face ID、Touch ID
   - 破坏性操作：永久删除、注销账号、恢复出厂、抹掉所有内容、Delete Account、Factory Reset

3. **人工确认暂停词（`pause_for_human_keywords`）**
   遇到对外发消息、公开发布、提交表单、拨打电话或系统权限授权弹窗（如访问通讯录、访问照片）时暂停，避免脚本替人对外发声或放开隐私权限。

4. **禁止应用名单（`blocked_apps`）**
   只要前台应用标签匹配钱包、密码、手机银行等名称，直接硬停。

5. **防盲点与防跑飞限制**
   - `require_readable_screen=True`：没有挂载读屏器，或者截屏识别出空文本（黑屏、息屏、截屏失败）时拒绝操作。
   - `max_steps_per_session`：单次会话步数达到上限（默认 30 步）自动停手。
   - `max_stagnant_screens`：连续多次读到完全相同的屏幕指纹（默认 3 次）自动停手，防止卡在广告或加载页反复点击。

## 4. 审计日志与复盘

传入 `--audit-log ~/your-space/phone-agent/audit.jsonl` 后，每次动作无论放行还是拦截，都会追加一行 JSON 记录，包含：

- `timestamp`：UTC 时间戳
- `action`：计划执行的动作与坐标
- `executed`：是否真正下发了点击或滑动
- `decision`：判定级别、命中规则编号、原因与命中的关键词
- `commands`：实际发往 ESP32-S3 的串口指令列表（被拦截时为 `["STOP"]`）
- `screen_fingerprint`：当前屏幕文本的短哈希，便于核对是否卡屏

日志默认不保存整屏原文，降低把意外弹出的敏感信息写进磁盘的风险。

## 5. 自定义规则建议

复制 `config/safety_rules.example.json` 到 `~/your-space/phone-agent/safety_rules.json`，按自己专用手机里装的软件补充词汇：

- 如果安装了带消费入口的阅读或工具软件，把该软件里的购买按钮文字加进 `hard_stop_keywords.payment`。
- 调试新流程时，把 `max_steps_per_session` 先调低到 `5`，确认坐标和停手逻辑正常后再放宽。
- 上线任何新动作前，先用 `check-screen` 子命令对样本文字跑一遍检查，确认高危页面能稳定返回退出码 `2`。
