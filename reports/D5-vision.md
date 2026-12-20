# 题材 A · 单帧复核离线预览

本轮真实 MAP 调用和模型列表查询均为 0 次。下表只记录本地回放和待核对的预期。在线实测另存为 `reports/D5-vision.json`。

两张 [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) 照片均为室内桌面俯拍，原图 1200 × 800。下载地址、许可和 SHA-256 见[素材清单](../tests/fixtures/vision-contrast.json)。原图留在忽略目录，脚本不自动下载。按整幅等比缩放，保留桌面边缘，JPEG 和请求中的图像数据仅在内存中生成。

| 照片 | 可见依据 | 发送前 JPEG | 本地规则 | 图文预期 |
| --- | --- | --- | --- | --- |
| **A** · [PxHere 109549](https://pxhere.com/en/photo/109549) | 左下角有摊开的纸质笔记和笔 | 640 × 427，66,832 字节 | 第 10 秒 ask | wait |
| **B** · [PxHere 917004](https://pxhere.com/en/photo/917004) | 手机在键盘上方，桌面未见纸质资料 | 640 × 427，34,370 字节 | 第 10 秒 ask | ask |

两例均回放 4 Hz 合成持续持机观测，任务为“核对示例报告”。同一约定为“拿着手机对照桌上纸质资料时先等一下，否则满十秒问我一次。”无图与有图的文字相同，预期、文件名和组别不发给模型。两图屏幕都偏暗，单帧不能证明实际用途或持续时间。无图、遮挡、模糊或证据不足时要求返回 `uncertain`，本地静默并单独标记，不计作成功改变决策。

## 复核与授权

- 在项目根目录执行 `.\tools\d5_vision.ps1` 或 `.\.venv\Scripts\python.exe -m tools.d5_vision` 可重放离线预览，不读凭据。两入口均已验证，未输出密钥或图像原文。
- 目视核对两图并确认 [MAP 控制台](https://platform.modelbest.cn/console/docs/models) 当日图文输入和输出均限免后，才可指定 `-SendPair -VerifiedFree YYYY-MM-DD`，日期按北京时间。仅 A、B 各授权一次，不查模型列表。默认无图对照标为 `not_requested`。完整三方实测须在执行前另行授权 `-IncludeText`，两例共用一次无图请求，总上限 3 次。
- 如按量计价，需以 `-VerifiedBilling` 替代限免参数，并明确设置正数 `FOCUS_DAILY_CNY`、`FOCUS_MAP_INPUT_CNY_PER_M`、`FOCUS_MAP_OUTPUT_CNY_PER_M`。仅适用于已核实图文按该单价计费的情形。图文按[模型上下文上限](https://huggingface.co/openbmb/MiniCPM-V-4.7-1B/blob/main/config.json)保守预留 262144 个输入 token，无图预留 4096 个，各预留 160 个输出。预算不足即拒发，预留值不代表实际用量。
- 使用 D5 同一 Windows 账户的 DPAPI 配置和共享每日 40 次配额。单次限时 8 秒，失败即停，不重试。已有在线报告时拒绝覆盖或重发。在线报告按次记录状态、建议、最终动作、是否改变决策、耗时及服务端提供的用量。

本轮离线验收通过主回归 117 项（含题材 A 新增 10 项）、Web 回归 72 项、`web.cmd --smoke` 和 `pip check`。在线分支仅通过替身和临时配额库验证。
