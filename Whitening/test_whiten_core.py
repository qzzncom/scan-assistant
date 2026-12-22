import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from whiten_core import Params, build_reference, normalize_reference, process, encode_u8
from run_whiten import main, read_image, write_png


class WhiteningTests(unittest.TestCase):
    def fixture(self):
        h, w = 256, 384
        field = np.broadcast_to(np.linspace(.6, .9, w, dtype=np.float32)[None, :, None], (h, w, 3)).copy()
        reflectance = np.ones((h, w), np.float32)
        reflectance[40:75, 60:320] = .8  # broad gray heading
        reflectance[110:111, 35:330] = .92  # faint thin line
        reflectance[140:200, 80:82] = .15
        reflectance[190:192, 110:112] = .4  # decimal point
        return field, field*reflectance[..., None], reflectance

    def test_reference_preserves_relative_content(self):
        field, image, reflectance = self.fixture()
        result, _ = process(image, 'reference', reference_field=field)
        np.testing.assert_allclose(result['normalized_gray'], reflectance*.96, atol=2e-7)
        self.assertTrue(all(np.isfinite(a).all() for a in result.values()))
        np.testing.assert_array_equal(result['whitened_gray'], np.clip(result['normalized_gray'], 0, 1))

    def test_multiframe_reference_and_stability(self):
        field, image, r = self.fixture()
        built, meta = build_reference(np.stack([field*.97, field, field, field, field*1.03]))
        self.assertEqual(meta['sample_count'], 5)
        self.assertGreater(meta['brightness_relative_range'], .02)
        result, _ = process(image, 'reference', reference_field=built)
        np.testing.assert_allclose(result['normalized_gray'][10:-10, 10:-10], (r*.96)[10:-10, 10:-10], atol=.0005)

    def test_dark_invalid_and_mismatch_reference(self):
        field, image, _ = self.fixture()
        for bad in [np.zeros_like(field), field[:20], field.astype(np.float64), field*np.nan]:
            with self.assertRaises(ValueError): normalize_reference(image, bad)
        with self.assertRaises(ValueError): build_reference(np.zeros((1, 10, 10, 3), np.float32))

    def test_capped_regions_never_toned(self):
        image = np.ones((30, 40, 3), np.float32)*.48
        field = np.ones_like(image)*.2
        for tone in ['off', 'soft', 'strong']:
            result, stats = process(image, 'reference', tone, reference_field=field)
            self.assertEqual(stats['gain_capped_fraction'], 1)
            np.testing.assert_array_equal(result['allowed_mask'], 0)
            np.testing.assert_array_equal(result['whitened_gray'], np.clip(result['normalized_gray'], 0, 1))

    def test_estimated_small_roi_and_full_resolution(self):
        for shape in [(6, 6), (13, 87), (700, 1100)]:
            image = np.ones((*shape, 3), np.float32)*.7
            result, _ = process(image)
            self.assertEqual(result['normalized_gray'].shape, shape)
            np.testing.assert_allclose(result['normalized_gray'], .96, atol=3e-6)
        with self.assertRaises(ValueError): process(np.ones((4, 20, 3), np.float32))
        with self.assertRaises(ValueError): process(np.ones((10, 20, 3), np.float32), p=Params(kernel_override=41))

    def test_soft_protects_faint_strokes_and_color(self):
        field, image, reflectance = self.fixture()
        result, _ = process(image, 'reference', 'soft', reference_field=field)
        dark = reflectance < 1
        np.testing.assert_array_equal(result['allowed_mask'][dark], 0)
        np.testing.assert_array_equal(result['whitened_gray'][dark], result['normalized_gray'][dark])
        self.assertGreater(result['whitened_gray'][10, 10], .96)
        color = np.ones((80, 80, 3), np.float32)*.96
        color[20:60, 20:60] = [.99, .95, .95]
        result, _ = process(color, 'reference', 'soft', reference_field=np.ones_like(color)*.96, color_output=True)
        np.testing.assert_array_equal(result['color_allowed_mask'][25:55, 25:55], 0)
        protected = np.ones((80, 80), np.float32)
        result, _ = process(color, 'reference', 'soft', reference_field=np.ones_like(color)*.96, protect_mask=protected)
        np.testing.assert_array_equal(result['allowed_mask'], 0)

    def test_invalid_params_and_exclusive_paths(self):
        for p in [Params(gain_max=float('nan')), Params(epsilon=0), Params(alpha=2),
                  Params(kernel_override=4), Params(tone_a=.99, tone_b=.92)]:
            with self.assertRaises(ValueError): p.validate()
        image = np.ones((20, 20, 3), np.float32)*.7
        with self.assertRaises(ValueError): process(image, reference_field=image)
        with self.assertRaises(ValueError): process(image, 'reference')
        with self.assertRaises(ValueError): process(image, tone='strong', color_output=True)

    def test_color_order_and_repeatability(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'red.png'
            rgb = np.zeros((10, 10, 3), np.float32); rgb[..., 0] = 1
            write_png(path, rgb)
            np.testing.assert_array_equal(read_image(path), rgb)
        _, image, _ = self.fixture()
        a, _ = process(image, tone='soft'); b, _ = process(image, tone='soft')
        for key in a: np.testing.assert_array_equal(a[key], b[key])

    def test_cli_batch_cache_metadata_and_nonoverwrite(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()):
            root = Path(temp); inputs = root/'inputs'; inputs.mkdir()
            refs = root/'refs'; refs.mkdir()
            field, image, _ = self.fixture()
            for path, rgb in [(inputs/'one.png', image), (inputs/'two.png', image), (refs/'white.png', field)]:
                write_png(path, rgb)
                path.with_suffix('.png.json').write_text(json.dumps({'rotation': 0, 'camera_id': 'test'}))
            out = root/'out'
            args = ['--input', str(inputs), '--output', str(out), '--method', 'reference',
                    '--reference', str(refs), '--roi', '10,10,350,230', '--tone', 'soft', '--color']
            self.assertEqual(main(args), 0)
            params = json.loads((out/'0001_one'/'params.json').read_text())
            self.assertEqual(params['output_size'], [350, 230])
            self.assertEqual(params['capture']['exposure'], 'unknown')
            with np.load(out/'0001_one'/'fields.npz') as fields:
                self.assertTrue(all(fields[key].dtype == np.float32 for key in fields.files))
            cache_out = root/'cached'
            main(['--input', str(inputs/'one.png'), '--output', str(cache_out), '--method', 'reference',
                  '--reference', str(out/'reference.npz'), '--roi', '10,10,350,230', '--tone', 'soft', '--color'])
            np.testing.assert_array_equal(read_image(out/'0001_one'/'normalized_color.png'), read_image(cache_out/'normalized_color.png'))
            with self.assertRaises(ValueError): main(args)
            (inputs/'two.png.json').write_text(json.dumps({'rotation': 1, 'camera_id': 'test'}))
            args[3] = str(root/'bad')
            with self.assertRaisesRegex(ValueError, 'rotation'): main(args)
            self.assertFalse((root/'bad').exists())
            with self.assertRaisesRegex(ValueError, 'ROI'):
                main(['--input', str(inputs/'one.png'), '--output', str(root/'wrongroi'), '--method', 'reference',
                      '--reference', str(out/'reference.npz'), '--roi', '0,0,350,230'])


if __name__ == '__main__': unittest.main(verbosity=2)
