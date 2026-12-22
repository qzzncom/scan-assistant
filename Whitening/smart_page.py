"""Single-sheet UVC scan. Fit text guides on the current page, never on a template."""
from locale_text import tr
from pathlib import Path
import os

import cv2 as cv
import numpy as np


def locate(rgb):
    # Always supply the bundled manifest. Scanning must not fetch anything.
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    from flattener.scan.pipeline import Scanner, ScanOptions
    path = Path(__file__).with_name('Models') / 'manifest.json'
    scanner = Scanner.load(path, backend='onnx', device='cpu')
    pages = scanner.scan_pages(rgb, ScanOptions(pages=1))
    if len(pages) != 1:
        raise ValueError(tr("无法确认单页范围，请改用手动框选"))
    page = pages[0]
    if (page.used_fallback or page.image is None or page.plan is None
            or page.plan.grid is None or not np.isfinite(page.plan.grid).all()
            or min(page.image.shape[:2]) < 64 or page.image.size > rgb.size * 3):
        raise ValueError(tr("无法确认纸边，请拍全一张纸或改用手动框选"))
    flags = {r.code for r in page.reasons}
    notes = [tr("已识别纸边并展平")]
    if 'page_cut_off' in flags or 'page_fills_frame' in flags:
        notes.append(tr("纸边靠近画面边缘，请核对四周"))
    elif flags:
        notes.append(tr("请核对方向和纸边"))
    return page.image, notes


def ink_ratio(gray):
    scale = np.clip(min(gray.shape) / 2100, .25, 2)
    k = max(7, round(25 * scale) | 1)
    bg = cv.morphologyEx(cv.GaussianBlur(gray, (3, 3), .65), cv.MORPH_CLOSE,
                         cv.getStructuringElement(cv.MORPH_ELLIPSE, (k, k)),
                         borderType=cv.BORDER_REPLICATE)
    bg = cv.GaussianBlur(bg, (0, 0), 5 * scale, borderType=cv.BORDER_REPLICATE)
    return 1 - (gray.astype('f') + 1) / (bg.astype('f') + 1)


def guides(ink):
    """Estimate residual tilt/bow only from long, well-supported rows of print."""
    h, w = ink.shape
    if min(h, w) < 320:
        return []
    mask = (ink > .23).astype('uint8')
    mx, my = round(.045*w), round(.04*h)
    mask[:my] = mask[-my:] = mask[:, :mx] = mask[:, -mx:] = 0
    joined = cv.morphologyEx(mask, cv.MORPH_CLOSE,
                             np.ones((max(1, round(w/420)) | 1, round(w/28) | 1), 'uint8'))
    _, labels, boxes, _ = cv.connectedComponentsWithStats(joined)
    fits = []
    for label, (x, y, width, height, _) in enumerate(boxes[1:], 1):
        if width < .43*w or not .004*w <= height <= .077*w:
            continue
        region = np.s_[y:y+height, x:x+width]
        ys, xs = np.where((labels[region] == label) & (mask[region] != 0))
        xs += x
        ys += y
        centers = []
        for start in range(x, x+width, max(1, round(w/40))):
            take = (xs >= start) & (xs < start+w*.052)
            if take.sum() < max(12, .000034*w*w) or np.ptp(xs[take]) < .032*w:
                continue
            centers.append(((xs[take].min()+xs[take].max()) / (2*w) - .5,
                            np.percentile(ys[take], (1.5, 98.5)).mean()))
        if len(centers) < 11:
            continue
        u, v = np.asarray(centers).T
        keep = np.ones(len(u), bool)
        for _ in range(3):
            fit = np.polyfit(u[keep], v[keep], 2)
            delta = np.abs(v - np.polyval(fit, u))
            keep = delta < max(.0013*w, 2.6*np.median(delta))
            if keep.sum() < 9:
                break
        if (keep.sum() >= 9 and np.ptp(u[keep]) > .38 and np.median(delta) < .002*w
                and abs(fit[0]) < .12*w and abs(fit[1]) < .075*w):
            fits.append(fit)
    return sorted(fits, key=lambda q: q[2])


def straighten(gray, lines):
    """Interpolate displacements, bounding local scaling and fixing page edges."""
    if len(lines) < 3:
        return gray, False
    h, w = gray.shape
    a, b, y = np.asarray(lines).T
    ok = ((np.abs(a-np.median(a)) < .04*w) & (np.abs(b-np.median(b)) < .022*w))
    if ok.sum() < 3 or np.ptp(y[ok]) < .18*h:
        return gray, False
    a, b, y = a[ok], b[ok], y[ok]
    u = np.linspace(-.5, .5, 129)
    v = np.linspace(0, h-1, 257)
    offsets = a[:, None]*u**2 + b[:, None]*u
    field = np.stack([np.interp(v, y, column) for column in offsets.T], axis=1)
    # Fade near frame edges so a tight manual selection cannot lose its borders.
    field *= np.minimum(1, np.minimum(v, h-1-v)/(.07*h))[:, None]
    field = cv.GaussianBlur(field.astype('f'), (1, 0), sigmaX=4, sigmaY=4)
    peak = np.max(np.abs(np.diff(field, axis=0))) * 256 / (h-1)
    field *= min(1, .15 / max(.001, peak))
    if np.max(np.abs(field)) < .5:
        return gray, False
    dy = cv.resize(field, (w, h), interpolation=cv.INTER_CUBIC)
    dy += np.arange(h, dtype='f')[:, None]
    xx = np.broadcast_to(np.arange(w, dtype='f'), (h, w))
    return cv.remap(gray, xx, dy, cv.INTER_LANCZOS4, borderMode=cv.BORDER_REPLICATE), True


def margin_mask(rgb, gray):
    # Only remove dark/chromatic paper-edge bands connected to the outside.
    # Do not erase a fixed strip or discard small isolated math symbols.
    h, w = gray.shape
    reference = np.median(gray[h//4:3*h//4:8, w//4:3*w//4:8])
    shade = cv.GaussianBlur(gray, (0, 0), max(2, min(w,h)/165))
    color = rgb[:, :, 2].astype('f') - rgb[:, :, 1]
    band = ((shade < reference*.56) | (cv.GaussianBlur(color, (0, 0), 5) > 15)).astype('uint8')
    band[round(h*.049):round(h*.951), round(w*.061):round(w*.939)] = 0
    _, labels = cv.connectedComponents(band)
    edges = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    return np.isin(labels, edges[edges != 0])


def scan(rgb, *, automatic, flatten, strength, strong):
    if not 0 <= strength <= 1:
        raise ValueError(tr("净白强度无效"))
    notes = []
    if automatic:
        rgb, notes = locate(rgb)
    gray = cv.cvtColor(rgb, cv.COLOR_RGB2GRAY)
    ink = ink_ratio(gray)
    if automatic:
        ink[margin_mask(rgb, gray)] = 0
    if flatten:
        ink, changed = straighten(ink, guides(ink))
        notes.append(tr("已按文字行校正") if changed else tr("未追加行校正"))
    soft = cv.GaussianBlur(ink, (0, 0), .55)
    soft += .13 * (soft - cv.GaussianBlur(soft, (0, 0), 1.4))
    # At 100% print mode, match the UVC proof. The conservative mode keeps
    # more low-contrast information. At zero, only normalize illumination.
    threshold = strength * (.089 if strong else .026)
    dark = 1 - strength * (.445 if strong else .32)
    normalized = np.clip((soft - threshold) / (dark - threshold), 0, 1)
    if strong and strength > .5:
        # Reduce weak, isolated show-through only in print mode. Keep dark dots,
        # connected strokes and punctuation near text even on a sparse page.
        size = max(3, round(min(gray.shape) / 44) | 1)
        support = cv.boxFilter((normalized > .24).astype('f'), -1,
                               (size, size), normalize=False)
        sparse = (support < max(4, size*size*.01)) & (normalized < .62)
        normalized[sparse] *= 2 * (1 - strength)
    return np.rint(255 * (1 - normalized)).astype('uint8'), notes
