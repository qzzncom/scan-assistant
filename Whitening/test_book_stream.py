"""Session-level replay tests. No camera, screen access, or network."""
from pathlib import Path
import tempfile
import unittest

import cv2 as cv
import numpy as np

from book_geometry import Page
from book_stream import Stream
from test_book_match import form


class Plans:
    """Isolate camera scheduling and history from model accuracy."""
    def __init__(self):
        self.obstruction = False
        self.miss = False
        self.calls = 0

    def preview(self, frame, layout):
        segments = 2 if layout == 'book' else 1
        pages = []
        for i in range(segments):
            x, y = i/segments, (i+1)/segments
            grid = np.float32([[[x,0],[y,0]],[[x,1],[y,1]]])
            h, w = frame.shape[:2]
            pages.append(Page(grid, (h/max(h,w), w/segments/max(h,w)),
                              '请移开手指' if self.obstruction else ''))
        return pages

    def detect(self, frame, layout):
        self.calls += 1
        if self.miss:
            self.miss = False
            return []
        return self.preview(frame, layout)


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.events = []
        self.plans = Plans()
        self.stream = Stream(self.dir.name, lambda **event: self.events.append(event), self.plans)
        self.addCleanup(self.stream.close)
        self.clock = 0

    def feed(self, img, n=6, focus=False, layout='book'):
        jpeg = cv.imencode('.jpg', img, [1,96])[1].tobytes()
        for _ in range(n):
            self.clock += .155
            self.stream.frame(dict(time=self.clock, rotation=0, longest=max(img.shape),
                                   mode='gray', layout=layout, focus=focus), jpeg)
        self.stream.barrier()
        errors = [e['message'] for e in self.events if e['type']=='error']
        self.assertFalse(errors, errors)

    def pages(self):
        return [(e['id'],e['replaced']) for e in self.events if e['type']=='page']

    def test_stationary_turn_one_side_flip_back(self):
        a,b,c = form(1),form(2),form(3)
        self.plans.miss = True
        self.feed(np.hstack([a,b]))
        self.assertEqual(self.plans.calls, 2)
        self.feed(np.hstack([a,b]), 9)
        self.assertEqual(self.pages(), [('0001', False),('0002',False)])
        self.feed(np.zeros_like(a), 2)
        self.feed(np.hstack([a,c]))
        self.feed(np.zeros_like(a), 2)
        self.feed(np.hstack([a,b]))
        self.assertEqual(self.pages(), [('0001',False),('0002',False),('0003',False)])
        self.assertEqual(cv.imread(str(Path(self.dir.name)/'0001.jpg')).shape, a.shape)
        self.assertEqual(len(list((Path(self.dir.name)/'原片').glob('*.jpg'))),2)

    def test_focus_motion_and_occlusion(self):
        page = form(2)
        self.feed(page, focus=True, layout='single')
        for _ in range(4):
            self.feed(page, 1)
            self.feed(np.roll(page, 80, axis=1), 1)
        self.plans.obstruction = True
        self.feed(page)
        self.assertFalse(self.pages())
        self.assertEqual(self.plans.calls,0)

    def test_best_frame_replaces_without_increment(self):
        page = form(4)
        self.feed(cv.GaussianBlur(page, (0,0), 2.7), layout='single')
        self.assertEqual(self.pages(), [('0001',False)])
        self.feed(page, 14, layout='single')
        self.assertEqual(self.pages(), [('0001',False),('0001',True)])
        self.assertEqual(len(list(Path(self.dir.name).glob('*.jpg'))),1)
        self.assertEqual(len(list((Path(self.dir.name)/'原片').glob('*.jpg'))),2)


if __name__ == '__main__':
    unittest.main()
