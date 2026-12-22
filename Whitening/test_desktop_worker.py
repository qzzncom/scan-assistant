"""Synthetic, hardware-free tests for the Windows/Linux image adapter."""

import tempfile
import unittest
from pathlib import Path

import cv2 as cv
import numpy as np
from desktop_worker import Desktop, process_page, write_exclusive


class PortableTests(unittest.TestCase):
    def setUp(self):
        self.paper = np.full((300, 400, 3), 220, np.uint8)
        cv.line(self.paper, (95, 100), (165, 100), (15, 15, 15), 3)
        self.cfg = dict(
            prefs=dict(
                cropEnabled=True,
                cropAlgorithm="manual",
                enhancement="none",
                flatEnabled=False,
                lockManualCropToA4=False,
                smartFlatten=False,
                smartStrength=0.5,
                smartTone="soft",
                whiteningTone="soft",
                whiteningStrength=0.5,
                textDeskew=False,
            ),
            box=[0.1, 0.2, 0.5, 0.4],
            turn=0,
        )

    def test_manual_ratio_only_when_locked(self):
        self.assertEqual(process_page(self.paper, self.cfg).shape[:2], (120, 200))
        self.cfg["prefs"]["lockManualCropToA4"] = True
        h, w = process_page(self.paper, self.cfg).shape[:2]
        self.assertAlmostEqual(w / h, 297 / 210, delta=0.01)

    def test_mask_and_output_extent(self):
        self.cfg["prefs"]["cropAlgorithm"] = "freehand"
        self.cfg["outline"] = [[0.1, 0.1], [0.8, 0.1], [0.1, 0.8]]
        result = process_page(self.paper, self.cfg)
        self.assertEqual(result.shape[:2], (210, 280))
        self.assertTrue((result[-1, -1] == 255).all())
        self.assertLess(result.min(), 30)

    def test_whitening_keeps_ink(self):
        with tempfile.TemporaryDirectory() as root:
            reference = Path(root) / "白纸.jpg"
            reference.write_bytes(
                cv.imencode(".jpg", np.full_like(self.paper, 220))[1].tobytes()
            )
            self.cfg["reference"] = str(reference)
            self.cfg["flat"] = str(reference)
            for style in (
                "whiteEstimated",
                "whiteReference",
                "smartPage",
                "autoPaper",
                "homework",
                "scan",
            ):
                self.cfg["prefs"]["enhancement"] = style
                out = process_page(self.paper, self.cfg)
                self.assertLess(out.min(), 100, style)
                self.assertGreater(out.max(), 220, style)

    def test_existing_file_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as root:
            dest = Path(root) / "0001.jpg"
            write_exclusive(dest, b"one")
            with self.assertRaises(FileExistsError):
                write_exclusive(dest, b"two")
            self.assertEqual(dest.read_bytes(), b"one")

    def test_settling_rejects_moving_first_frame(self):
        class Camera:
            reads = 0

            def read(cam):
                cam.reads += 1
                return True, 255 - self.paper if cam.reads == 1 else self.paper

        d = Desktop()
        d.camera = Camera()
        self.assertTrue(np.array_equal(d.settled(), self.paper))
        self.assertGreaterEqual(d.camera.reads, 5)
