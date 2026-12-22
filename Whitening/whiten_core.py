"""Pure RGB float32 document normalization. No camera, file or UI operations."""
from dataclasses import dataclass, asdict
from time import perf_counter
import cv2
import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
BORDER = cv2.BORDER_REPLICATE

@dataclass(frozen=True)
class Params:
    target_white: float = 0.96
    epsilon: float = 1 / 255
    gain_max: float = 2.0
    analysis_long_side: int = 1024
    close_kernel_base: int = 41
    kernel_override: int | None = None
    sigma_ref_ratio: float = 0.008
    alpha: float | None = None
    tone_a: float | None = None
    tone_b: float | None = None

    def validate(self):
        for name in ('target_white', 'epsilon', 'gain_max', 'sigma_ref_ratio'):
            if not np.isfinite(getattr(self, name)) or getattr(self, name) <= 0:
                raise ValueError(f'{name} must be finite and positive')
        if self.target_white > 1 or self.epsilon > 1 or self.gain_max < 1:
            raise ValueError('target_white/epsilon <= 1 and gain_max >= 1 required')
        for name in ('analysis_long_side', 'close_kernel_base'):
            value = getattr(self, name)
            if not isinstance(value, int) or value < 5:
                raise ValueError(f'{name} must be an integer >= 5')
        if self.kernel_override is not None and (not isinstance(self.kernel_override, int)
                or self.kernel_override < 3 or self.kernel_override % 2 != 1):
            raise ValueError('kernel_override must be an odd integer >= 3')
        if self.alpha is not None and (not np.isfinite(self.alpha) or not 0 <= self.alpha <= 1):
            raise ValueError('alpha must be in [0,1]')
        if (self.tone_a is None) != (self.tone_b is None):
            raise ValueError('tone_a and tone_b must be supplied together')
        if self.tone_a is not None and not (0 <= self.tone_a < self.tone_b <= 1):
            raise ValueError('require 0 <= tone_a < tone_b <= 1')


def rgb_input(rgb):
    if not isinstance(rgb, np.ndarray) or rgb.dtype != np.float32:
        raise ValueError('input must be RGB float32')
    if rgb.ndim != 3 or rgb.shape[2] != 3 or min(rgb.shape[:2]) < 1:
        raise ValueError('input must have shape H,W,3')
    if not np.isfinite(rgb).all() or rgb.min() < 0 or rgb.max() > 1:
        raise ValueError('input must be finite and within [0,1]')
    return rgb


def rgb_luma(rgb):
    return np.asarray(rgb @ LUMA, dtype=np.float32)


def odd_ceil(value):
    n = int(np.ceil(value))
    return n if n % 2 else n + 1


def validated_kernel(value, shape, explicit=False):
    limit = min(shape[:2]) - 1
    if limit % 2 == 0:
        limit -= 1
    if limit < 5:
        raise ValueError('paper ROI is too small: both sides must be at least 6 pixels')
    k = odd_ceil(value)
    if explicit and k > limit:
        raise ValueError('kernel_override must be smaller than both analysis image sides')
    return min(k, limit)


def build_reference(frames, p=Params()):
    """Frames is N,H,W,3 float32; supports a disk-backed memmap for 4K bursts."""
    p.validate()
    if frames.ndim != 4 or len(frames) < 1:
        raise ValueError('reference requires one or more RGB frames')
    medians = []
    for frame in frames:
        rgb_input(frame)
        medians.append({'rgb': np.median(frame, axis=(0, 1)).tolist(),
                        'luma': float(np.median(rgb_luma(frame)))})
    f = np.empty(frames.shape[1:], dtype=np.float32)
    # Tile temporal median to bound extra working memory.
    for row in range(0, f.shape[0], 64):
        f[row:row+64] = np.median(frames[:, row:row+64], axis=0)
    y = rgb_luma(f)
    if float(np.median(y)) < 0.05:
        raise ValueError('white reference is too dark; recapture a blank white sheet')
    saturation = float(np.mean(np.any(f >= 254/255, axis=2)))
    warnings = []
    if saturation > 0.01:
        warnings.append('reference has >1% near-saturated pixels; recapture recommended')
    if len(frames) == 1:
        warnings.append('single-frame reference; temporal noise/stability not evaluated')
    levels = np.array([m['luma'] for m in medians])
    fluctuation = float(np.ptp(levels) / max(float(np.median(levels)), p.epsilon))
    if fluctuation > 0.02:
        warnings.append('reference brightness varies >2%; exposure/lighting may be unstable')
    sigma = max(2.0, p.sigma_ref_ratio * max(f.shape[:2]))
    field = cv2.GaussianBlur(f, (0, 0), sigma, borderType=BORDER)
    return field.astype(np.float32), {'sample_count': len(frames), 'frame_medians': medians,
        'brightness_relative_range': fluctuation, 'near_saturated_fraction': saturation,
        'sigma_ref': sigma, 'warnings': warnings}


def normalize_reference(rgb, field, p=Params()):
    p.validate(); rgb_input(rgb); rgb_input(field)
    if rgb.shape != field.shape:
        raise ValueError('reference must have identical dimensions and coordinates; resizing is forbidden')
    if float(np.median(rgb_luma(field))) < 0.05:
        raise ValueError('white reference field is too dark')
    uncapped = p.target_white / np.maximum(field, p.epsilon)
    gain = np.minimum(uncapped, p.gain_max).astype(np.float32)
    color = rgb * gain
    return rgb_luma(color), color, field, gain, np.any(uncapped > p.gain_max, axis=2)


def normalize_estimated(rgb, p=Params()):
    p.validate(); rgb_input(rgb)
    y = rgb_luma(rgb)
    h, w = y.shape
    scale = min(1., p.analysis_long_side / max(h, w))
    small = cv2.resize(y, (max(1, round(w*scale)), max(1, round(h*scale))), interpolation=cv2.INTER_AREA)
    ls = max(small.shape)
    k = validated_kernel(p.kernel_override if p.kernel_override is not None else max(5, p.close_kernel_base * ls / 1024),
                         small.shape, p.kernel_override is not None)
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8), borderType=BORDER)
    # OpenCV medianBlur uses BORDER_REPLICATE internally; float32 supports k=3,5.
    bg = cv2.medianBlur(bg.astype(np.float32), 5)
    bg = cv2.GaussianBlur(bg, (0, 0), max(2., 12 * ls / 1024), borderType=BORDER)
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR)
    uncapped = p.target_white / np.maximum(bg, p.epsilon)
    gain = np.minimum(uncapped, p.gain_max).astype(np.float32)
    return y * gain, rgb * gain[..., None], bg, gain, uncapped > p.gain_max


def checked_mask(mask, shape, name):
    a = np.asarray(mask, dtype=np.float32)
    if a.shape != shape or not np.isfinite(a).all() or a.min() < 0 or a.max() > 1:
        raise ValueError(f'{name} must have shape {shape} and values in [0,1]')
    return a


def allowed_mask(gray, capped, p=Params(), color=None, blank_mask=None, protect_mask=None):
    y = np.clip(gray, 0, 1)
    length = max(y.shape)
    r = gray / p.target_white
    dark_k = odd_ceil(max(1, 3 * length / 3000))
    dark = cv2.dilate((r < .985).astype(np.uint8), np.ones((dark_k, dark_k), np.uint8), borderType=BORDER).astype(bool)
    window = odd_ceil(max(5, .003 * length))
    mean = cv2.boxFilter(y, -1, (window, window), borderType=BORDER)
    variance = np.maximum(cv2.boxFilter(y*y, -1, (window, window), borderType=BORDER) - mean*mean, 0)
    excluded = dark | capped
    if color is not None:
        excluded |= np.ptp(np.clip(color, 0, 1), axis=2) >= .03
    if protect_mask is not None:
        excluded |= checked_mask(protect_mask, y.shape, 'protect_mask') > 0
    if blank_mask is None:
        candidate = ((np.abs(r-1) < .02) & (np.sqrt(variance) < .01)).astype(np.float32)
    else:
        candidate = checked_mask(blank_mask, y.shape, 'blank_mask').copy()
    candidate[excluded] = 0
    mask = cv2.GaussianBlur(candidate, (0, 0), .5, borderType=BORDER)
    mask[excluded] = 0
    if blank_mask is not None:
        mask *= blank_mask
    return mask.astype(np.float32)


def process(rgb, method='estimated', tone='off', p=Params(), reference_field=None,
            color_output=False, blank_mask=None, protect_mask=None):
    p.validate(); rgb_input(rgb)
    if method not in ('estimated', 'reference') or tone not in ('off', 'soft', 'strong'):
        raise ValueError('invalid method or tone')
    if (method == 'reference') != (reference_field is not None):
        raise ValueError('reference method requires a field; estimated method must not receive one')
    if color_output and tone == 'strong':
        raise ValueError('strong tone is grayscale only; color supports off/soft')
    t = perf_counter()
    normalized, color, bg, gain, capped = (normalize_reference(rgb, reference_field, p)
        if method == 'reference' else normalize_estimated(rgb, p))
    normalize_seconds = perf_counter() - t
    for name, mask in [('blank_mask', blank_mask), ('protect_mask', protect_mask)]:
        if mask is not None:
            checked_mask(mask, normalized.shape, name)
    gray = np.clip(normalized, 0, 1)
    color_encoded = np.clip(color, 0, 1)
    mask = np.zeros_like(gray)
    color_mask = np.zeros_like(gray)
    alpha, a, b = (0., .92, .98) if tone == 'off' else ((.5, .92, .98) if tone == 'soft' else (1., .86, .95))
    if tone != 'off':
        alpha = alpha if p.alpha is None else p.alpha
        a = a if p.tone_a is None else p.tone_a
        b = b if p.tone_b is None else p.tone_b
        if tone == 'soft':
            mask = allowed_mask(normalized, capped, p, blank_mask=blank_mask, protect_mask=protect_mask)
        else:
            mask = (~capped).astype(np.float32)
            if blank_mask is not None: mask *= blank_mask
            if protect_mask is not None: mask[protect_mask > 0] = 0
        z = np.clip((gray-a)/(b-a), 0, 1)
        q = z*z*(3-2*z)
        gray = gray + alpha*mask*q*(1-gray)
        if color_output:
            color_mask = allowed_mask(normalized, capped, p, color=color,
                                      blank_mask=blank_mask, protect_mask=protect_mask)
            color_encoded = color_encoded + (alpha*color_mask*q)[..., None]*(1-color_encoded)
    warnings = []
    if method == 'estimated':
        warnings.append('estimated background may remove broad gray content; inspect background and normalized output')
    if capped.any(): warnings.append('gain cap reached; capped regions are excluded from tone')
    if tone == 'strong': warnings.append('strong tone can weaken faint writing and gray print')
    fields = {'background': bg, 'gain': gain, 'gain_capped': capped.astype(np.float32),
              'normalized_gray': normalized, 'normalized_color': color,
              'whitened_gray': gray, 'whitened_color': color_encoded,
              'allowed_mask': mask, 'color_allowed_mask': color_mask}
    stats = {'method': method, 'tone': tone, 'domain': 'encoded', 'params': asdict(p),
             'effective_tone': {'alpha': alpha, 'a': a, 'b': b},
             'gain_capped_fraction': float(np.mean(capped)),
             'color_clipped_channel_fraction': float(np.mean((color < 0) | (color > 1))),
             'color_clipped_pixel_fraction': float(np.mean(np.any((color < 0) | (color > 1), axis=2))),
             'gray_clipped_fraction': float(np.mean((normalized < 0) | (normalized > 1))),
             'seconds': {'normalize': normalize_seconds, 'tone_and_stats': perf_counter()-t-normalize_seconds},
             'warnings': warnings}
    return fields, stats


def encode_u8(array):
    return np.rint(np.clip(array, 0, 1)*255).astype(np.uint8)
