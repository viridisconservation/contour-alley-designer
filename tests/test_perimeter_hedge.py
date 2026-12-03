"""Perimeter hedge layout (``perimeter_hedge``): invariants HG1 to HG6 and Land Package LE7.

HG1  A cell is hedge when its centre lies within the hedge width of the outer field edge. Holes inside
     the field are not edge. Hedge area = hedge cells x cell area.
HG2  With alley rows inside the hedge, no cell is counted as both hedge and alley row.
HG3  Hedge cells are tree-row cells and are scored like any layout: full confirm, every balance closes.
HG4  The hedge is permanent: its cells are row cells in every year, no cut removes all standing wood,
     and wood stands on the hedge in every year after planting.
HG5  The override's exceptions are recorded (a wide hedge can exceed the search cap); native grassland
     keeps its cap.
HG6  Shape: hedge_width_m, optional with_alleys in the alley shape (CA1 applies); nothing else.
LE7  The hedge exports to the Land Package as a hedgerow link with no geometry, plus two claims.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import designer_golden as dg
from contour import _land_package
from contour.designer import design, max_cut_fraction, parse_layout_override
from contour.kernel import simulate, weather
from contour.layout import outer_edge_distance, perimeter_hedge
from contour.optimize import DRAWS, EFFECT_MODES
from contour.params import merge, validate
from contour.terrain import Field, synthetic_hillslope


def grid(rows, cols, cell_m=5.0, holes=(), off=()):
    """A tilted plane; ``holes`` and ``off`` are (row, col) cells with no elevation."""
    gone = set(holes) | set(off)
    z = tuple(None if (r, c) in gone else 100.0 + 0.3 * (rows - r) + 0.05 * c for r in range(rows) for c in range(cols))
    return Field(rows, cols, cell_m, z, tuple(1.0 for _ in z), data_kind='synthetic').validate()


def run(td, **extra):
    out = Path(td) / 'out'
    verdict, checks = design(dg.write_site(td, **extra), out, log=lambda *a: None)
    return out, verdict, checks


def load(out, name):
    return json.loads((out / name).read_text())


class Geometry(unittest.TestCase):
    def test_HG1_rectangle_ring_depth_and_area(self):
        f = grid(12, 14)
        for width, depth in ((5, 1), (10, 2), (12, 2), (15, 3)):       # centres sit 2.5, 7.5, 12.5 m in
            d = perimeter_hedge(f, 'H', width)
            want = {r * 14 + c for r in range(12) for c in range(14)
                    if min(r, c, 11 - r, 13 - c) < depth}
            self.assertEqual({i for i in range(f.n) if d.hedge[i]}, want, width)
            m = d.metrics
            self.assertEqual(m['hedge_cells'], len(want))
            self.assertAlmostEqual(m['hedge_area_ha'], len(want) * 25.0 / 1e4, places=12)
            self.assertEqual(m['tree_cells'], len(want))
            self.assertTrue(m['area_closure_ok'])

    def test_HG1_edge_distance_and_holes_are_not_edge(self):
        f = grid(12, 14, holes=[(5, 6), (5, 7), (6, 6), (6, 7)])
        de = outer_edge_distance(f)
        self.assertAlmostEqual(de[0], 2.5)
        self.assertAlmostEqual(de[4 * 14 + 6], 22.5)                     # beside the hole, 4 cells in from the top
        d = perimeter_hedge(f, 'H', 10)
        self.assertFalse(any(d.hedge[r * 14 + c] for r in range(3, 9) for c in range(3, 11)))
        solid = perimeter_hedge(grid(12, 14), 'H', 10)
        self.assertEqual(sum(d.hedge), sum(solid.hedge))                  # the hole adds no hedge

    def test_HG1_notch_open_to_outside_is_edge(self):
        f = grid(12, 14, off=[(0, 6), (1, 6), (2, 6)])                    # a notch cut in from the top edge
        d = perimeter_hedge(f, 'H', 5)
        self.assertTrue(d.hedge[3 * 14 + 6])
        self.assertTrue(d.hedge[2 * 14 + 5])

    def test_HG1_degenerate_widths_refused(self):
        f = grid(12, 14)
        for w in (0, -5, 2.5, 40, None):
            with self.assertRaises(ValueError, msg=str(w)):
                perimeter_hedge(f, 'H', w)

    def test_HG2_alleys_inside_hedge_never_double_count(self):
        f = synthetic_hillslope(rows=30, cols=30, cell_m=5.0, grade=0.08, undulation_m=1.0)
        inner = {'mode': 'parallel_contour', 'alley_m': 20.0, 'row_m': 5.0, 'machinery_m': 5.0}
        d = perimeter_hedge(f, 'H', 10, inner=inner)
        alone = perimeter_hedge(f, 'H', 10)
        m = d.metrics
        self.assertEqual(d.hedge, alone.hedge)                           # alleys do not move the hedge
        self.assertEqual(m['hedge_and_alley_row_overlap_cells'], 0)
        self.assertEqual(m['hedge_cells'] + m['alley_row_cells'], m['tree_cells'])
        self.assertEqual(sum(d.row), m['tree_cells'])
        interior = m['field_cells'] - m['hedge_cells']
        self.assertEqual(m['alley_row_cells'], round(interior * 5.0 / 25.0))
        self.assertTrue(all(d.row[i] for i in range(f.n) if d.hedge[i]))
        with self.assertRaises(ValueError):                              # CA1 reaches the inner alleys
            perimeter_hedge(f, 'H', 10, inner=dict(inner, alley_m=12.0))


class Permanence(unittest.TestCase):
    def test_HG4_wood_stands_on_the_hedge_every_year_under_coppice(self):
        f = grid(12, 14)
        d = perimeter_hedge(f, 'H', 10)
        cop = {'id': 'willow', 'share': 0.7, 'start_yr': 3, 'interval_yr': 3, 'cut_frac': 1.0, 'price_usd_t': 60.0,
               'harvest_usd_t': 30.0, 'c_frac': 0.5, 'n_kg_t': 5.0, 'use': 'biomass', 'grain_eq': 0.0, 'to_biochar_frac': 0.0}
        P = validate(merge({'coppice_crops': {'species': [cop]}, 'fixer': {'share': 0.3}}))
        self.assertLess(max_cut_fraction(P), 1.0)                         # 0.7 x 1.0 + 0.3 x 0.6
        years = tuple(range(1, 13))
        r = simulate(f, d, P, weather(P, 12), years)
        woody = [r[y]['pool_change_tC']['woody'] for y in years]
        self.assertTrue(all(w > 0 for w in woody), woody)
        self.assertTrue(any(b < a for a, b in zip(woody, woody[1:])))     # cuts happened, and wood remained
        self.assertTrue(all(abs(r[y]['carbon_balance_residual_tC']) < 1e-6 for y in years))
        self.assertTrue(all(abs(r[y]['tree_area_ha'] - d.metrics['hedge_area_ha']) < 1e-12 for y in years))


class Shape(unittest.TestCase):
    def test_HG6_shapes(self):
        site = lambda ov: {'machinery_m': 5.0, 'layout_override': ov}
        got = parse_layout_override(site({'mode': 'perimeter_hedge', 'hedge_width_m': 10}))
        self.assertEqual(got, {'mode': 'perimeter_hedge', 'hedge_width_m': 10.0, 'with_alleys': None,
                               'alley_m': None, 'row_m': 5.0, 'bearing_deg': None})
        got = parse_layout_override(site({'mode': 'perimeter_hedge', 'hedge_width_m': 10,
                                          'with_alleys': {'mode': 'straight', 'alley_m': 30, 'bearing_deg': 20}}))
        self.assertEqual((got['alley_m'], got['row_m'], got['bearing_deg'], got['with_alleys']['mode']),
                         (30.0, 5.0, 20.0, 'straight'))
        for bad in ({'mode': 'perimeter_hedge', 'hedge_width_m': '10'}, {'mode': 'perimeter_hedge', 'hedge_width_m': 0},
                    {'mode': 'perimeter_hedge', 'hedge_width_m': 10, 'alley_m': 30},
                    {'mode': 'perimeter_hedge', 'hedge_width_m': 10, 'with_alleys': []},
                    {'mode': 'perimeter_hedge', 'hedge_width_m': 10, 'with_alleys': {'mode': 'parallel_contour', 'alley_m': 12}},
                    {'mode': 'perimeter_hedge', 'hedge_width_m': 10,
                     'with_alleys': {'mode': 'perimeter_hedge', 'hedge_width_m': 5}}):
            with self.assertRaises(ValueError, msg=str(bad)):
                parse_layout_override(site(bad))

    def test_HG1_HG6_refused_before_any_output(self):
        for ov in ({'mode': 'perimeter_hedge', 'hedge_width_m': 500}, {'mode': 'perimeter_hedge', 'hedge_width_m': -1}):
            with tempfile.TemporaryDirectory() as td:
                with self.assertRaises(ValueError):
                    run(td, layout_override=ov)
                self.assertFalse((Path(td) / 'out').exists())

    def test_HG5_native_grassland_keeps_its_cap(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError) as cm:
                run(td, land_cover='native_grassland', layout_override={'mode': 'perimeter_hedge', 'hedge_width_m': 5})
            self.assertIn('LO8', str(cm.exception))


class Scored(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.runs = {}
        for key, ov in (('alone', {'mode': 'perimeter_hedge', 'hedge_width_m': 5}),
                        ('framed', {'mode': 'perimeter_hedge', 'hedge_width_m': 5,
                                    'with_alleys': {'mode': 'parallel_contour', 'alley_m': 15}})):
            (base / key).mkdir()
            cls.runs[key] = run(base / key, layout_override=ov)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_HG3_scored_like_any_layout(self):
        for key, (out, verdict, checks) in self.runs.items():
            best = load(out, 'best_design.json')
            self.assertEqual(best['mode'], 'perimeter_hedge', key)
            rows = [r for r in load(out, 'decisions.json') if r['design'] == best['name']]
            self.assertEqual({(r['draw'], r['effects']) for r in rows}, {(d, e) for d in DRAWS for e in EFFECT_MODES}, key)
            self.assertTrue(checks['S_all_balances_close'], key)
            self.assertTrue(all(isinstance(s.get('score'), float) for s in load(out, 'finalists.json')), key)
            self.assertEqual({s['mode'] for s in load(out, 'screen.json')}, {'perimeter_hedge'}, key)

    def test_HG1_HG2_HG4_checked_in_every_run(self):
        for key, (out, _, checks) in self.runs.items():
            for name in ('HG1_hedge_area_is_cells_times_cell_area', 'HG2_no_cell_counted_twice', 'HG4_hedge_permanent'):
                self.assertIs(checks[name], True, (key, name))
            best = load(out, 'best_design.json')
            m = best['metrics']
            self.assertEqual(len(best['hedge_cells']), m['hedge_cells'])
            self.assertLessEqual(set(best['hedge_cells']), set(best['tree_cells']))
            self.assertEqual(len(best['tree_cells']), m['hedge_cells'] + m['alley_row_cells'])
            self.assertLess(best['hedge_max_cut_fraction'], 1.0)
        self.assertEqual(load(self.runs['alone'][0], 'best_design.json')['metrics']['alley_row_cells'], 0)
        self.assertGreater(load(self.runs['framed'][0], 'best_design.json')['metrics']['alley_row_cells'], 0)

    def test_HG5_recorded_and_reported(self):
        out, _, _ = self.runs['framed']
        man = load(out, 'manifest.json')['layout_override']
        self.assertEqual((man['mode'], man['hedge_width_m'], man['with_alleys']['alley_m']), ('perimeter_hedge', 5.0, 15.0))
        self.assertTrue(any('perimeter_hedge' in e for e in man['exceptions']))
        self.assertTrue(any('tree cover' in e for e in man['exceptions']))     # 44 ring cells + inner rows > 25% here
        md = (out / 'report.md').read_text()
        self.assertIn('permanent perimeter hedge 5 m wide', md)
        self.assertIn('Perimeter hedge 5 m wide', md)
        self.assertIn('never cleared', md)
        self.assertTrue(any('perimeter hedge' in c for c in load(out, 'implementation.json')['calendar']))

    def test_LE7_hedgerow_link_in_land_package(self):
        for key, (out, _, _) in self.runs.items():
            pkg = load(out, 'land_package.json')
            self.assertEqual(_land_package.validate(pkg)[0], [], key)
            m = load(out, 'best_design.json')['metrics']
            link, = pkg['extensions']['contour']['links']
            self.assertEqual((link['type'], link['width_m'], link['permanent'], link['geometry']),
                             ('hedgerow', 5.0, True, None))
            self.assertEqual(link['area_m2'], round(m['hedge_area_ha'] * 1e4, 1))
            claims = {c['id']: c for c in pkg['claims']}
            self.assertEqual(claims['hedge-area']['value'], link['area_m2'])
            self.assertEqual(claims['hedge-width']['value'], 5.0)
            self.assertEqual(pkg['layers'], {})                               # LE2 still holds
            self.assertEqual('alley-width' in claims, key == 'framed')


class NoHedge(unittest.TestCase):
    def test_runs_without_a_hedge_gain_nothing(self):
        gold = json.loads((Path(__file__).parent / 'golden_designer_small.json').read_text())
        self.assertFalse(any(k.startswith('HG') for k in gold['verification.json']))
        with tempfile.TemporaryDirectory() as td:
            out, _, checks = run(td)
            self.assertFalse(any(k.startswith('HG') for k in checks))
            self.assertNotIn('links', load(out, 'land_package.json')['extensions']['contour'])
            self.assertNotIn('hedge_cells', load(out, 'best_design.json'))
            self.assertEqual(dg.differences(dg.collect(out), gold), [])


if __name__ == '__main__':
    unittest.main()
