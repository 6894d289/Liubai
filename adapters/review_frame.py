"""In-memory preparation and send-time validation of a single review frame."""

MAX_EDGE = 640
MAX_BYTES = 120 * 1024


def _decode(data, *, outbound=False):
    import cv2 as cv
    import numpy as np

    if type(data) is not bytes or not data:
        raise ValueError("图像数据为空或类型无效")
    try:
        pixels, metadata, _ = cv.imdecodeWithMetadata(np.frombuffer(data, np.uint8),
                                                      flags=cv.IMREAD_COLOR)
    except cv.error:
        raise ValueError("图像解码失败") from None
    if pixels is None or outbound and len(metadata):
        raise ValueError("图像无效或待发帧含附加元数据")
    return pixels


def image_size(data: bytes) -> tuple[int, int]:
    height, width = _decode(data).shape[:2]
    return width, height


def prepare_jpeg(source: bytes, *, crop=None) -> bytes:
    """Crop in oriented source pixels (x, y, width, height), then re-encode pixels only."""
    import cv2 as cv

    pixels = _decode(source)
    h, w = pixels.shape[:2]
    if crop is not None:
        if (not isinstance(crop, (tuple, list)) or len(crop) != 4
                or any(type(n) is not int for n in crop)):
            raise ValueError("请提供整数像素裁剪范围")
        x, y, cw, ch = crop
        if min(x, y) < 0 or min(cw, ch) <= 0 or x + cw > w or y + ch > h:
            raise ValueError("裁剪范围超出原图")
        pixels = pixels[y:y+ch, x:x+cw]
        w, h = cw, ch
    if max(w, h) > MAX_EDGE:
        scale = MAX_EDGE / max(w, h)
        size = max(1, round(w*scale)), max(1, round(h*scale))
        pixels = cv.resize(pixels, size, interpolation=cv.INTER_AREA)
    for quality in range(90, 0, -10):
        ok, encoded = cv.imencode(".jpg", pixels, [cv.IMWRITE_JPEG_QUALITY, quality])
        if ok and 0 < encoded.nbytes <= MAX_BYTES:
            return encoded.tobytes()
    raise ValueError("无法生成符合大小限制的 JPEG")


def validate_jpeg(frame: bytes) -> None:
    # OpenCV alone accepts other formats and ignores bytes after the first JPEG.
    if (type(frame) is not bytes or not 0 < len(frame) <= MAX_BYTES
            or not frame.startswith(b"\xff\xd8\xff") or not frame.endswith(b"\xff\xd9")
            or frame.count(b"\xff\xd8") != 1 or frame.count(b"\xff\xd9") != 1):
        raise ValueError("仅允许一张不超过 120 KiB 的 JPEG")
    if max(_decode(frame, outbound=True).shape[:2]) > MAX_EDGE:
        raise ValueError("待发帧最长边不得超过 640 像素")
