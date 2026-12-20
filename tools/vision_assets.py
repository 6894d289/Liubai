"""Check locally first. Only an explicit --fetch downloads public model files."""
import argparse
from hashlib import file_digest, sha256
import os
from pathlib import Path
from urllib.request import urlopen

DIR = Path(__file__).resolve().parents[1] / "work" / "deps"
BASE = "https://storage.googleapis.com/mediapipe-models/"
BASELINE = "efficientdet_lite0"
TINY = "yolox_tiny"
TINY_ORT = "yolox_tiny_ort"
NANO = "yolox_nano"
DEFAULT = TINY_ORT
DETECTORS = {BASELINE: "efficientdet_lite0.tflite", TINY: "yolox_tiny.onnx",
             TINY_ORT: "yolox_tiny.onnx", NANO: "yolox_nano.onnx"}
LABELS = {BASELINE: "EfficientDet Lite0", TINY: "YOLOX-Tiny ONNX (OpenCV DNN)",
          TINY_ORT: "YOLOX-Tiny (ONNX Runtime CPU)",
          NANO: "YOLOX-Nano ONNX (OpenCV DNN)"}
YOLOX_ROOT = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/"
MODELS = {
    "face_landmarker.task": (BASE + "face_landmarker/face_landmarker/float16/1/",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
    "hand_landmarker.task": (BASE + "hand_landmarker/hand_landmarker/float16/1/",
        "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"),
    "efficientdet_lite0.tflite": (BASE + "object_detector/efficientdet_lite0/float32/1/",
        "40338edf5ec70d43e318b0a716a84d4564cd1802759a7a07170c7e43796dbf58"),
    # Megvii YOLOX official COCO export, Apache-2.0.
    # https://github.com/Megvii-BaseDetection/YOLOX/blob/main/LICENSE
    "yolox_tiny.onnx": (YOLOX_ROOT,
        "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7"),
    "yolox_nano.onnx": (YOLOX_ROOT,
        "c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d"),
}


def selected(detector=None):
    name = os.environ.get("LIUBAI_DETECTOR", DEFAULT) if detector is None else detector
    if name not in DETECTORS:
        raise ValueError("未知的本地检测器，请检查 LIUBAI_DETECTOR。")
    return name


def check(fetch=False, directory=DIR, *, detector=None):
    detector = selected(detector)
    for name in ("face_landmarker.task", "hand_landmarker.task", DETECTORS[detector]):
        folder, digest = MODELS[name]
        path = directory / name
        if not path.is_file():
            if not fetch:
                raise FileNotFoundError(name)
            with urlopen(folder + name, timeout=60) as response:
                contents = response.read(24 * 1024 * 1024)
            if sha256(contents).hexdigest() != digest:
                raise ValueError("下载的模型校验失败 " + name)
            directory.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(contents)
        with path.open("rb") as handle:
            if file_digest(handle, "sha256").hexdigest() != digest:
                raise ValueError("本机模型校验失败 " + name)
    return detector


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true")
    cli.add_argument("--detector", choices=DETECTORS)
    args = cli.parse_args()
    name = check(args.fetch, detector=args.detector)
    print(f"已核实人脸、手部和 {LABELS[name]} 模型。未打开任何设备。")
