"""Regression tests for the offline scan planner and high-resolution resampling."""
import unittest

import cv2 as cv
import numpy as np

from book_geometry import BookGeometry, Page, _occluded, _verified_fold, enhance


def frame(count):
    img = np.full((544, 960, 3), 62, 'uint8')
    for i in range(count):
        w = min(820//count, 300)
        x = 40+(w+20)*i
        h = min(round(w*1.414), 450)
        img[50:50+h, x:x+w] = 228
        for y in range(90, 50+h-15, 30):
            cv.putText(img, f'Line {i} text', (x+10, y), cv.FONT_HERSHEY_SIMPLEX,
                       .53, (20, 20, 20), 1, cv.LINE_AA)
    return img


class GeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BookGeometry()

    def test_empty_frames(self):
        for level in (0, 60, 128, 255):
            img = np.full((480, 640, 3), level, 'uint8')
            self.assertEqual(self.engine.preview(img, 'auto'), [])
            self.assertEqual(self.engine.detect(img, 'book'), [])

    def test_reading_order_and_full_size(self):
        img = frame(3)
        for fn in (self.engine.preview, self.engine.detect):
            pages = fn(img, 'auto')
            self.assertEqual(len(pages), 3)
            centers = [np.mean(np.array(p.outline)[:, 0]) for p in pages]
            self.assertTrue(np.all(np.diff(centers) > .2))
            bigger = cv.resize(img, None, fx=2, fy=2)
            for p in pages:
                self.assertFalse(p.blocked)
                small = p.render(img)
                full = p.render(bigger)
                self.assertTrue(all(abs(a-2*b) <= 1 for a, b in zip(full.shape[:2], small.shape[:2])))
                self.assertEqual(full.shape[2], 3)

    def test_book_never_collects_as_single(self):
        pages = self.engine.detect(frame(1), 'book')
        self.assertTrue(len(pages) == 2 or not pages or all(p.blocked for p in pages))

    def test_occlusion_and_shadow(self):
        paper = np.full((540, 360, 3), 215, 'uint8')
        for y in range(40, 490, 30):
            cv.putText(paper, 'Printed text', (35, y), cv.FONT_HERSHEY_SIMPLEX,
                       .6, (38, 38, 38), 1, cv.LINE_AA)
        shade = np.linspace(.6, 1, 360)[None, :, None]
        self.assertFalse(_occluded(np.uint8(paper*shade)))
        for bgr in ((85, 110, 164), (61, 61, 61)):
            hand = paper.copy()
            cv.ellipse(hand, (156, 507), (35, 105), -14, 0, 360, bgr, -1)
            self.assertTrue(_occluded(hand))

    def test_secondary_fold_requires_two_pages_and_a_spine(self):
        sheet = np.full((540, 760, 3), 212, 'uint8')
        sheet[:, 368:374] = 120
        self.assertIsNone(_verified_fold(sheet))
        for i, x in enumerate((40, 410)):
            for y in range(35, 500, 25):
                cv.putText(sheet, 'A line of print', (x, y), cv.FONT_HERSHEY_SIMPLEX,
                           .7, (110, 110, 110), 1, cv.LINE_AA)
            if i == 0:
                self.assertIsNone(_verified_fold(sheet))
        self.assertAlmostEqual(_verified_fold(sheet), .49, delta=.025)

    def test_grid_works_on_the_original_pixels(self):
        xx, yy = np.meshgrid(np.linspace(0, 1, 31), np.linspace(0, 1, 45))
        page = Page(np.stack([xx, yy], axis=-1), (.5, 1))
        im = np.random.default_rng(1).integers(0, 256, size=(300, 600, 3), dtype='uint8')
        self.assertTrue(np.array_equal(page.render(im), im))

    def test_enhancement(self):
        paper = np.full((660, 440, 3), 190, 'uint8')
        paper[420:520, 100:200] = 18
        for y in range(55, 390, 24):
            cv.line(paper, (40, y), (380, y), (175, 175, 175), 1)
        self.assertTrue(np.array_equal(enhance(paper, 'color'), paper))
        for mode in ('gray', 'bw'):
            out = enhance(paper, mode)
            self.assertEqual(out.shape, paper.shape[:2])
            self.assertLess(out[480, 157], 65)
            self.assertGreater(int(out[66, 160])-int(out[55, 160]), 15)
            # On a page with only low-contrast print apply stronger gain.
            faint = enhance(paper[:400], mode)
            self.assertGreater(int(faint[66, 160])-int(faint[55, 160]), 50)


class ManualGeometryTests(unittest.TestCase):
    def test_keep_unconfirmed_sides_and_interior_warp(self):
        from book_geometry import _constrain_manual
        x, y = np.meshgrid(np.linspace(0, 1, 31), np.linspace(0, 1, 45))
        grid = np.stack([.1 + .8*x, .1 + .8*y + .014*np.sin(x*np.pi)], axis=-1)
        page = Page(grid, (.8, .5))
        image = np.full((720, 480, 3), 210, np.uint8)
        image[:, 42:46] = 15  # a printed rule is not a desk
        fixed = _constrain_manual(page, image, image.shape)
        self.assertEqual(fixed.render(image).shape, image.shape)
        np.testing.assert_allclose(fixed.grid[[0, -1], :, 1], [[0]*31, [1]*31])
        np.testing.assert_allclose(fixed.grid[:, [0, -1], 0], [[0, 1]]*45)
        self.assertGreater(np.ptp(fixed.grid[22, :, 1]), .008)
        image[:, :48] = 55
        fixed = _constrain_manual(page, image, image.shape)
        np.testing.assert_allclose(fixed.grid[:, 0, 0], .1)
        np.testing.assert_allclose(fixed.grid[:, -1, 0], 1.)
        self.assertEqual(fixed.render(image).shape[:2], (720, 432))

    def test_manual_a4_renders_to_the_edges(self):
        x, y = np.meshgrid(np.linspace(0, 1, 31), np.linspace(0, 1, 45))
        page = Page(np.stack([x, y], axis=-1), (.8, 1.))
        im = np.full((480, 600, 3), 180, np.uint8)
        im[:6] = im[-6:] = im[:, :6] = im[:, -6:] = 32
        for orientation, size in [('portrait', (600, 424)), ('landscape', (424, 600))]:
            image = page.render(im, a4=orientation)
            self.assertEqual(image.shape[:2], size)
            self.assertLess(image[[1, -2]].max(), 50)
            self.assertLess(image[:, [1, -2]].max(), 50)

    def test_paper_haze_preserves_faint_line_dot_and_graphics(self):
        gray = np.full((720, 540), 209, 'uint8')
        gray[90:96, 90:420] -= 6
        gray[162, 90:402] -= 16
        gray[230:233, 113:116] -= 43
        gray[351:376, 51:494] = 30
        gray[445:470, 51:494] = 30
        paper = cv.cvtColor(gray, cv.COLOR_GRAY2BGR)
        for mode in ('gray', 'bw'):
            result = enhance(paper, mode)
            self.assertGreater(result[92, 240], 248)
            self.assertLess(result[162, 199], 239)
            self.assertLess(result[231, 114], 210)
            self.assertLess(result[359, 85], 100)
