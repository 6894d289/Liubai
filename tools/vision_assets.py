"""Check locally first. Only an explicit --fetch downloads public model files."""
import argparse
from hashlib import file_digest, sha256
from pathlib import Path
from urllib.request import urlopen

DIR = Path(__file__).resolve().parents[1] / "work" / "deps"
BASE = "https://storage.googleapis.com/mediapipe-models/"
TINY_ORT = "yolox_tiny_ort"
WEIGHTS = "yolox_tiny.onnx"
LABEL = "YOLOX-Tiny (ONNX Runtime CPU)"
YOLOX_ROOT = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/"
MODELS = {
    "face_landmarker.task": (BASE + "face_landmarker/face_landmarker/float16/1/",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
    "hand_landmarker.task": (BASE + "hand_landmarker/hand_landmarker/float16/1/",
        "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"),
    # Megvii YOLOX official COCO export, Apache-2.0.
    # https://github.com/Megvii-BaseDetection/YOLOX/blob/main/LICENSE
    WEIGHTS: (YOLOX_ROOT,
        "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7"),
}


def check(fetch=False, directory=DIR):
    for name, (folder, digest) in MODELS.items():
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
    return TINY_ORT


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true")
    check(cli.parse_args().fetch)
    print(f"已核实人脸、手部和 {LABEL} 模型。未打开任何设备。")
