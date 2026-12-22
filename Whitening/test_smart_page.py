import unittest
import cv2 as cv
import numpy as np
from smart_page import guides, ink_ratio, margin_mask, scan, straighten


class SmartPageTests(unittest.TestCase):
    def test_shaded_page_and_faint_marks(self):
        gray = np.tile(np.linspace(125, 225, 900).astype('uint8'), (1200, 1))
        gray[101:104, 300:335] -= 10
        gray[400:403, 710:713] -= 125
        def render(strength, strong):
            return scan(cv.cvtColor(gray, cv.COLOR_GRAY2RGB), automatic=False, flatten=True,
                        strength=strength, strong=strong)[0]
        ink = render(0, True)
        print_mode = render(1, True)
        pencil = render(1, False)
        self.assertEqual(gray.shape, ink.shape)
        self.assertLess(np.ptp(ink[700, 100:800]), 3)
        self.assertLess(ink[102, 315], 245)
        self.assertLess(pencil[102, 315], print_mode[102, 315])
        self.assertLess(print_mode[401, 711], 100)
        self.assertTrue(np.array_equal(print_mode, render(1, True)))

    def test_dark_edge_without_eraser_strip(self):
        g = np.full((1200, 900), 206, 'uint8')
        g[:24] = 55
        g[122:126, 24:30] = 35
        mask = margin_mask(cv.cvtColor(g, cv.COLOR_GRAY2RGB), g)
        self.assertTrue(mask[4, 500])
        self.assertFalse(mask[124, 27])

    def test_adaptive_rows(self):
        for count in (5, 12):
            gray = np.full((1600, 1100), 195, 'uint8')
            for row in np.linspace(140, 1450, count):
                for x in range(120, 980, 22):
                    y = round(row+46*(x/1100-.5)**2+9*(x/1100-.5))
                    cv.rectangle(gray, (x,y), (x+12,y+22), 35, 2)
            ink = ink_ratio(gray)
            lines = guides(ink)
            self.assertEqual(len(lines), count)
            fixed, changed = straighten(ink, lines)
            self.assertTrue(changed)
            self.assertLess(np.median(np.abs(np.array(guides(fixed))[:,0])), 9)

    def test_no_fit_for_sparse_page(self):
        gray = np.full((64, 83), 220, 'uint8')
        self.assertEqual(guides(ink_ratio(gray)), [])
        self.assertFalse(straighten(gray, [])[1])

    def test_sharpened_halos_do_not_turn_gaps_gray(self):
        from book_geometry import enhance
        gray = np.full((1200, 940), 199, np.uint8)
        for y in range(150, 1050, 60):
            for x in range(50, 850, 40):
                gray[y:y+26, x-3:x+8] = 254
                gray[y:y+26, x:x+5] = 16
        # A one-pixel pencil stroke and a dot near print must remain distinct.
        gray[162, 61:80] = 168
        gray[170:173, 61:64] = 90
        ink = ink_ratio(gray)
        self.assertLess(ink[155, 59], .023)
        self.assertGreater(ink[162, 65], .12)
        self.assertGreater(ink[171, 62], .45)
        rgb = cv.cvtColor(gray, cv.COLOR_GRAY2RGB)
        single, _ = scan(rgb, automatic=False, flatten=False, strength=.7, strong=True)
        for result in [single, enhance(rgb, 'bw'), enhance(rgb, 'gray')]:
            self.assertGreaterEqual(result[155, 59], 249)
            self.assertLess(result[155, 52], 65)
            self.assertLess(result[171, 62], 165)

    def test_dense_ink_and_tiny_selections_are_finite(self):
        for shape in [(2, 3), (600, 450)]:
            gray = np.full(shape, 220, np.uint8)
            gray[:, ::2] = 0
            ink = ink_ratio(gray)
            self.assertEqual(ink.shape, gray.shape)
            self.assertTrue(np.isfinite(ink).all())
