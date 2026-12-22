#!/usr/bin/env python3
"""Offline CLI. Sidecar metadata: image.png.json, coordinate mismatches fail closed."""
import argparse
import hashlib
import json
import platform
import sys
import tempfile
from dataclasses import fields as dataclass_fields
from pathlib import Path
from time import perf_counter

START = perf_counter()
import cv2
import numpy as np
from whiten_core import Params, build_reference, process, encode_u8
IMPORT_SECONDS = perf_counter() - START
EXTENSIONS = {'.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp'}
META_KEYS = ('camera_id', 'timestamp', 'capture_pixel_format', 'yuv_conversion', 'resolution_mode',
             'rotation', 'mirror', 'geometry', 'exposure', 'white_balance', 'gain',
             'brightness', 'contrast', 'sharpness', 'saturation', 'focus')
MATCH_KEYS = tuple(k for k in META_KEYS if k not in ('timestamp',))


def read_json(path):
    data = json.loads(path.read_text())
    if not isinstance(data, dict): raise ValueError(f'JSON must be an object: {path}')
    return data


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def read_image(path):
    # Ignore automatic EXIF rotation: explicit stored-pixel coordinates for both input and reference.
    bgr = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if bgr is None: raise ValueError(f'cannot decode image: {path}')
    if bgr.dtype != np.uint8 or bgr.ndim != 3 or bgr.shape[2] != 3:
        raise ValueError(f'expected 8-bit, three-channel image (no alpha): {path}')
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255


def metadata(path, shape):
    sidecar = path.with_suffix(path.suffix + '.json')
    meta = {key: 'unknown' for key in META_KEYS}
    if sidecar.exists(): meta.update(read_json(sidecar))
    if 'frame_size' in meta and meta['frame_size'] != [shape[1], shape[0]]:
        raise ValueError(f'frame_size metadata mismatch: {path}')
    meta.update({'frame_size': [shape[1], shape[0]], 'decoded_order': 'RGB',
                 'decoder': 'OpenCV IMREAD_UNCHANGED; BGR to RGB exactly once',
                 'source_path': str(path.resolve()), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    return meta


def check_metadata(current, ref):
    for key in MATCH_KEYS:
        a, b = current.get(key, 'unknown'), ref.get(key, 'unknown')
        if a != 'unknown' and b != 'unknown' and a != b:
            raise ValueError(f'reference metadata mismatch for {key}: {a!r} vs {b!r}')


def roi_image(rgb, roi):
    if roi is None: return rgb
    x, y, w, h = roi
    if min(x, y) < 0 or min(w, h) < 1 or x+w > rgb.shape[1] or y+h > rgb.shape[0]:
        raise ValueError(f'ROI {roi} is outside image {rgb.shape[1]}x{rgb.shape[0]}')
    return rgb[y:y+h, x:x+w]


def list_images(path):
    if path.is_file(): return [path]
    if not path.is_dir(): raise ValueError(f'input does not exist: {path}')
    result = sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in EXTENSIONS)
    if not result: raise ValueError(f'no supported images in {path}')
    return result


def write_png(path, data):
    encoded = encode_u8(data)
    if encoded.ndim == 3: encoded = cv2.cvtColor(encoded, cv2.COLOR_RGB2BGR)
    if not cv2.imwrite(str(path), encoded): raise OSError(f'failed writing {path}')


def load_mask(path, full_shape, roi):
    if path is None: return None
    mask = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if mask is None or mask.dtype != np.uint8 or mask.ndim != 2 or mask.shape != full_shape[:2]:
        raise ValueError('mask must be 8-bit grayscale with the full input dimensions')
    return roi_image(mask.astype(np.float32)/255, roi)


def prepare_reference(path, roi, params):
    if path.suffix.lower() == '.npz':
        with np.load(path, allow_pickle=False) as archive:
            field = archive['reference_field_rgb'].copy()
            meta = json.loads(str(archive['metadata_json'].item()))
        if meta.get('domain') != 'encoded' or meta.get('roi') != roi:
            raise ValueError('cached reference domain/ROI mismatch')
        if meta.get('sigma_ref_ratio') != params.sigma_ref_ratio:
            raise ValueError('cached reference sigma_ref_ratio differs; rebuild the reference')
        if field.dtype != np.float32 or list(field.shape) != meta.get('field_shape'):
            raise ValueError('invalid reference cache dimensions/type')
        return field, meta
    paths = list_images(path)
    first = read_image(paths[0]); first_meta = metadata(paths[0], first.shape)
    shape = roi_image(first, roi).shape
    with tempfile.TemporaryDirectory(prefix='scan-white-reference-') as temp:
        frames = np.lib.format.open_memmap(Path(temp)/'frames.npy', mode='w+', dtype=np.float32,
                                           shape=(len(paths), *shape))
        frame_metadata = []
        for i, item in enumerate(paths):
            image = first if i == 0 else read_image(item)
            if image.shape != first.shape: raise ValueError('reference frames have different dimensions')
            meta = metadata(item, image.shape); check_metadata(meta, first_meta)
            frames[i] = roi_image(image, roi); frame_metadata.append(meta)
        field, stats = build_reference(frames, params)
        del frames
    return field, {'domain': 'encoded', 'roi': roi, 'full_shape': list(first.shape),
                   'field_shape': list(field.shape), 'sigma_ref_ratio': params.sigma_ref_ratio,
                   'capture': first_meta, 'frames': frame_metadata, **stats}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--method', choices=['estimated', 'reference'], default='estimated')
    parser.add_argument('--tone', choices=['off', 'soft', 'strong'], default='off')
    parser.add_argument('--reference', type=Path, help='white image, directory of frames, or reference.npz')
    parser.add_argument('--roi', type=lambda s: [int(v) for v in s.split(',')], help='x,y,w,h in stored input pixels')
    parser.add_argument('--color', action='store_true', help='also export color; supports tone off/soft')
    parser.add_argument('--config', type=Path, help='JSON object with Params overrides')
    parser.add_argument('--blank-mask', type=Path)
    parser.add_argument('--protect-mask', type=Path)
    parser.add_argument('--target-white', type=float)
    parser.add_argument('--gain-max', type=float)
    parser.add_argument('--analysis-long-side', type=int)
    parser.add_argument('--close-kernel-base', type=int, choices=[31, 41, 61])
    parser.add_argument('--kernel-override', type=int)
    parser.add_argument('--alpha', type=float)
    args = parser.parse_args(argv)
    if args.roi is not None and len(args.roi) != 4: parser.error('--roi requires x,y,w,h')
    if (args.method == 'reference') != (args.reference is not None):
        parser.error('--reference is required only for reference method; no automatic fallback')
    if args.color and args.tone == 'strong': parser.error('color supports tone off/soft only')
    return args


def main(argv=None):
    args = parse_args(argv)
    overrides = read_json(args.config) if args.config else {}
    valid = {field.name for field in dataclass_fields(Params)}
    if set(overrides)-valid: raise ValueError(f'unknown parameters: {set(overrides)-valid}')
    for key in valid:
        value = getattr(args, key, None)
        if value is not None: overrides[key] = value
    params = Params(**overrides); params.validate()
    inputs = list_images(args.input)
    # A fresh directory prevents overwriting captures or mixing old and new diagnostics.
    if args.output.exists() and any(args.output.iterdir()):
        raise ValueError('output must be a new or empty directory; existing output is never overwritten')
    field = reference_meta = None
    ref_start = perf_counter()
    if args.reference: field, reference_meta = prepare_reference(args.reference, args.roi, params)
    ref_seconds = perf_counter()-ref_start
    # Preflight all dimensions, ROI, masks and known coordinates before writing a batch.
    for path in inputs:
        image = read_image(path); capture = metadata(path, image.shape)
        roi_image(image, args.roi)
        for mask in [args.blank_mask, args.protect_mask]: load_mask(mask, image.shape, args.roi)
        if reference_meta:
            if list(image.shape) != reference_meta['full_shape']:
                raise ValueError(f'reference/input dimensions differ: {path}')
            check_metadata(capture, reference_meta['capture'])
    args.output.mkdir(parents=True, exist_ok=True)
    if field is not None:
        np.savez_compressed(args.output/'reference.npz', reference_field_rgb=field,
                            metadata_json=np.array(json.dumps(reference_meta, ensure_ascii=False)))
        write_json(args.output/'reference.json', reference_meta)
    summary = []
    for index, path in enumerate(inputs):
        start = perf_counter()
        image = read_image(path); capture = metadata(path, image.shape)
        blank = load_mask(args.blank_mask, image.shape, args.roi)
        protect = load_mask(args.protect_mask, image.shape, args.roi)
        rgb = roi_image(image, args.roi)
        read_seconds = perf_counter()-start
        result, stats = process(rgb, args.method, args.tone, params, field, args.color, blank, protect)
        folder = args.output if args.input.is_file() else args.output/f'{index+1:04d}_{path.stem}'
        folder.mkdir(parents=True, exist_ok=True)
        write_start = perf_counter()
        write_png(folder/'input.png', rgb)
        for key in ['background', 'normalized_gray', 'whitened_gray', 'gain_capped', 'allowed_mask']:
            write_png(folder/f'{key}.png', result[key])
        # Fixed [0,2] visualization, regardless of any gain_max override.
        write_png(folder/'gain.png', result['gain']/2)
        if args.color:
            for key in ['normalized_color', 'whitened_color', 'color_allowed_mask']:
                write_png(folder/f'{key}.png', result[key])
        np.savez_compressed(folder/'fields.npz', **result)
        stats.update({'capture': capture, 'roi': args.roi, 'output_size': [rgb.shape[1], rgb.shape[0]],
                      'reference': reference_meta, 'color_output': args.color,
                      'blank_mask_path': str(args.blank_mask) if args.blank_mask else None,
                      'protect_mask_path': str(args.protect_mask) if args.protect_mask else None,
                      'versions': {'python': platform.python_version(), 'numpy': np.__version__, 'opencv': cv2.__version__},
                      'visualization': {'background': 'clip[0,1]', 'gain': 'clip[0,2]/2', 'mask': '[0,1]'},
                      'input_contract': 'estimated input/ROI must lie entirely inside paper; not auto-detected'})
        if args.method == 'reference':
            stats['warnings'] += reference_meta.get('warnings', [])
            unknown = [key for key in MATCH_KEYS if capture.get(key) == 'unknown' or reference_meta['capture'].get(key) == 'unknown']
            if unknown: stats['warnings'].append('reference alignment/settings unverified for: ' + ', '.join(unknown))
        stats['seconds'].update({'decode_and_masks': read_seconds, 'diagnostic_write': perf_counter()-write_start,
                                 'total_image': perf_counter()-start, 'initial_import_once': IMPORT_SECONDS if index == 0 else 0,
                                 'reference_prepare_once': ref_seconds if index == 0 else 0})
        write_json(folder/'params.json', stats)
        summary.append({'input': str(path.resolve()), 'output': str(folder.resolve()), 'seconds': stats['seconds'],
                        'warnings': stats['warnings'], 'gain_capped_fraction': stats['gain_capped_fraction']})
        print(f'{path.name}: {stats["seconds"]["total_image"]:.3f}s -> {folder}')
    write_json(args.output/'batch.json', summary)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, TypeError, cv2.error) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        sys.exit(2)
