# 在 Windows 上运行留白

[返回首页](../README.md) · [实验与复现](experiments.md) · [第三方来源](../THIRD_PARTY.md)

所有命令均在项目根目录用 PowerShell 执行。下表按使用目的列出准备工作。启动器优先使用 `.venv\Scripts\python.exe`，没有该文件时调用 `py -3.12`。Web 前端使用原生 JavaScript，无须打包。

| 我想做什么 | 本机准备 | 是否需要网络 |
| --- | --- | --- |
| 模拟回放、文字任务、自检 | Windows x64、CPython 3.12 和 `py` 启动器，交互时需要浏览器 | 下载源码后可离线运行 |
| 公开样片或相机 | 视觉依赖与三份模型。试播另需公开录像 | 首次安装和取素材时联网 |
| 持机单帧判断 | 日常任务、已授权相机、MAP 凭据，另开视觉判断 | 持机满足条件时发单帧 |
| 实时语音伙伴 | Chrome、语音依赖、本地转写模型、慧慧与 MAP 凭据 | 本机转写，按轮向 MAP 发送文字，按需发单帧 |

## 先试一次无设备的任务

```powershell
py -3.12 --version
.\web.cmd --smoke
.\web.cmd --auto
```

自检通过后，浏览器会随第二条启动命令打开。第 2 步有查资料许可，第 3 步到期询问，第 8 步取消回访，第 9 步快进后没有补问，第 12 步显示「核对表 2 的单位」。要停下来逐步看，在「事件回放」里暂停，或退出后用 `.\web.cmd --demo` 重开。

**自己的任务**　点页脚「退出助手」，再运行 `.\web.cmd`。填写任务名，选报告、阅读、编程或其他。可以先关闭「允许查一次资料」，手动点「开始用手机」，对比勾选许可后提示出现的时机。输入「下一步核对表 2 的单位」，核对草稿并保存。以后使用同名、同类任务可接续进度。在「记忆与偏好」中管理保存的内容。

**重开与退出**　正式 Web 入口只运行一个实例。重开沿用原会话，启动参数不会强制切换正在进行的模式。不要收藏含一次性票据的地址。关闭全部标签页后服务仍在。彻底退出请点页脚，或在启动终端按 Ctrl+C。

**双击启动**　[启动留白.pyw](../启动留白.pyw) 与 [web.cmd](../web.cmd) 均打开日常工作台。启动参数请在命令行传给 `web.cmd`。

## 可选依赖

模拟回放、文字任务和自检可直接使用。需要相机、实时语音或透明小窗时，使用同一份 [Windows x64 / Python 3.12 依赖清单](../requirements.txt)。已有虚拟环境可跳过第一条。

```powershell
py -3.12 -m venv .venv
py -3.12 -m pip --python .\.venv\Scripts\python.exe install --require-hashes -r requirements.txt
py -3.12 -m pip --python .\.venv\Scripts\python.exe check
```

### 视觉和公开样片

[视觉模型清单](../tools/vision_assets.py)包含人脸、手部和 YOLOX-Tiny 的地址与摘要。第一条命令按需下载权重。公开样片另从[素材清单](../tests/fixtures/vision-sources.json)获取，已有文件不会被覆盖。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m tools.vision_assets --fetch
$clip = (Get-Content -Raw -Encoding UTF8 tests\fixtures\vision-sources.json | ConvertFrom-Json).'phone-usage.mp4'
$path = 'work\public\phone-usage.mp4'
New-Item -ItemType Directory -Force -Path work\public | Out-Null
if (-not (Test-Path -LiteralPath $path)) { Invoke-WebRequest -Uri $clip.source -OutFile $path }
if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $clip.sha256) { throw '样片校验失败' }
.\web.cmd --sample
```

试播使用核对过的公开视频，不需要相机。请保持页面可见，等待 45 帧处理完成。绿色框表示检出手机，手持候选还要求手指接触等条件。**仅看到框不会启动一次提醒。** 安装文件放在 `work/deps/`，录像放在 `work/public/`。启动时不会自动下载。若校验失败，先核对文件版本和来源。

**日常采集**　预览约 6 FPS，隐藏后停止预览编码。后台分析通常为 1 FPS，手机候选或跟踪期间升至 2 FPS，按需检测手部。降载时只分析 0.5 FPS，极端内存压力下仍会停采。样片沿用独立的 4 Hz 回放节奏。

**可选相机**　只在本人想启用时，从日常任务的「感知与设备」确认开启。预览中让脸、握持的手指和手机都能入镜。分别校准面向屏幕和低头写字的姿势，再点选常放手机的区域。移动相机后请重新校准。检测中断时计时可能重置，画面消失不会被当作放回手机。可用「我已放下手机」手动确认。

### 准备本地转写模型

1. 从 sherpa-onnx 的[模型发行包](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2)下载 SenseVoice Small INT8。用 `Get-FileHash -Algorithm SHA256` 对照 [requirements.txt](../requirements.txt) 语音分段的压缩包摘要。
2. 解压后把 `model.int8.onnx` 与 `tokens.txt` 放入 `work/deps/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/`。注意此目录名不含 `-int8-`。[识别器](../adapters/voice.py)加载时核验两个文件。

## 实时语音伙伴

1. 在 Windows 11 上运行 `.\web.cmd`，在顶部打开「桌面伙伴」。按住机身可拖动，靠边松手会吸附。关闭控制台标签页后伙伴仍运行，点页脚「退出助手」会一起关闭。
2. 点击小脸或控制台「实时语音」开始对话。伙伴说话时直接开口或点脸可打断，倾听时点脸关麦。悬停显示语音、勿扰和控制台三个图标。控制台的「模拟持机超时」只模拟事件，仍会使用麦克风并真实联网。
3. 默认「克制搭子」，可在控制台切至「活泼伙伴」。表情微动立即更新，语气从下一次对话生效。试问「我专注多久了」，或说「帮我存个档，下一步测一下不要归一化」。已准备好视觉模型时，可说「帮我打开摄像头，看看我现在在干嘛」完成开镜和看图。

**透明桌面窗**　需要系统 Edge WebView2 和上述清单中的 pywebview。未安装或启动失败时使用独立浏览器弹窗，置顶和边框由系统决定。原生窗口在 `%LOCALAPPDATA%\Liubai\web\pet-position.json` 记录停靠坐标。

**权限**　后端优先读 `MAP_API_KEY`，也可复用下方 Windows 凭据。每次通话只查一次模型列表。实时语音和持机视觉判断共用 35B 权限检查。没有模型权限或明确标记 `limited_free: false` 时停止。缺少该字段时仍可调用，费用请先在 [MAP 控制台](https://platform.modelbest.cn/console/docs/models) 核实。

**持机视觉判断（35B 单帧）**　开始日常任务并开启相机后，在「感知与设备 → 输入与权限」单独开启。每段无许可的连续持机满 10 秒且无保护时，查一次模型列表，至多发送一帧相机 JPEG、任务类型和约定摘要。请求共用 8 秒时限、今日统计和限流退避。不发送任务标题、进度或对话记录。关闭相机或更换任务后需重新授权。

在「决策记录」点开事件，可核对本地候选、纸质资料、情境、建议、最终动作和耗时。见纸质资料、证据不足或判断失败时静默。仅屏幕提示 6 秒后收回。语音询问另需开启实时语音，预告 6 秒后仍持机且通过冷却检查才可开口。期间放回手机会收回预告。

**请求统计与限流**　工作台的「MAP 今日」按北京时间统计本项目的请求，含持机单帧判断。查询模型列表、每次对话请求（含工具回执续答和协议回退）、云端朗读各计一次，一次问答可能产生多次请求。已确认限免的请求不设本地每日次数上限。若 MAP 返回 429，工作台按服务端的 `Retry-After` 显示可重试的北京时间。缺少有效时间时等待 60 秒，不自动重试。

**对话与操作**　浏览器或 WebView2 负责回声消除和降噪，由本机 SenseVoice 转写。每次发话最多执行两步[白名单工具](../app/web/tools.py)，结果交回模型作答。计时、勿扰和思考保护由本机执行。开启勿扰或思考保护会关麦。无互动 90 秒或单次达 5 分钟自动收麦，任务中仍可按事件唤醒。点「关麦断开」同时撤销本轮唤醒。

**朗读方式**　当模型列表明确标记 VoxCPM 限免时，优先用 VoxCPM2。工作台显示当前音色来源。若云端在首段音频前失败，本次通话余下部分改用本机慧慧，重新连接时再检查云端。若只想用本机朗读，退出助手后在 PowerShell 设 `$env:LIUBAI_CLOUD_TTS = '0'`，再运行 `.\web.cmd`。此设置只关闭云端朗读，对话仍需联网。

**固定音色**　把有权使用的单声道 PCM 16 位 WAV（建议 4～6 秒，最多 5 MiB）放在 `local/voice/liubai.wav`，同名 `liubai.txt` 用 UTF-8 保存逐字匹配的原文。每次连接读取一次，更换两份文件后重新连接。VoxCPM2 每次合成会向 MAP 发送这两份内容与回复正文，不使用麦克风录音。两种人设共用同一音色，语气由回复措辞体现。文件不随仓库分发，两份均缺时用未固定音色，缺一份或格式无效时用本机慧慧。

## 数据留在哪里

| 数据 | 默认行为及控制 |
| --- | --- |
| 工作台 | 仅监听本机环回随机端口，多标签页共享任务。模拟数据用内存库 |
| 相机和桌面活动 | 分别授权。默认只做本地检测。明确要求看图或单独开启持机判断并满足条件时，才向 MAP 发送一帧新鲜 JPEG（长边最多 1024 像素），本机不落盘。活动统计只取空闲时间与前台应用大类，不读按键内容、网页、窗口标题或截屏 |
| 预览与后台 | 隐藏预览只停本页画面。未授权后台陪伴时，最后一页隐藏或关闭后停止感知。暂停、休息、结束或切换模式后需要重新开启设备 |
| 麦克风 | 仅在授权的实时会话中采集，在本机转写，原始音频不上传、不落盘。实时伙伴获准后可在工作台或小窗可见时按事件唤醒 |
| 实时对话 | MAP 接收转写文字、近期对话、任务名与状态、提醒事件及工具回执。查询状态或存档时，回执可能含进度正文 |
| 进度和偏好 | 本人明确要求存档或在工作台确认后保存到 `local/progress.sqlite3`，文件未加密。下一步可能含个人信息，请勿共享整个工作目录 |
| 可选联网 | 实时语音按本轮开启，持机单帧判断另行授权。请求统计与退避记录在 `local/map-quota.sqlite3`。已发送的信息无法撤回，撤权可使在途建议失效 |

## 配置 MAP 凭据

仅联网能力需要密钥。可设置 `MAP_API_KEY`，或使用下方当前 Windows 账户的 DPAPI 配置。使用前请在 MAP 控制台核对权限与价格。

如需建立凭据，在当前 Windows 账户的 PowerShell 交互输入密钥。已有配置时下列脚本会停止，密钥不会写进命令历史或仓库。

```powershell
$folder = Join-Path $env:LOCALAPPDATA 'Liubai'
$file = Join-Path $folder 'map-d5.json'
if (Test-Path -LiteralPath $file) { throw '已存在配置，请先核对。' }
New-Item -ItemType Directory -Path $folder -Force | Out-Null
$key = Read-Host 'MAP API Key' -AsSecureString
try {
    if ($key.Length -eq 0) { throw '密钥为空。' }
    @{ key = (ConvertFrom-SecureString -SecureString $key) } | ConvertTo-Json | Out-File -FilePath $file -Encoding utf8 -NoClobber
} finally {
    $key.Dispose()
}
```
