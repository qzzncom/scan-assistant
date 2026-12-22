"""Local continuous scan geometry. Preview and final plans use image-edge coordinates.

Page.grid maps a rectangle in reading order back to the (already camera-rotated)
frame. Retaining this small mesh lets the caller render the chosen full-resolution
frame directly without enlarging the low-resolution preview.
"""
from locale_text import tr
from dataclasses import dataclass
import os
from pathlib import Path

import cv2 as cv
import numpy as np
from flattener.scan import look
from flattener.scan.pipeline import Scanner, ScanOptions, homography_grid, split_grid
from flattener.scan.placement import dense_map

_WHITE = (255, 255, 255)


def a4_size(h, w, orientation):
    long = min(3508, max(h, w))
    short = max(1, round(long * 210 / 297))
    return (long, short) if orientation == 'portrait' else (short, long)


def stretch_a4(image, orientation):
    h, w = a4_size(*image.shape[:2], orientation)
    if (h, w) == image.shape[:2]:
        return image
    return cv.resize(image, (w, h), interpolation=cv.INTER_CUBIC)


def _corners(grid):
    return np.float32(grid[[0, 0, -1, -1], [0, -1, -1, 0]])


def _rectangle(w, h):
    return np.float32([[0, 0], [w, 0], [w, h], [0, h]])


def _lengths(quad):
    sides = np.linalg.norm(np.roll(quad, -1, axis=0)-quad, axis=1)
    return (sides[0]+sides[2])/2, (sides[1]+sides[3])/2


@dataclass
class Page:
    grid: np.ndarray
    # Output (height,width) divided by long side of the input frame.
    size: tuple
    blocked: str = ''
    manual: bool = False

    @property
    def outline(self):
        g = self.grid
        pts = np.concatenate([g[0], g[1:, -1], g[-1, -2::-1], g[-2:0:-1, 0]])
        return np.round(np.clip(pts, 0, 1), 5).tolist()

    def render(self, bgr, *, a4=None):
        h, w = bgr.shape[:2]
        oh, ow = (max(2, round(s * max(h, w))) for s in self.size)
        if a4:
            oh, ow = a4_size(oh, ow, a4)
        # A constrained selection never samples the desk beyond its bounds.
        # Replicate its outermost pixels for the cubic interpolation kernel.
        border = cv.BORDER_REPLICATE if self.manual or a4 else cv.BORDER_CONSTANT
        grid = self.grid * [w, h]
        if self.grid.shape[:2] == (2, 2):
            matrix = cv.getPerspectiveTransform(_corners(grid)-.5, _rectangle(ow, oh)-.5)
            return cv.warpPerspective(bgr, matrix, (ow, oh), flags=cv.INTER_CUBIC,
                                      borderMode=border, borderValue=_WHITE)
        xy = dense_map(grid, (oh, ow))
        xy -= .5
        return cv.remap(bgr, xy, None, cv.INTER_CUBIC, borderMode=border,
                        borderValue=_WHITE)


def _page_from_quad(q, shape):
    h, w = shape[:2]
    ow, oh = _lengths(q)
    grid = q[[0, 1, 3, 2]].reshape(2, 2, 2) / [w, h]
    return Page(grid, (oh/max(h, w), ow/max(h, w)))


def _quads(mask, minimum, *, rectangular):
    """Approximate a segmentation boundary. Only accept independent sheets
    with a clearly rectangular outline, not connected patches of bright ink."""
    h, w = mask.shape
    contours = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]
    for contour in sorted(contours, key=cv.contourArea, reverse=True)[:12]:
        area = cv.contourArea(contour)
        if area < minimum*w*h:
            break
        hull = cv.convexHull(contour)
        perimeter = cv.arcLength(hull, True)
        quad = None
        for epsilon in (.012, .021, .032, .05, .08):
            poly = cv.approxPolyDP(hull, perimeter*epsilon, True)
            if len(poly) == 4:
                quad = poly[:, 0].astype('f')+.5
                break
        if quad is None:
            if rectangular:
                continue
            quad = cv.boxPoints(cv.minAreaRect(hull))
        if cv.contourArea(quad, oriented=True) < 0:
            quad = quad[::-1]
        q = np.roll(quad, -np.argmin(quad.sum(axis=1)), axis=0)
        a, b = _lengths(q)
        if min(a, b) < .25*max(a, b):
            continue
        if rectangular:
            if (not .92 < area/max(1, cv.contourArea(q)) < 1.09
                    or np.min(q) < 2 or np.min([w, h]-q) < 2
                    or cv.contourArea(q) < .78*a*b):
                continue
        yield q


def _sheets(gray):
    blurred = cv.GaussianBlur(gray, (7, 7), 2)
    _, binary = cv.threshold(blurred, 0, 255, cv.THRESH_BINARY | cv.THRESH_OTSU)
    return list(_quads(binary, .047, rectangular=True))


def _reading_order(quads):
    remaining = sorted(quads, key=lambda q: q[:, 1].mean())
    while remaining:
        first = remaining[0]
        baseline = first[:, 1].mean() + np.ptp(first[:, 1])*.42
        row = [q for q in remaining if q[:, 1].mean() <= baseline]
        yield from sorted(row, key=lambda q: q[:, 0].mean())
        remaining = remaining[len(row):]


def _occluded(image):
    """Reject a warm connected object entering through a page edge. Absolute
    skin colours alone would fire on wood, warm lighting and printed photos."""
    if min(image.shape[:2]) < 40:
        return False
    h, w = image.shape[:2]
    scale = 280 / max(h, w)
    small = cv.resize(image, (max(24, round(w*scale)), max(24, round(h*scale))),
                      interpolation=cv.INTER_AREA)
    h, w = small.shape[:2]
    y, cr, cb = cv.split(cv.cvtColor(small, cv.COLOR_BGR2YCrCb))
    ref = np.median(cr[h//5:4*h//5, w//5:4*w//5])
    skin = ((cr > max(138, ref+9)) & (cr < 184) & (cb > 72) & (cb < 132) &
            (y > 30) & (y < 245)).astype('uint8')
    skin = cv.morphologyEx(skin, cv.MORPH_OPEN, np.ones((3, 3), np.uint8))
    labels, stats = cv.connectedComponentsWithStats(skin)[1:3]
    # A wood table and dark colour fringing can touch the image border. Only
    # consider a connected object that actually intrudes into the page.
    interior = np.s_[round(.065*h):-round(.065*h), round(.065*w):-round(.065*w)]
    for i, (x, y0, a, b, n) in enumerate(stats[1:], 1):
        if n < h*w*.003 or n < a*b*.18:
            continue
        edge = min(x/w, y0/h, (w-x-a)/w, (h-y0-b)/h)
        if edge < .04 and min(a/w, b/h) > .048 and np.sum(labels[interior] == i) > .0016*w*h:
            return True

    # Also catch dark fingers, cool lighting and non-skin obstructions. A cast
    # shadow generally lacks the object's sharply defined interior boundary.
    dark = (y < np.median(y)*.79).astype('uint8')
    kernel = np.ones((5, 5), np.uint8)
    dark = cv.morphologyEx(dark, cv.MORPH_OPEN, kernel)
    labels, stats = cv.connectedComponentsWithStats(dark)[1:3]
    for i, (x, y0, a, b, n) in enumerate(stats[1:], 1):
        if (n < .009*h*w or min(a/w, b/h) < .135 or max(a/w, b/h) > .56 or
                min(x/w, y0/h, (w-x-a)/w, (h-y0-b)/h) > .04):
            continue
        edge = cv.morphologyEx((labels == i).astype('uint8'), cv.MORPH_GRADIENT,
                               np.ones((3, 3), np.uint8))
        gradient = cv.morphologyEx(y, cv.MORPH_GRADIENT, kernel)
        if np.median(gradient[edge != 0]) > 34:
            return True
    return False


def _preview_fold(frame, quad, layout):
    width, height = _lengths(quad)
    if width < 1.04*height:
        return None
    transform = cv.getPerspectiveTransform(quad, _rectangle(384, round(384*height/width)))
    pic = cv.warpPerspective(frame, transform, (384, round(384*height/width)))
    found = look.fold(cv.cvtColor(pic, cv.COLOR_BGR2RGB))
    # A persistent vertical change in paper brightness can also locate the
    # spine of a nearly blank book where look.fold has no text to compare.
    gray = cv.cvtColor(pic, cv.COLOR_BGR2GRAY).astype('f')
    rows = gray[len(gray)//10:-len(gray)//10]
    delta = rows[:, 4:] - rows[:, :-4]
    profile = np.mean(np.clip(delta, -10, 10), axis=0)
    x = 128 + np.argmax(np.abs(profile[128:252]))
    if abs(profile[x]) > 4.2:
        return (x+2)/384
    if found:
        return found['u']
    # In explicit book mode only this provisional contour uses the midpoint.
    # A capture will still need a fold verified by the full dewarping model.
    return .5 if layout == 'book' else None


def _verified_fold(image):
    """A secondary test on the whole rectified spread. Require all three:
    a persistent crease, a text valley at it, and texture on *both* pages.
    This still works on low-contrast colour overlays where look.fold misses.
    """
    h, w = image.shape[:2]
    if not 1.08 < w/h < 2.05 or min(h, w) < 80:
        return None
    small = cv.resize(image, (480, round(480*h/w)), interpolation=cv.INTER_AREA)
    lum = cv.cvtColor(small, cv.COLOR_BGR2GRAY).astype('f')[12:-12]
    steps = np.clip(lum[:, 4:]-lum[:, :-4], -12, 12)
    strokes = cv.blur(np.abs(np.diff(lum, axis=0)), (11, 1)).mean(0)
    sides = min(strokes[35:180].mean(), strokes[300:445].mean())
    if sides < .55:
        return None
    signed = np.abs(steps.mean(0))
    score = np.abs(steps).mean(0) + .25*signed - .5*strokes[2:-2]
    score -= np.abs(np.arange(len(score))-len(score)/2)*.03
    idx = 185 + np.argmax(score[185:290])
    if (signed[idx] < 3 or (np.abs(steps[:, idx]) > 4).mean() < .55
            or strokes[idx-6:idx+10].min() > .56*sides):
        return None
    return (idx+2.5)/480


def _split_quad(quad, fraction):
    a, b, c, d = quad
    top = a + (b-a)*fraction
    bottom = d + (c-d)*fraction
    return [np.array([a, top, bottom, d]), np.array([top, b, c, bottom])]


def _seam(gray, left, right):
    """Refine the book experiment's shared gutter using persistent gradients."""
    mid = (left[:, -1]+right[:, 0])*.5
    scale = np.linalg.norm(left[-1, 0]-left[0, 0])/650
    y = np.linspace(.08, .92, 180)
    base = np.column_stack([np.interp(y, np.linspace(0, 1, len(mid)), p) for p in mid.T])
    vec = np.mean(right[:, -1]-left[:, 0], axis=0)
    vec /= np.linalg.norm(vec)+1e-6
    blurred = cv.GaussianBlur(gray.astype('f'), (0, 0), max(.8*scale, .7))
    candidates = []
    for slope in range(-20, 21, 2):
        offsets = np.arange(-36, 37) + slope*(y[:, None]-.5)
        xy = base[:, None, :] + offsets[:, :, None]*scale*vec
        z = cv.remap(blurred, xy.astype('f'), None, cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE)
        diff = z[:, 4:] - z[:, :-4]
        score = np.mean(np.minimum(np.abs(diff), 6), 0) + .28*np.abs(np.clip(diff, -5, 5).mean(0))
        texture = cv.blur(np.minimum(np.abs(diff), 24), (11, 1)).mean(0)
        score -= texture*.42 + np.abs(np.arange(-34, 35))*.036 + abs(slope)*.03
        j = int(np.argmax(score))
        candidates.append((score[j], j-34, slope))
    _, offset, slope = max(candidates)
    return mid + vec*scale*(offset + np.linspace(-.5, .5, len(mid))[:, None]*slope)


def _align(grid, seam, side):
    """Resample the mesh to the common gutter without pulling in facing text."""
    rows = grid if side == 0 else grid[:, ::-1]
    result = []
    for row, sp in zip(rows, seam):
        v = row[-1]-row[0]
        v /= np.linalg.norm(v)+1e-6
        p = row @ v
        inside = np.interp(sp @ v, p, np.arange(len(row)))
        stretch = np.clip((sp @ v-p[-1])/max(1, p[-1]-p[-2]), 0, 1.3)
        positions = np.linspace(0, inside+stretch, len(row))
        fit = np.column_stack([np.interp(positions, np.arange(len(row)), r) for r in row.T])
        fit += np.maximum(positions-len(row)+1, 0)[:, None]*(row[-1]-row[-2])
        result.append(fit)
    aligned = np.array(result)
    return aligned if side == 0 else aligned[:, ::-1]


def _block(pages, reason):
    for page in pages:
        page.blocked = reason
    return pages


def _outside_paper(gray, edge, axis, end):
    """Require visible desk from the predicted edge out to the selection border."""
    h, w = gray.shape
    samples = np.linspace(.08, .92, 61)
    points = np.column_stack([np.interp(samples, np.linspace(0, 1, len(edge)), v)
                              for v in edge.T])
    gap = np.abs(end - points[:, axis])
    sign = 1 if end else -1
    def sample(offsets):
        xy = np.repeat(points[:, None], offsets.shape[1], axis=1)
        xy[:, :, axis] += sign * offsets
        return cv.remap(gray, np.float32(xy * [w, h] - .5), None,
                        cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE).astype('f')
    outer = sample(gap[:, None] * [.3, .52, .74, .94])
    inner = sample(np.array([[-.012, -.021, -.032, -.045]]))
    # A dark printed rule or text near the edge is not a continuous backdrop.
    paper = np.percentile(inner, 70, axis=1)
    desk = np.percentile(outer, 80, axis=1)
    visible = (points[:, axis] - end) * -sign >= max(.008, 4 / (w if axis == 0 else h))
    return (visible & (paper - desk > np.maximum(27, paper * .18))).mean() >= .58


def _constrain_manual(page, bgr, full_shape):
    """Anchor unconfirmed sides to the box without discarding interior curvature."""
    gray = cv.cvtColor(bgr, cv.COLOR_BGR2GRAY)
    grid = page.grid.copy()
    confirmed = []
    for axis in (0, 1):
        mesh = grid if axis == 0 else grid.transpose(1, 0, 2)
        field = mesh[:, :, axis]
        t = np.linspace(0, 1, field.shape[1])
        for end in (0, 1):
            index = -1 if end else 0
            edge = page.grid[:, index] if axis == 0 else page.grid[index]
            trim = _outside_paper(gray, edge, axis, end)
            confirmed.append(trim)
            boundary = field[:, index].copy()
            target = np.clip(boundary, 0, 1) if trim else end
            # Fade corrections towards the centre. Limit the slope for large
            # corrections to avoid folding the mesh over a narrow selection.
            delta = target - boundary
            power = min(4., .65 / max(.01, np.abs(delta).max()))
            field += delta[:, None] * (1 - np.abs(t - end)) ** power
            field[:, index] = target
    dx = np.diff(grid, axis=1)[:-1]
    dy = np.diff(grid, axis=0)[:, :-1]
    if (np.any(dx[..., 0] <= 0) or np.any(dy[..., 1] <= 0)
            or np.any(dx[..., 0]*dy[..., 1] <= dx[..., 1]*dy[..., 0])):
        return None
    h, w = full_shape[:2]
    if all(confirmed):
        size = page.size
    elif any(confirmed):
        width, height = _lengths(_corners(grid * [w, h]))
        size = (height/max(h, w), width/max(h, w))
    else:
        size = (h/max(h, w), w/max(h, w))
    return Page(grid, size, manual=True)


class BookGeometry:
    """One scanner per scan session. preview() only uses the stateless ONNX gate;
    it may run concurrently with one call to detect(), which owns the plan cache."""
    def __init__(self):
        os.environ['HF_HUB_OFFLINE'] = '1'
        os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
        import onnxruntime
        onnxruntime.disable_telemetry_events()
        manifest = Path(__file__).with_name('Models') / 'manifest.json'
        self.scanner = Scanner.load(manifest, backend='onnx', device='cpu', cache_size=2)

    def _regions(self, bgr, layout):
        h, w = bgr.shape[:2]
        if min(h, w) < 64:
            return [], False
        gray = cv.cvtColor(bgr, cv.COLOR_BGR2GRAY)
        if np.ptp(gray) < 15:
            return [], False
        sheets = _sheets(gray) if layout != 'book' else []
        if (layout == 'auto' and len(sheets) >= 2) or (layout == 'sheets' and sheets):
            return list(_reading_order(sheets)), True
        gate = self.scanner.gate.predict_probability(cv.cvtColor(bgr, cv.COLOR_BGR2RGB))
        gate = cv.resize(gate, (w, h), interpolation=cv.INTER_LINEAR)
        regions = list(_quads((gate > .5).astype('uint8'), .082, rectangular=False))
        if not regions:
            return (sheets, True) if len(sheets) == 1 else ([], False)
        return regions[:1], False

    def _preview(self, bgr, layout):
        quads, sheets = self._regions(bgr, layout)
        if not quads:
            return [], sheets
        if not sheets and layout in ('auto', 'book'):
            # The long axis of a sideways spread runs top to bottom. The
            # full model determines reading order before accepting either page.
            width, height = _lengths(quads[0])
            if layout == 'book' and height > width * 1.04:
                quads[0] = np.roll(quads[0], -1, axis=0)
            fraction = _preview_fold(bgr, quads[0], layout)
            if fraction is not None:
                quads = _split_quad(quads[0], fraction)
        pages = [_page_from_quad(q, bgr.shape) for q in quads]
        if any(_occluded(p.render(bgr)) for p in pages):
            _block(pages, tr("请移开手指"))
        elif layout == 'book' and len(pages) != 2:
            _block(pages, tr("请拍全左右两页"))
        return pages, sheets

    def preview(self, bgr, layout='auto'):
        return self._preview(bgr, layout)[0]

    def manual_page(self, bgr):
        """Plan a single sheet strictly within the rotated selection."""
        h, w = bgr.shape[:2]
        scale = min(1., 1080 / max(h, w))
        low = cv.resize(bgr, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA) if scale < 1 else bgr
        pages = self._plans(low, False, manual=True)
        if not pages:
            # Same conservative four-corner fallback as independent sheets.
            sheets = _sheets(cv.cvtColor(low, cv.COLOR_BGR2GRAY))
            if len(sheets) == 1:
                pages = [_page_from_quad(sheets[0], low.shape)]
        if len(pages) != 1 or pages[0].blocked:
            return None
        page = pages[0]
        # Avoid mistaking a diagram or a small inset for the selected document.
        if cv.contourArea(np.float32(page.outline)) < .35:
            return None
        return _constrain_manual(page, low, bgr.shape)

    def _plans(self, bgr, split, *, manual=False):
        # Flattener checks absolute input dimensions. A reduced capture may be
        # smaller than these even though the separate source frame is 4K.
        if max(bgr.shape[:2]) < 900:
            factor = 900/max(bgr.shape[:2])
            bgr = cv.resize(bgr, None, fx=factor, fy=factor, interpolation=cv.INTER_CUBIC)
        rgb = cv.cvtColor(bgr, cv.COLOR_BGR2RGB)
        # Manual selections already have the user's rotation. Never snap an
        # unlocked sheet to a standard paper size, even if it is close to one.
        options = (ScanOptions(pages=1, passes=1, aspect='estimate', orient='none')
                   if manual else ScanOptions(pages='auto' if split else 1, passes=1))
        planned = self.scanner.plan(rgb, options)
        results = self.scanner.split(planned)
        if any(p.plan is None for p in results):
            return []
        h, w = bgr.shape[:2]
        pages = []
        for item in results:
            plan = item.plan
            grid = plan.grid if plan.grid is not None else homography_grid(plan.homography)
            grid = (grid+1)*.5
            if not np.isfinite(grid).all() or np.abs(grid-.5).max() > .62:
                return []
            flags = {r.code for r in planned.record.reasons + item.record.reasons}
            reason = tr("请移开遮挡物") if 'possible_occlusion' in flags else ''
            if ((grid < -.025) | (grid > 1.025)).mean() > .018:
                reason = tr("请拍全纸张边缘")
            size = tuple(v/max(h, w) for v in plan.output.size)
            if min(size) < .08 or max(size) > 1.6:
                return []
            pages.append(Page(grid, size, reason))
        if split and len(pages) == 1 and not pages[0].blocked:
            whole = pages[0]
            cut = _verified_fold(whole.render(bgr))
            if cut is not None:
                ratio = 2*cut-1
                oh, ow = whole.size
                pages = [Page(split_grid(whole.grid, -1, ratio), (oh, ow*cut)),
                         Page(split_grid(whole.grid, ratio, 1), (oh, ow*(1-cut)))]
        if len(pages) == 2:
            grids = [page.grid*[w, h] for page in pages]
            # Support all four camera orientations. Mesh rows on both halves
            # must point along the same reading direction toward the right page.
            advance = np.mean(grids[1]-grids[0], axis=(0, 1))
            for grid in grids:
                dx = np.mean(grid[:, -1]-grid[:, 0], axis=0)
                if dx @ advance < .7*np.linalg.norm(dx)*np.linalg.norm(advance):
                    return _block(pages, tr("书页方向不明确，请转至正向"))
            seam = _seam(cv.cvtColor(bgr, cv.COLOR_BGR2GRAY), *grids)
            for side, (g, page) in enumerate(zip(grids, pages)):
                aligned = _align(g, seam, side)
                width = np.linalg.norm(g[:, 0]-g[:, -1], axis=1).mean()
                ratio = np.linalg.norm(aligned[:, 0]-aligned[:, -1], axis=1).mean()/width
                if not .74 < ratio < 1.26:
                    return _block(pages, tr("请将书脊放平"))
                page.size = (page.size[0], page.size[1]*ratio)
                page.grid = aligned / [w, h]
        if any(_occluded(page.render(bgr)) for page in pages):
            return _block(pages, tr("请移开手指"))
        return pages

    def _orient_sheets(self, bgr, pages):
        # Keep physical reading order. A separately placed sheet can be rotated
        # independently of the rest, even when no spine model was needed.
        for page in pages:
            rgb = cv.cvtColor(page.render(bgr), cv.COLOR_BGR2RGB)
            result = self.scanner.orienter.predict(rgb)
            if result.accepted and result.k:
                page.grid = np.rot90(page.grid, result.k)
                if result.k % 2:
                    page.size = page.size[::-1]
        return pages

    def detect(self, bgr, layout='auto'):
        preview, sheets = self._preview(bgr, layout)
        if not preview or any(page.blocked for page in preview):
            return preview
        if sheets:
            # Independent flat sheets have measured corners. Unlike a spread,
            # changing one sheet must not change the crop of the other sheets.
            return self._orient_sheets(bgr, preview)
        pages = self._plans(bgr, layout in ('auto', 'book'))
        if not pages:
            if layout != 'book' and len(preview) == 1:
                sheets = _sheets(cv.cvtColor(bgr, cv.COLOR_BGR2GRAY))
                if len(sheets) == 1:
                    page = _page_from_quad(sheets[0], bgr.shape)
                    if (np.abs(page.grid-preview[0].grid).max() < .08 and
                            not _occluded(page.render(bgr))):
                        return self._orient_sheets(bgr, [page])
            return _block(preview, tr("纸边不明确，请拍全纸张"))
        if (layout == 'book' or len(preview) == 2) and len(pages) != 2:
            return _block(preview, tr("未确认书脊，请将两页放平"))
        return pages


def _ink_support(ink):
    """Attenuate low-contrast haze before sharpening, protecting narrow strokes."""
    # Measure before page-dependent gain, which can amplify paper noise 18x.
    fine = cv.GaussianBlur(ink, (0, 0), .60)
    field = cv.GaussianBlur(fine, (0, 0), 2.1)
    # Weak sharp ridges (including isolated decimal points) get a separate
    # route to full weight, even when the surrounding area is blank.
    ridge = cv.dilate(fine - field, np.ones((3, 3), np.uint8))
    support = np.maximum((fine - .013) / .062, (ridge - .008) / .021)
    np.clip(support, 0, 1, out=support)
    return support * support * (3 - 2 * support)


def enhance(bgr, mode):
    """No synthesized detail. All modes start with the full-resolution page."""
    if mode == 'color':
        return bgr.copy()
    gray = cv.cvtColor(bgr, cv.COLOR_BGR2GRAY)
    from smart_page import ink_ratio
    ink = ink_ratio(gray)
    # A local paper field alone flattens the interior of a solid black diagram
    # to white. Apply a floor based on the overall paper level to preserve it.
    floor = max(35, .46*np.percentile(gray[::4, ::4], 80))
    ink = np.maximum(ink, 1-gray.astype('f')/np.float32(floor))
    # Estimate contrast away from book edges. A low-contrast video frame
    # needs more gain than a native 4K scan; keep native camera noise bounded.
    h, w = ink.shape
    center = ink[h//12:h-h//12:2, w//12:w-w//12:2]
    contrast = float(np.percentile(center, 97))
    cap = 18 if max(h, w) < 1100 else 5
    gain = min(cap, max(1., .51/max(.01, contrast)))
    support = _ink_support(ink)
    if gain > 10:
        ink = cv.GaussianBlur(ink, (0, 0), .53)
    ink *= support
    ink += .45*(ink-cv.GaussianBlur(ink, (0, 0), 1.12))
    np.maximum(ink, 0, out=ink)
    # A soft shoulder increases faint ink contrast without clipping dark
    # strokes in grayscale. Black on white suppresses more show-through.
    ink *= gain/(1+(gain-1)*ink)
    if mode == 'gray':
        return np.uint8(np.clip(248*(1-ink) + 7*(1-support), 0, 255))
    if mode != 'bw':
        raise ValueError(tr("未知书页增强方式"))
    threshold = .016 + .027*min(1., contrast/.38)
    return np.uint8(np.clip(255-470*np.maximum(ink-threshold, 0), 0, 255))
