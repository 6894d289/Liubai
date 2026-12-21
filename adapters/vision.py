"""Local CPU inference on one BGR frame. No camera, files or network output."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from math import atan2, degrees, hypot

from tools import vision_assets


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float
    score: float = 1.0

    @property
    def center(self):
        return self.x+self.w/2, self.y+self.h/2

    def contains(self, x, y, margin=0.0):
        return (self.x-self.w*margin <= x <= self.x+self.w*(1+margin)
                and self.y-self.h*margin <= y <= self.y+self.h*(1+margin))


@dataclass(frozen=True)
class Frame:
    """Transient features. No image, face template or list of landmarks is retained."""
    quality: str = "ok"
    faces: int = 0
    people: int = 0
    pose: tuple[float, float] | None = None  # yaw, pitch in degrees
    closed: bool = False
    hands: int = 0
    phone: Box | None = None
    contact: bool = False
    upright: bool = False
    book: bool = False
    ambiguous: bool = False
    local_check: bool = False


def fit_bgr(cv, pixels):
    """Bound local inference size independently of live preview and desk requests."""
    h, w = pixels.shape[:2]
    if max(w, h) <= 768:
        return pixels
    scale = 768 / max(w, h)
    return cv.resize(pixels, (round(w*scale), round(h*scale)), interpolation=cv.INTER_AREA)


def touches(box, hand):
    """Require several finger joints near the same phone and a compatible hand scale."""
    # 4 is thumb tip, then tip and distal joints for each finger.
    joints = (3, 4, 7, 8, 11, 12, 15, 16, 19, 20)
    if len(hand) < 21:
        return False
    near = {i for i in joints if box.contains(hand[i].x, hand[i].y, .22)}
    inside = {i for i in joints if box.contains(hand[i].x, hand[i].y, .045)}
    span = hypot(hand[0].x-hand[9].x, hand[0].y-hand[9].y)
    return (len(near) >= 3 and len({(i-1)//4 for i in near}) >= 2 and bool(inside)
            and .09*max(box.w, box.h) <= span <= 2.7*max(box.w, box.h))


class _YoloX:
    """Megvii 416px ONNX export, raw stride-8/16/32 predictions.

    Adapted from OpenCV Zoo object_detection_yolox/{demo,yolox}.py (Apache-2.0).
    https://github.com/opencv/opencv_zoo/tree/main/models/object_detection_yolox
    Nano and Tiny share the input size and class-wise NMSBoxes, returning pixel xywh.
    """
    size = 416
    classes = {0: "person", 67: "cell phone", 73: "book"}

    def __init__(self, cv, path, *, use_ort=False):
        import numpy as np

        self.cv, self.np = cv, np
        self.session = None
        if use_ort:
            import onnxruntime as ort

            ort.disable_telemetry_events()
            options = ort.SessionOptions()
            options.intra_op_num_threads = 4
            options.inter_op_num_threads = 1
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            options.add_session_config_entry("session.inter_op.allow_spinning", "0")
            self.session = ort.InferenceSession(str(path), sess_options=options,
                                                providers=["CPUExecutionProvider"])
            self.input_name = self.session.get_inputs()[0].name
        else:
            self.net = cv.dnn.readNetFromONNX(str(path))
            self.net.setPreferableBackend(cv.dnn.DNN_BACKEND_OPENCV)
            self.net.setPreferableTarget(cv.dnn.DNN_TARGET_CPU)
        grids, strides = [], []
        for stride in (8, 16, 32):
            axis = np.arange(self.size // stride, dtype=np.float32)
            grid = np.stack(np.meshgrid(axis, axis), axis=-1).reshape(-1, 2)
            grids.append(grid)
            strides.append(np.full((len(grid), 1), stride, dtype=np.float32))
        self.grid = np.concatenate(grids)
        self.stride = np.concatenate(strides)
        # Validate operators and the export layout before opening an input source.
        probe = np.full((1, 3, self.size, self.size), 114, dtype=np.float32)
        if self._forward(probe).shape != (1, len(self.grid), 85):
            raise ValueError("YOLOX 输出格式不匹配")

    def _forward(self, blob):
        if self.session is not None:
            return self.session.run(None, {self.input_name: blob})[0]
        self.net.setInput(blob)
        return self.net.forward()

    def detect(self, rgb):
        cv = self.cv
        h, w = rgb.shape[:2]
        ratio = self.size / max(w, h)
        # This export uses unscaled BGR with top-left alignment, not centered padding.
        nw, nh = int(w * ratio), int(h * ratio)
        resized = cv.resize(rgb, (nw, nh), interpolation=cv.INTER_LINEAR)
        padded = cv.copyMakeBorder(resized, 0, self.size-nh, 0, self.size-nw,
                                   cv.BORDER_CONSTANT, value=(114, 114, 114))
        output = self._forward(cv.dnn.blobFromImage(padded, swapRB=True))
        yield from self._decode(output[0], ratio, w, h)

    def _decode(self, rows, ratio, w, h):
        np = self.np
        # Choose among all COCO classes first. Do not relabel other objects as phones.
        labels = rows[:, 5:].argmax(axis=1)
        scores = rows[:, 4] * rows[np.arange(len(rows)), 5 + labels]
        for label, name in self.classes.items():
            idx = np.flatnonzero((labels == label) & (scores >= .26))
            if not len(idx):
                continue
            stride = self.stride[idx]
            center = (rows[idx, :2] + self.grid[idx]) * stride
            size = np.exp(rows[idx, 2:4]) * stride
            boxes = np.hstack((center - size/2, size)) / ratio
            conf = scores[idx].tolist()
            indices = self.cv.dnn.NMSBoxes(boxes.tolist(), conf, .26, .5)
            # Distinct people can overlap substantially in a crowded scene.
            containment = .90 if label == 0 else .65
            kept = []
            for i in sorted(indices, key=conf.__getitem__, reverse=True):
                x, y, bw, bh = boxes[i].tolist()
                right, bottom = min(w, x+bw), min(h, y+bh)
                x, y = max(0., x), max(0., y)
                if right > x and bottom > y:
                    # IoU can be low when one same-class box contains most of another.
                    area = (right-x) * (bottom-y)
                    if any(max(0., min(right, x1)-max(x, x0)) *
                           max(0., min(bottom, y1)-max(y, y0)) >= containment * min(area, other_area)
                           for x0, y0, x1, y1, other_area in kept):
                        continue
                    kept.append((x, y, right, bottom, area))
                    yield name, conf[i], x, y, right-x, bottom-y


class Vision:
    """CPU only. Tasks execute sequentially on the same frame to avoid stale associations."""

    def __init__(self, *, detector=None):
        self.detector = vision_assets.check(detector=detector)
        self.detector_label = vision_assets.LABELS[self.detector]
        import cv2
        import mediapipe as mp
        from mediapipe.tasks.python import vision as tasks

        self.cv, self.mp = cv2, mp
        # Bound the DNN CPU pool in the vision process. Leave the baseline unchanged.
        cv2.setNumThreads(4 if self.detector in (vision_assets.NANO, vision_assets.TINY) else 1)
        self.stack = ExitStack()

        def asset(name):
            return mp.tasks.BaseOptions(model_asset_path=str(vision_assets.DIR / name))

        # Independent images keep occlusions explicit across different sampling rates.
        try:
            self.face = self.stack.enter_context(tasks.FaceLandmarker.create_from_options(
                tasks.FaceLandmarkerOptions(asset("face_landmarker.task"), num_faces=2,
                    output_face_blendshapes=True, output_facial_transformation_matrixes=True)))
            filename = vision_assets.DETECTORS[self.detector]
            if self.detector != vision_assets.BASELINE:
                self.objects = _YoloX(cv2, vision_assets.DIR / filename,
                                      use_ort=self.detector == vision_assets.TINY_ORT)
            else:
                self.objects = self.stack.enter_context(tasks.ObjectDetector.create_from_options(
                    tasks.ObjectDetectorOptions(asset(filename), max_results=12,
                        score_threshold=.26, category_allowlist=["person", "cell phone", "book"])))
            self.hands = self.stack.enter_context(tasks.HandLandmarker.create_from_options(
                tasks.HandLandmarkerOptions(asset("hand_landmarker.task"), num_hands=2,
                                             min_hand_detection_confidence=.35)))
        except BaseException:
            self.close()
            raise

    def close(self):
        self.stack.close()
        self.objects = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _detections(self, image):
        if self.detector != vision_assets.BASELINE:
            yield from self.objects.detect(image.numpy_view())
        else:
            for det in self.objects.detect(image).detections:
                c, b = det.categories[0], det.bounding_box
                yield c.category_name, c.score, b.origin_x, b.origin_y, b.width, b.height

    def _near_hands(self, image, hands):
        """One extra square view only. Return boxes in full-frame coordinates."""
        w, h = image.width, image.height
        points = [(pt.x*w, pt.y*h) for hand in hands for pt in hand]
        span = max(hypot((hand[0].x-hand[9].x)*w, (hand[0].y-hand[9].y)*h) for hand in hands)
        extent = max(max(axis)-min(axis) for axis in zip(*points))
        # Keep both hands and some surrounding context for small or distant phones.
        size = min(w, h, round(max(.58*min(w,h), 7*span, 1.6*extent)))
        sx = round(max(0, min(w-size, sum(x for x, _ in points)/len(points)-size/2)))
        sy = round(max(0, min(h-size, sum(y for _, y in points)/len(points)-size/2)))
        # MediaPipe's numpy view is read-only and scoped to this call.
        crop = image.numpy_view()[sy:sy+size, sx:sx+size].copy()
        square = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=crop)
        candidates = []
        for name, score, x, y, bw, bh in self._detections(square):
            if name != "cell phone" or score < .36 or min(bw, bh) < 10:
                continue
            box = Box((sx+x)/w, (sy+y)/h, bw/w, bh/h, round(score, 4))
            if box.score >= .55 or any(touches(box, hand) for hand in hands):
                candidates.append(box)
        return candidates

    def analyze(self, bgr, *, local_check=True, live=False, tracking=False):
        cv, mp = self.cv, self.mp
        if bgr is None or bgr.ndim != 3 or min(bgr.shape[:2]) < 64 or bgr.shape[2] != 3:
            return Frame("covered")
        bgr = fit_bgr(cv, bgr)
        gray = cv.cvtColor(cv.resize(bgr, (96, 72), interpolation=cv.INTER_AREA), cv.COLOR_BGR2GRAY)
        level, spread = cv.meanStdDev(gray)
        if level.item() < 26:
            return Frame("dark")
        if level.item() > 240 or spread.item() < 9 or cv.Laplacian(gray, cv.CV_32F).var() < 9:
            return Frame("covered")
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv.cvtColor(bgr, cv.COLOR_BGR2RGB))
        result = self.face.detect(image)
        count = len(result.face_landmarks)
        if count > 1:
            return Frame("multiple", faces=count)
        yaw_pitch, closed = None, False
        if count and result.facial_transformation_matrixes:
            m = result.facial_transformation_matrixes[0]
            yaw = degrees(atan2(-m[2, 0], hypot(m[2, 1], m[2, 2])))
            pitch = degrees(atan2(m[2, 1], m[2, 2]))
            yaw_pitch = (round(yaw, 2), round(pitch, 2))
            if result.face_blendshapes:
                blinks = [a.score for a in result.face_blendshapes[0]
                          if a.category_name in ("eyeBlinkLeft", "eyeBlinkRight")]
                closed = len(blinks) == 2 and min(blinks) >= .65
        people, phones, books = [], [], []
        for name, score, x, y, bw, bh in self._detections(image):
            box = Box(x/image.width, y/image.height, bw/image.width, bh/image.height, round(score, 4))
            # A broad low-confidence box may cover furniture or the whole scene.
            if name == "person" and score >= .50 and box.w*box.h >= .05:
                people.append(box)
            elif name == "cell phone" and score >= .32 and min(bw, bh) >= 10:
                phones.append(box)
            elif name == "book" and score >= .32:
                books.append(box)
        if len(people) > 1:
            return Frame("multiple", faces=count, people=len(people))
        phone = max(phones, key=lambda p: p.score, default=None)
        # Live tracking can recover a missed phone via the hand crop. Public replays
        # and offline evaluations always retain their original full-frame checks.
        hand_result = ()
        if not live or phone is not None or tracking:
            hand_result = self.hands.detect(image).hand_landmarks
        ambiguous = len(phones) > 1
        checked = False
        if (local_check and count and hand_result and not ambiguous and not books
                and (not phone or phone.score < .58) and image.width != image.height):
            checked = True
            candidates = self._near_hands(image, hand_result)
            if len(candidates) > 1:
                ambiguous = True
            elif candidates and (not phone or candidates[0].score > phone.score):
                refined = candidates[0]
                if phone and not refined.contains(*phone.center, .25) and not phone.contains(*refined.center, .25):
                    ambiguous = True
                else:
                    phone = refined
        if phone and any(book.contains(*phone.center) and book.score >= phone.score for book in books):
            ambiguous = True
        contact = bool(phone and any(touches(phone, hand) for hand in hand_result))
        upright = bool(phone and phone.h*image.height > 1.15*phone.w*image.width)
        return Frame("ok", count, len(people), yaw_pitch, closed, len(hand_result), phone,
                     contact, upright, bool(books), ambiguous, checked)
