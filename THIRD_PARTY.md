# 第三方来源与修改说明

Liubai 自有代码采用 [Apache License 2.0](LICENSE)。下列代码保留上游作者及许可。项目没有把模型、第三方安装包、原始照片或录像打入仓库。

## 随仓库提供的代码

| 上游与作者 | 本仓库位置 | 使用方式与许可 |
| --- | --- | --- |
| [Stretchly 的 Scheduler](https://github.com/hovancik/stretchly/blob/e27b2642b3071460b28749f2b6ff79e32bc236ab/app/utils/scheduler.js) · Copyright (c) 2016-, Jan Hovancik | [scheduler.mjs](tests/reference/scheduler.mjs) | 仅用于离线调度对照。为 Node ES 模块加载改用 `.mjs` 扩展名，保留原文件内容。[BSD 两条款原文](tests/reference/Stretchly-LICENSE.txt) |
| [MaixPy 通信示例](https://github.com/sipeed/MaixPy/blob/d56d4df988e175f5483823932a1c22bc63d44d74/examples/protocol/comm_protocol_yolov5.py#L17-L43) · Copyright (c) 2023- Sipeed Ltd. | [maix_pure.py](tests/reference/maix_pure.py) | 仅提取 `struct` 和两个原编解码函数供离线回归，去掉设备、采集及通信部分。保留原解码行为与文件头说明。[Apache-2.0 原文](tests/reference/Apache-2.0.txt) |
| [OpenCV Zoo 的 YOLOX 示例](https://github.com/opencv/opencv_zoo/tree/main/models/object_detection_yolox) · OpenCV Zoo contributors | [vision.py](adapters/vision.py) 中的 `_YoloX` | 改编 `demo.py` 与 `yolox.py` 的缩放、坐标解码和 NMS 流程。适配 416 输入、三个 COCO 类别、按类嵌套框抑制以及 ONNX Runtime CPU 路径。文件中保留来源和改编说明。[Apache-2.0](LICENSE) |

## 设计与评测参考

- [Focus Buddy](https://github.com/satsushis/focus-buddy/blob/d27591862eb049ddfd7cae0551bd35ba819677fa/focus_buddy/vision.py) 的姿势校准与持续时间、[phone-usage-det](https://github.com/kirti-kshirsagar/phone-usage-det/blob/a9bfef7700eda10c2a21973a2961ec1f17a8c8f3/phone_usage_detector.py) 的手与手机相对位置用于设计参考，未移植这两个项目的代码。
- [AuraGuard](https://github.com/forkanaminshaon/AuraGuard---Smart-Workspace-Hydration-Monitor/blob/4cbcd6e50a331ea0dc416f6ac7b51941d9ffd66d/Main.py#L264-L271) 的连续可见计时曾用于构造历史评测中的本地对照。[ProactiveAgent](https://github.com/thunlp/ProactiveAgent/blob/3fcf9beebe256b86871659fbb12541c41c9381b9/eval/script.py) 的回放与事件字段曾供历史事件转换器参考。

## 需另行取得的组件与数据

- 视觉使用 [MediaPipe](https://github.com/google-ai-edge/mediapipe)、[OpenCV](https://github.com/opencv/opencv)、[ONNX Runtime](https://github.com/microsoft/onnxruntime) 及 [YOLOX 官方预导出权重](https://github.com/Megvii-BaseDetection/YOLOX/releases/tag/0.1.1rc0)。[模型清单](tools/vision_assets.py)包含下载地址、来源及 SHA-256。
- 浏览器或 Edge WebView2 采集语音并消除回声。[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 在本地运行 [SenseVoice Small INT8](https://github.com/FunAudioLLM/SenseVoice)。[sounddevice](https://github.com/spatialaudio/python-sounddevice) 由 MediaPipe 间接依赖。云端朗读使用 MAP VoxCPM2，本机回退使用 Windows System.Speech 慧慧。
- 透明桌面伙伴使用 [pywebview](https://github.com/r0x0r/pywebview) 和系统 Edge WebView2。[统一依赖清单](requirements.txt)列出 Python 包版本、SHA-256 及语音模型摘要。
- [视觉评测清单](tests/fixtures/vision-sources.json)与[动作清单](tests/fixtures/vision-actions.json)列出测试材料或事件。不同素材有各自的使用条件，获取及再分发前需逐项核对。
- 单帧对照使用 CC0-Photographers 在 PxHere 发布的 [109549](https://pxhere.com/en/photo/109549) 和 [917004](https://pxhere.com/en/photo/917004)，[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)。[清单](tests/fixtures/vision-contrast.json)列出两张照片的直接地址、尺寸和校验值。
- 历史 D5 报告记录 [面壁 MAP](https://platform.modelbest.cn/console/docs/models) 提供的 MiniCPM 服务结果。仓库不含服务端权重、账号凭据或可用额度。
