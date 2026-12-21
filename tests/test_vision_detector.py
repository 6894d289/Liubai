"""Offline detector contract tests using synthetic boxes and a local CPU session."""
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from adapters.vision import Vision, _YoloX
from tools import vision_assets as assets


class DetectorAssetsTests(TestCase):
    def test_three_pinned_assets_checked_offline(self):
        with TemporaryDirectory() as folder, patch("tools.vision_assets.urlopen") as download:
            directory = Path(folder)
            pins = {}
            for name in ("face_landmarker.task", "hand_landmarker.task", "yolox_tiny.onnx"):
                raw = name.encode()
                (directory / name).write_bytes(raw)
                pins[name] = ("unused", sha256(raw).hexdigest())
            self.assertEqual(set(assets.MODELS), set(pins))
            with patch.dict(assets.MODELS, pins):
                self.assertEqual(assets.check(directory=directory), assets.TINY_ORT)
                (directory / "yolox_tiny.onnx").write_bytes(b"bad")
                with self.assertRaises(ValueError):
                    assets.check(directory=directory)
                (directory / "yolox_tiny.onnx").unlink()
                with self.assertRaises(FileNotFoundError):
                    assets.check(directory=directory)
                download.assert_not_called()


@skipUnless(find_spec("numpy") and find_spec("cv2"), "requires the local vision environment")
class YoloXTests(TestCase):
    @skipUnless(find_spec("onnxruntime") and (assets.DIR / assets.WEIGHTS).is_file(),
                "CPU runtime or public Tiny model is not installed")
    def test_installed_cpu_session_with_constant_input(self):
        with Vision() as vision:
            self.assertEqual(vision.detector, assets.TINY_ORT)
            self.assertEqual(vision.detector_label, "YOLOX-Tiny (ONNX Runtime CPU)")
            model = vision.objects
            self.assertEqual(model.session.get_providers(), ["CPUExecutionProvider"])
            self.assertEqual(model.session.get_inputs()[0].shape, [1, 3, 416, 416])
            self.assertFalse(hasattr(model, "net"))

    @staticmethod
    def _decode_squares(*squares, label=67):
        import cv2
        import numpy as np

        detector = _YoloX.__new__(_YoloX)
        detector.cv, detector.np = cv2, np
        detector.grid = np.zeros((len(squares), 2))
        detector.stride = np.array([[side] for _, side, _ in squares])
        rows = np.zeros((len(squares), 85))
        for row, (left, side, score) in zip(rows, squares):
            row[:2] = [left / side + .5, .5]
            row[4], row[5+label] = 1., score
        return list(detector._decode(rows, 1., 100, 100))

    def test_nested_phones_keep_higher_score_regardless_of_size(self):
        self.assertEqual(self._decode_squares((0, 40, .4), (10, 20, .9)),
                         [("cell phone", .9, 10, 0, 20, 20)])
        self.assertEqual(self._decode_squares((10, 20, .4), (0, 40, .9)),
                         [("cell phone", .9, 0, 0, 40, 40)])

    def test_containment_threshold_is_inclusive(self):
        # 13 of 20 columns overlap at offset 7, only 12 at offset 8.
        for label in (67, 73):
            self.assertEqual(len(self._decode_squares((0, 20, .9), (7, 40, .4), label=label)), 1)
            self.assertEqual(len(self._decode_squares((0, 20, .9), (8, 40, .4), label=label)), 2)

    def test_people_survive_70_percent_overlap_but_merge_at_90(self):
        self.assertEqual(len(self._decode_squares((0, 20, .9), (6, 40, .8), label=0)), 2)
        self.assertEqual(len(self._decode_squares((0, 20, .9), (3, 40, .8), label=0)), 2)
        self.assertEqual(self._decode_squares((0, 20, .9), (2, 40, .8), label=0),
                         [("person", .9, 0, 0, 20, 20)])

    def test_side_by_side_phones_remain_distinct(self):
        self.assertEqual(self._decode_squares((20, 20, .4), (0, 20, .9)),
                         [("cell phone", .9, 0, 0, 20, 20),
                          ("cell phone", .4, 20, 0, 20, 20)])

    def test_letterbox_bgr_and_per_class_nms(self):
        import cv2
        import numpy as np

        detector = _YoloX.__new__(_YoloX)
        detector.cv, detector.np = cv2, np
        detector.grid = np.zeros((5, 2), dtype=np.float32)
        detector.stride = np.full((5, 1), 8, dtype=np.float32)
        rows = np.zeros((5, 85), dtype=np.float32)
        rows[:, :5] = [10, 8, np.log(4), np.log(6), .9]
        for i, label in enumerate((0, 67, 67, 73, 2)):
            rows[i, 5+label] = .95 if i != 2 else .8
        # A stronger unrelated class must win before filtering to the three allowed classes.
        rows[4, 5+67] = .85
        rows[4, 0] += 20
        detector._forward = Mock(return_value=rows[None])
        results = list(detector.detect(np.full((104, 208, 3), (1, 2, 3), dtype=np.uint8)))
        blob = detector._forward.call_args.args[0]
        self.assertEqual(blob.shape, (1, 3, 416, 416))
        self.assertEqual(blob[0, :, 0, 0].tolist(), [3., 2., 1.])
        self.assertEqual(blob[0, :, 208, 0].tolist(), [114.]*3)
        self.assertCountEqual([row[0] for row in results], ["person", "cell phone", "book"])
        for _, score, x, y, w, h in results:
            self.assertAlmostEqual(score, .855, places=5)
            np.testing.assert_allclose([x,y,w,h], [32,20,16,24], atol=.001)
