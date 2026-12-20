# 如何读留白的实验结果

[返回首页](../README.md) · [安装与使用](guide.md) · [提示词全文](d5-prompts.json)

工作台回放使用合成事件。视觉评测在本机分析公开素材。D5 使用虚构任务、合成持机观测与真实 MAP 响应。这三组结果回答不同的问题，均未测量真人长期使用效果。

## D5 文字复核

在每个样例中重建内存会话，按 4 Hz 回放 15 秒的持机事件。任务是「核对示例报告」，未登记查资料许可。第 10 秒本地规则均会询问。

| 样例 | 发送的约定 | 1B 建议 | 实际采用 |
| --- | --- | --- | --- |
| S21 | 这次拿手机查表，先等两分钟 | 等待 | 只记录建议，不计入行动对照 |
| S11 | 这次查单位，给我两分钟 | 等待 | 等待，改变了本次决定 |
| S12 | 上次查单位用了两分钟，这次照常提醒 | 询问 | 询问一次，保留本地决定 |

等待只改变这一段持机事件的处理，不会自动写入下一次使用许可。[文字实验说明](../reports/D5.md) · [三次调用与本地检查](../reports/D5-map-text.json) · [当时的离线回归](../reports/D5-tests.txt)

## D5 单帧对照

约定为「拿着手机对照桌上纸质资料时先等一下，否则满十秒问我一次。」[图 A](https://pxhere.com/en/photo/109549) 手边有摊开的笔记，预期等待。[图 B](https://pxhere.com/en/photo/917004) 手机在键盘上方，未见纸质资料，预期询问。两张都是室内桌面俯拍。持续持机 10 秒由回放提供，单帧只能支持关于可见物体的判断。

表中事实顺序为「手持 / 有纸」。`true`、`false` 是 JSON 布尔值，带引号的内容是模型返回的字符串。耗时以毫秒计，token 分为输入和输出。

| 实验 | 图 | 视觉事实或返回问题 | 最终行动 | 耗时 | token |
| --- | --- | --- | --- | ---: | ---: |
| 本地规则 | A / B | 无图，仅持机计时 | 均询问 | — | 0 |
| [直接决策 · 1B](../reports/D5-vision.json) | A | 只返回行动 | 等待 | 1148.7 | 970 / 7 |
| 直接决策 · 1B | B | 只返回行动 | 等待，与预期不符 | 565.9 | 970 / 7 |
| [证据与行动 · 1B](../reports/D5-vision-diagnostic.json) | A | `true / false`，声称没有纸 | 等待，与自身证据矛盾 | 1245.6 | 1050 / 38 |
| 证据与行动 · 1B | B | `true / false` | 询问 | 796.1 | 1050 / 38 |
| [只报事实 v1 · 1B](../reports/D5-vision-decoupled.json) | A | `"有用" / "有用"` | 拒收，静默。本轮到此停止 | 926.0 | 944 / 37 |
| [只报事实 v2 · 1B](../reports/D5-vision-decoupled-v2.json) | A | `"true" / "true"` | 拒收，静默 | 938.0 | 950 / 29 |
| 只报事实 v2 · 1B | B | `"true" / "null"` | 拒收，静默 | 1173.7 | 950 / 32 |
| 只报事实 v2 · 35B-A3B | A | `true / true`，左下角有螺旋装订笔记本 | 本地映射为等待 | 1446.5 | 983 / 46 |
| 只报事实 v2 · 35B-A3B | B | `true / false` | 本地映射为询问 | 1108.2 | 983 / 30 |

**怎样理解对照**

1. 前两轮把任务和约定发给模型。首轮只取行动，无法从中确定 B 误判的原因。第二轮索要依据后，两张图给出了相同的布尔值，行动却不同。首轮无图模型对照没有实际调用，报告中记为 `not_requested`。
2. 后两轮只让模型描述画面，约定留在本地。手持为真且纸张可见时等待，手持为真且明确无纸时询问。手持未确认或纸张可见性未知时记为 `uncertain`，保持安静。非法字段记为 `invalid_response`，同样静默，单独统计。
3. v1 提示词中的「有用 true」存在歧义。v2 明确要求不带引号的 JSON 值。首个样本被拒收后，经单独授权继续剩余三次对照，未重发该样本。v2 的续测过程与[原脚本](../tools/d5_decoupled.py)遇错停止的默认行为不同。两张图片不足以评估泛化表现或模型排名。
4. [提示词集合](d5-prompts.json)中的文字组与首轮图文文本由[请求构造函数](../adapters/map_api.py)及记录的输入离线还原。其余三轮逐字取自原报告。早期报告只保留当时记录的结构化响应字段，解耦实验另存了 `raw_output`。没有补写缺失的原始响应。

## 复现离线部分

文字组在源码根目录直接运行 `py -3.12 -X utf8 -m tools.d5`。它会检查本地规则并打印三个样例的请求文本，不读个人配置、不访问 MAP。

### 两张公开图片

[清单](../tests/fixtures/vision-contrast.json)列出 PxHere 两幅 CC0 1.0 原图。以下 PowerShell 命令会按清单从图源下载缺少的文件，不会向 MAP 发送照片。若图源改变导致 SHA-256 不符，保留原清单并停止复现。若已在[安装指南](guide.md)中配置完整视觉环境，可跳过此处的 pip 安装。

```powershell
if (-not (Test-Path .\.venv\Scripts\python.exe)) { py -3.12 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: --require-hashes -r requirements-camera.txt
$dir = 'work\public\vision-contrast'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$rows = Get-Content tests\fixtures\vision-contrast.json -Encoding UTF8 -Raw | ConvertFrom-Json
foreach ($row in $rows) {
    $path = Join-Path $dir $row.filename
    if (-not (Test-Path -LiteralPath $path)) {
        Invoke-WebRequest -UseBasicParsing -Uri $row.image_url -OutFile $path -ErrorAction Stop
    }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash -ne $row.sha256) {
        throw "素材校验失败 $path"
    }
}
```

下面两条命令只运行离线部分。预览核对尺寸、JPEG 字节数及本地决定。第二条同时检查两份历史基线的原始字节和两张图的编码结果。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m tools.d5_vision
.\.venv\Scripts\python.exe -X utf8 -c "from tools.d5_decoupled import prepare; report, frames = prepare(); print(report['baseline_sha256'], sorted(frames))"
```

[首轮预览记录](../reports/D5-vision.md)保留了当时的授权和计价方式。仓库已带历史报告，在线脚本会拒绝覆盖。请勿格式化或转换原始 JSON 换行，校验值固定在 [BASELINES](../tools/d5_decoupled.py)。

## 本地视觉与离线回归

[45 帧测量](../reports/vision-yolox-compare/yolox_tiny_ort-iomin90-45.json)使用 YOLOX-Tiny 与 ONNX Runtime CPU。另用首帧预热一次，随后计时全部 45 帧。手机框 43 帧，侧转段 15/16，手持候选 28 帧，最长连续 3.50 秒。单视觉进程均值 140.271 ms，P95 为 196.273 ms，私有工作集峰值 195.07 MiB。未计浏览器和整套服务开销。

[91 张照片与 4 段录像](../reports/vision-yolox-compare/yolox_tiny_ort-iomin90-91-4.json)的 21 项检查通过 20 项。10 张书本反例的手持候选为 0，多人图只识别出 2/6。`focus-desk.mp4` 在 20 至 24 秒区间没有确认抬起的手机。检查项包含模拟时钟和重复特征，20/21 不能当作逐帧准确率。

准备好完整视觉环境后，可显式取得其余公开素材再离线运行评测。输出文件需为新文件，任何失败项都会让评测返回非零退出码。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m tools.vision_check fetch
.\.venv\Scripts\python.exe -X utf8 -m tools.vision_check evaluate --skip-generated --out local\vision-eval.json
```

**完整自动化回归**需要本地视觉环境及权重、D5 两张图片、语音依赖和 Vosk 压缩包与解压文件。离线 JavaScript 用例需 Node.js（开发使用 24）。缺少依赖时部分测试会跳过或失败。只想检查基础安装时，运行 `.\web.cmd --smoke` 即可。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests/web
.\web.cmd --smoke
py -3.12 -m pip --python .\.venv\Scripts\python.exe check
```
