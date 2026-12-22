"""On-device, per-page identity and quality for a continuous scanning session.

A layout hash is only used to shortlist candidates. A page can match only after
geometric alignment and a second check on the printed content inside the page.
"""
from locale_text import tr
from dataclasses import dataclass

import cv2 as cv
import numpy as np

_SIZE = (384, 512)


def _gray(bgr, size):
    interp = cv.INTER_AREA if max(bgr.shape[:2]) > max(size) else cv.INTER_LINEAR
    small = cv.resize(bgr, size, interpolation=interp)
    return small if small.ndim == 2 else cv.cvtColor(small, cv.COLOR_BGR2GRAY)


BLANK_PAGE = "blank_page"


def quality(bgr) -> tuple[float, str]:
    """Use the same spatial scale for every frame; score detail and lighting."""
    h, w = bgr.shape[:2]
    if min(w, h) < 16:
        return 0., tr("书页太小")
    scale = 640 / max(w, h)
    gray = _gray(bgr, (max(20, round(w*scale)), max(20, round(h*scale))))
    # Ignore the spine and the boundary between a page and the desk.
    my, mx = [max(1, round(d*.045)) for d in gray.shape]
    y = gray[my:-my, mx:-mx].astype('f')
    mid = cv.GaussianBlur(y, (0, 0), 1.)
    low = cv.GaussianBlur(y, (0, 0), 3.)
    signal = float(np.mean((y-low)**2)**.5)
    fine = float(np.mean((y-mid)**2)**.5)
    light = cv.resize(low, (12, 16), interpolation=cv.INTER_AREA)
    paper = float(np.median(light))
    if paper < 38:
        return 0., tr("光线太暗")
    if signal < .6 or (paper > 251 and signal < 1.6):
        return 0., BLANK_PAGE
    sharpness = fine / (signal + .5)
    if fine < .39 or sharpness < .17 or (signal < 3.0 and sharpness < .198):
        return 0., tr("画面模糊，请保持稳定")
    exposure = min(1., paper/180) * (1 - .24 * np.mean(y > 252))
    evenness = 1 - min(.35, float(np.std(light))/180)
    score = (min(.85, sharpness)*92 + min(19., signal)*1.2) * exposure * evenness
    return round(float(score), 3), ''


def better(newScore: float, oldScore: float) -> bool:
    """Small oscillations in focus or exposure must not rewrite the same page."""
    return newScore > oldScore + max(3., .13*oldScore)


@dataclass
class Descriptor:
    layout: np.ndarray
    phash: int
    points: np.ndarray
    features: np.ndarray
    ink: bytes
    sketch: np.ndarray
    norm: float


# Sixteen deterministic locality-sensitive hashes per SIFT descriptor. Count
# shared bins to find a page by glyphs even when the layout is reused throughout
# a book. The bitset costs 16 KiB/page. Only shortlisted pages need registration.
_PROJECTION = np.random.default_rng(782).normal(size=(128, 16*13)).astype('f')


def _sketch(features):
    vectors = features.astype('f')
    vectors -= vectors.mean(axis=1, keepdims=True)
    bits = (vectors @ _PROJECTION > 0).reshape(len(vectors), 16, 13)
    ids = (bits * (1 << np.arange(13))).sum(axis=2)
    ids += 8192*np.arange(16)
    bins = np.bincount(ids.ravel(), minlength=16*8192) > 0
    return np.packbits(bins), max(1., float(np.count_nonzero(bins)**.5))


def describe(bgr) -> Descriptor:
    gray = _gray(bgr, _SIZE)
    # Local division reduces the effect of shadows and exposure changes.
    bg = cv.GaussianBlur(gray, (0, 0), 3.5)
    dark = np.maximum((bg.astype('f')-gray)/np.maximum(bg, 45) - .015, 0)
    ink = np.uint8(np.clip(dark * (180 / max(.04, np.percentile(dark, 99))), 0, 255))
    ink[:15] = ink[-15:] = ink[:, :12] = ink[:, -12:] = 0
    layout = cv.resize(ink, (16, 20), interpolation=cv.INTER_AREA).astype('f')
    layout -= layout.mean()
    layout /= max(1., np.linalg.norm(layout))
    phash = int.from_bytes(np.packbits(cv.dct(layout)[:8, :8] > 0).tobytes(), 'big')
    keys, features = cv.SIFT_create(nfeatures=320, contrastThreshold=.02).detectAndCompute(ink, None)
    points = np.array([k.pt for k in keys], dtype='f').reshape(-1, 2)
    # OpenCV's SIFT bins are already quantized. The full-resolution image never
    # enters the session index. Only cache a compressed, illumination-free map.
    features = np.empty((0, 128), 'uint8') if features is None else np.uint8(features)
    data = cv.imencode('.jpg', ink, [cv.IMWRITE_JPEG_QUALITY, 87])[1].tobytes()
    return Descriptor(layout, phash, points, features, data, *_sketch(features))


def _image(desc):
    return cv.imdecode(np.frombuffer(desc.ink, 'uint8'), cv.IMREAD_GRAYSCALE)


def _registration(a, b):
    if min(len(a.features), len(b.features)) < 6:
        return None
    matches = cv.BFMatcher(cv.NORM_L2).knnMatch(a.features, b.features, k=2)
    pairs = [(u.queryIdx, u.trainIdx) for u, v in matches if u.distance < .78*v.distance]
    if len(pairs) < 6:
        return None
    i, j = np.array(pairs).T
    p, q = a.points[i], b.points[j]
    H, mask = cv.findHomography(p, q, cv.RANSAC, 3.5, maxIters=350)
    if H is None or mask.sum() < 6:
        return None
    corners = np.array([[[0., 0.], [384., 0.], [384., 512.], [0., 512.]]], 'f')
    movement = np.abs(cv.perspectiveTransform(corners, H)-corners)
    if not np.all(movement < 86):
        return None
    return H, int(mask.sum())


def _agreement(first, second):
    """Compare strokes rather than empty paper or the overall text layout."""
    def pool(x):
        return cv.resize(x, (20, 28), interpolation=cv.INTER_AREA)

    a = first[32:-32, 32:-32].astype('f')
    b = second[32:-32, 32:-32].astype('f')
    # Repeated table rules contribute many perfect matches. Exclude them
    # jointly after registration, so a small rotation doesn't change the mask.
    def rules(ink):
        return np.maximum(cv.morphologyEx(ink, cv.MORPH_OPEN, np.ones((1, 31), 'uint8')),
                          cv.morphologyEx(ink, cv.MORPH_OPEN, np.ones((31, 1), 'uint8')))

    lines = cv.dilate(np.maximum(rules(a), rules(b)), np.ones((3, 3), 'uint8')) > 30
    ruled = .025 < lines.mean() < .45
    if ruled:
        a[lines] = b[lines] = 0
    x, y = pool(a*a), pool(b*b)
    signal = np.maximum(x, y)
    useful = signal > max(60, np.percentile(signal, 95)*.08)
    if not useful.any():
        return 0.
    fine = (pool(a*b) / np.maximum(1, np.sqrt(x*y)))[useful]
    # On a repeated form most tiles agree almost exactly. Explicitly reject
    # clusters of different letters, even if just one line has been edited.
    typical = np.median(fine)
    changes = fine < typical - .17
    if ruled and np.ptp(np.percentile(fine, [10, 90])) > .3:
        return 0.
    if ((typical > .998 and fine.min() < .73)
            or (typical > .99 and (fine < typical-.11).sum() >= 3)
            or (typical > .91 and changes.mean() > .15)):
        return 0.
    if fine.mean() < .73:
        return 0.
    a, b = (cv.GaussianBlur(v, (0, 0), 1.) for v in (a, b))
    smooth = (pool(a*b) / np.maximum(1, np.sqrt(pool(a*a)*pool(b*b))))[useful]
    if smooth.mean() < .89 or (fine.mean() < .76 and smooth.mean() < .94):
        return 0.
    return float(.7*fine.mean() + .3*smooth.mean())


def _correct_bow(base, incoming):
    """A page can bend differently when turned back. Fit a smooth residual
    displacement field on a sparse grid, only for the comparison thumbnails."""
    x, y = np.meshgrid(np.arange(8, 384, 16), np.arange(8, 512, 16))
    p = np.stack((x, y), -1).astype('f').reshape(-1, 2)
    q, status, error = cv.calcOpticalFlowPyrLK(incoming, base, p, None,
                                              winSize=(29, 29), maxLevel=2)
    delta = q-p
    bad = ((status.ravel() == 0) | (error.ravel() > 26)
           | (np.max(np.abs(delta), axis=1) > 29))
    delta[bad] = 0
    weights = (~bad).astype('f').reshape(32, 24)
    shifts = cv.GaussianBlur(delta.reshape(32, 24, 2), (0, 0), 1.25)
    shifts /= np.maximum(.05, cv.GaussianBlur(weights, (0, 0), 1.25))[:, :, None]
    coords = cv.resize(shifts, _SIZE, interpolation=cv.INTER_CUBIC)
    coords[..., 0] += np.arange(_SIZE[0])
    coords[..., 1] += np.arange(_SIZE[1])[:, None]
    return cv.remap(base, coords, None, cv.INTER_LINEAR)


def _match(a, b, base):
    if a.ink == b.ink:
        return 1.
    incoming = _image(b)
    registration = _registration(a, b)
    if registration is None:
        # Sparse pages and blurry first captures may lack enough keypoints.
        shift, response = cv.phaseCorrelate(base.astype('f'), incoming.astype('f'))
        minimum = .45 if min(len(a.features), len(b.features)) > 120 else .08
        if response < minimum or max(map(abs, shift)) > 55:
            return 0.
        H = np.array([[1, 0, shift[0]], [0, 1, shift[1]], [0, 0, 1]], 'f')
        support = 0
    else:
        H, support = registration
    aligned = cv.warpPerspective(base, H, _SIZE)
    result = _agreement(aligned, incoming)
    if not result and support >= 28:
        result = _agreement(_correct_bow(aligned, incoming), incoming)
    # In a very low-contrast video frame compression can remove whole
    # letters. Accept it only with independent, strong evidence from phase,
    # corresponding landmarks and the registered ink, never from layout alone.
    if (not result and support >= 24 and min(base.mean(), incoming.mean()) < 4
            and np.vdot(a.layout, b.layout) > .82):
        _, response = cv.phaseCorrelate(base.astype('f'), incoming.astype('f'))
        similarity = float(cv.matchTemplate(aligned, incoming, cv.TM_CCORR_NORMED)[0, 0])
        if response > .55 and .62 < similarity < .93:
            result = similarity
    return result


class PageIndex:
    """Tracks the whole book, including earlier pages after a flip back."""

    def __init__(self):
        self._pages = {}

    def clear(self):
        self._pages.clear()

    def put(self, id: str, descriptor: Descriptor):
        self._pages[id] = descriptor

    def remove(self, id: str):
        self._pages.pop(id, None)

    def find(self, descriptor: Descriptor) -> str | None:
        if not self._pages:
            return None
        # Always check recently visible pages as well as the best layout matches.
        def rank(key):
            ref = self._pages[key]
            closeness = float(np.vdot(descriptor.layout, ref.layout))
            return closeness - (descriptor.phash ^ ref.phash).bit_count() / 100
        keys = sorted(self._pages, key=rank, reverse=True)[:5]
        if len(self._pages) > 5:
            def shared(key):
                ref = self._pages[key]
                bits = np.bitwise_count(ref.sketch & descriptor.sketch)
                return int(bits.sum()) / ref.norm
            for key in sorted(self._pages, key=shared, reverse=True)[:3]:
                if key not in keys:
                    keys.append(key)
        for key in list(self._pages)[-2:]:
            if key not in keys:
                keys.append(key)
        query = _image(descriptor)
        best, score = None, 0.
        for key in keys:
            similarity = _match(descriptor, self._pages[key], query)
            if similarity > score:
                best, score = key, similarity
                if score >= .996:
                    break
        return best
