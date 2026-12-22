import unittest

import cv2 as cv
import numpy as np

from book_match import PageIndex, better, describe, quality


def form(seed, changed_row=None):
    result = np.full((1230, 920, 3), 211, np.uint8)
    rng = np.random.default_rng(seed)
    for i in range(25):
        text = ''.join(str(k) for k in rng.integers(0, 10, size=15))
        if i == changed_row:
            text = '123457890765431'
        cv.putText(result, 'Line %02d   %s' % (i, text), (140, 145+40*i),
                   cv.FONT_HERSHEY_SIMPLEX, .76, (42, 42, 42), 2, cv.LINE_AA)
    for x in [125, 275, 625, 812]:
        cv.line(result, (x, 114), (x, 1114), (30, 30, 30), 2)
    for y in range(114, 1116, 40):
        cv.line(result, (125, y), (812, y), (30, 30, 30), 2)
    return result


class PageIndexTests(unittest.TestCase):
    def test_book_history_and_edits(self):
        index = PageIndex()
        sheets = [describe(form(seed)) for seed in range(14)]
        for i, page in enumerate(sheets):
            self.assertIsNone(index.find(page))
            index.put(str(i), page)
        # Revisit a pair after intervening pages. Only the right page changed.
        self.assertEqual(index.find(sheets[0]), '0')
        self.assertIsNone(index.find(describe(form(1, changed_row=7))))
        index.remove('1')
        self.assertIsNone(index.find(sheets[1]))
        index.put('1', sheets[0])
        self.assertIsNone(index.find(sheets[1]))
        index.clear()
        self.assertIsNone(index.find(sheets[0]))

    def test_jitter_rotation_lighting_and_repeated_layout(self):
        index = PageIndex()
        for i in range(12):
            index.put(str(i), describe(form(i)))
        page = form(3)
        h, w = page.shape[:2]
        matrix = cv.getRotationMatrix2D((w/2, h/2), 3, .97)
        matrix[:, 2] += [5, -5]
        rotated = cv.warpAffine(page, matrix, (w, h), borderMode=cv.BORDER_REPLICATE)
        self.assertEqual(index.find(describe(rotated)), '3')
        shaded = np.uint8(page * (.65+.35*np.arange(w)/w)[None, :, None])
        self.assertEqual(index.find(describe(shaded)), '3')
        self.assertEqual(index.find(describe(cv.convertScaleAbs(page, alpha=.81, beta=24))), '3')

    def test_quality_and_best_frame(self):
        page = form(2)
        blurred = cv.GaussianBlur(page, (0, 0), 2.7)
        best, error = quality(page)
        first, warning = quality(blurred)
        self.assertFalse(error)
        self.assertFalse(warning)
        self.assertTrue(better(best, first))
        self.assertFalse(better(first, best))
        self.assertFalse(better(best*1.02, best))
        index = PageIndex()
        index.put('p', describe(blurred))
        self.assertEqual(index.find(describe(page)), 'p')
        self.assertTrue(quality(np.full_like(page, 255))[1])
        self.assertTrue(quality(np.zeros_like(page))[1])
        self.assertTrue(quality(cv.GaussianBlur(page, (0, 0), 11.))[1])

    def test_low_contrast_and_sparse_page(self):
        page = form(6)
        faint = cv.convertScaleAbs(page, alpha=.32, beta=118)
        index = PageIndex()
        index.put('a', describe(faint))
        self.assertEqual(index.find(describe(page)), 'a')
        self.assertIsNone(index.find(describe(form(9))))
        self.assertIsNone(index.find(describe(np.zeros((300, 400), np.uint8))))


if __name__ == '__main__':
    unittest.main()
