"""Layout preview: invariants PV1 to PV5."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import designer_golden as dg
from contour import __version__, kernel
from contour.designer import design
from contour.preview import chain, preview

LAYOUTS = {
    'contour': {'mode': 'parallel_contour', 'alley_m': 15},
    'straight': {'mode': 'straight', 'alley_m': 10, 'bearing_deg': 20},
    'hedge': {'mode': 'perimeter_hedge', 'hedge_width_m': 5},
    'framed': {'mode': 'perimeter_hedge', 'hedge_width_m': 5, 'with_alleys': {'mode': 'parallel_contour', 'alley_m': 15}},
}


class Preview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.site = dg.write_site(cls.td)
        cls.got = {k: preview(cls.site, v) for k, v in LAYOUTS.items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_PV1_same_geometry_as_a_scored_run(self):
        for key in ('contour', 'framed'):
            out = self.td / f'run-{key}'
            design(self.site, out, log=lambda *a: None, layout_override=LAYOUTS[key])
            best = json.loads((out / 'best_design.json').read_text())
            m, f = best['metrics'], self.got[key]['figures']
            self.assertEqual(f['tree_cells'], m['tree_cells'], key)
            self.assertEqual(f['tree_area_ha'], m['tree_area_ha'], key)
            self.assertEqual(f['field_area_ha'], m['field_area_ha'], key)
            self.assertEqual(f['hedge_cells'], m.get('hedge_cells', 0), key)
            self.assertEqual(f['tree_share'], m['tree_cells'] / m['field_cells'], key)
            man = json.loads((out / 'manifest.json').read_text())['layout_override']
            self.assertEqual(self.got[key]['exceptions'], man['exceptions'], key)
            self.assertEqual({k: v for k, v in self.got[key]['layout'].items()}, {k: v for k, v in man.items() if k != 'exceptions'}, key)

    def test_PV2_no_simulation_nothing_written_and_no_model_figures(self):
        before = sorted(p.name for p in self.td.iterdir())
        with mock.patch.object(kernel, 'simulate', side_effect=AssertionError('the preview must not simulate')):
            with mock.patch('contour.optimize.simulate', side_effect=AssertionError('the preview must not simulate')):
                p = preview(self.site, LAYOUTS['framed'])
        self.assertEqual(sorted(x.name for x in self.td.iterdir() if not x.name.startswith('run-')),
                         [n for n in before if not n.startswith('run-')])
        self.assertEqual(p['claim_class'], 'derived')
        text = json.dumps({k: v for k, v in p.items() if k != 'map_svg'}).lower()
        for word in ('co2', 'carbon"', 'npv', 'usd', 'yield', 'verdict"', 'score'):
            self.assertNotIn(word, text.replace('scored run', ''), word)
        self.assertIn('scored run', p['note'])

    def test_PV3_local_frame_only(self):
        for key, p in self.got.items():
            g = p['geometry']
            self.assertIn('not map coordinates', g['frame'])
            self.assertEqual((g['width_m'], g['height_m'], g['cell_m']), (70.0, 60.0, 5.0))
            text = json.dumps(p).lower()
            for word in ('"lat', '"lon', 'latitude', 'longitude', 'crs', 'epsg', 'wgs'):
                self.assertNotIn(word, text, (key, word))
            (outline,) = g['field_outline']
            xs, ys = [x for x, _ in outline], [y for _, y in outline]
            self.assertEqual((min(xs), max(xs), min(ys), max(ys)), (0.0, 70.0, 0.0, 60.0))
            self.assertEqual(g['field_holes'], [])
        rows = self.got['straight']['geometry']['rows']
        self.assertEqual(rows['row_m'], 5.0)
        for line in rows['centrelines']:                      # bearing 20 degrees east of north, y pointing north
            (x0, y0), (x1, y1) = line[0], line[-1]
            self.assertAlmostEqual((x1 - x0) / (y1 - y0), 0.36397, places=2)
        self.assertIsNone(self.got['hedge']['geometry']['rows'])
        self.assertEqual(self.got['hedge']['geometry']['hedge']['width_m'], 5.0)
        self.assertIsNone(self.got['contour']['geometry']['hedge'])
        self.assertIn('class="rows"', self.got['contour']['map_svg'])
        self.assertIn('class="hedge"', self.got['framed']['map_svg'])

    def test_PV4_same_refusals_as_the_designer(self):
        bad = [({'mode': 'parallel_contour', 'alley_m': 12}, 'CA1'), ({'mode': 'spiral', 'alley_m': 10}, 'LO1'),
               ({'mode': 'perimeter_hedge', 'hedge_width_m': 500}, 'HG1'), ({'mode': 'perimeter_hedge', 'planting': 'wild'}, 'NH1'),
               ({'mode': 'straight', 'alley_m': 10}, 'LO1'), ('contour', 'LO1')]
        for layout, code in bad:
            with self.assertRaises(ValueError, msg=str(layout)) as p:
                preview(self.site, layout)
            self.assertIn(code, str(p.exception))
            if isinstance(layout, dict):
                with self.assertRaises(ValueError) as d:
                    design(self.site, self.td / 'never', log=lambda *a: None, layout_override=layout)
                self.assertEqual(str(d.exception), str(p.exception))
                self.assertFalse((self.td / 'never').exists())
        grass = Path(tempfile.mkdtemp(dir=self.td))
        site = dg.write_site(grass, land_cover='native_grassland')
        with self.assertRaises(ValueError) as p:
            preview(site, {'mode': 'parallel_contour', 'alley_m': 20})
        self.assertIn('LO8', str(p.exception))
        self.assertTrue(any('outside the default range' in e for e in preview(self.site, {'mode': 'perimeter_hedge', 'hedge_width_m': 15})['exceptions']))
        d = preview(self.site, {'mode': 'perimeter_hedge'})
        self.assertEqual((d['layout']['hedge_width_m'], d['layout']['hedge_width_source']), (5.0, 'default_for_field_area'))
        self.assertEqual(d['hedge_width_range']['default_m'], 5.0)

    def test_PV5_deterministic_plain_json(self):
        a = json.dumps(preview(self.site, LAYOUTS['framed']), sort_keys=True, allow_nan=False)
        self.assertEqual(a, json.dumps(self.got['framed'], sort_keys=True, allow_nan=False))
        self.assertEqual(self.got['framed']['engine'], {'name': 'contour-alley-designer', 'version': __version__})
        self.assertEqual(self.got['framed']['schema'], 'ContourPreview-1')
        run = subprocess.run([sys.executable, '-m', 'contour.preview', '--site', str(self.site), '--no-map', '--layout', json.dumps(LAYOUTS['hedge'])],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)['figures'], self.got['hedge']['figures'])
        bad = subprocess.run([sys.executable, '-m', 'contour.preview', '--site', str(self.site), '--layout', '{"mode": "parallel_contour", "alley_m": 12}'],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn('not previewed', bad.stderr)

    def test_chain_joins_segments_into_lines(self):
        segs = [(1, 0, 2, 0), (0, 0, 1, 0), (3, 0, 2, 0), (10, 10, 11, 11), (5, 5, 5, 5)]
        self.assertEqual(chain(segs), [[(0, 0), (1, 0), (2, 0), (3, 0)], [(10, 10), (11, 11)]])


if __name__ == '__main__':
    unittest.main()
