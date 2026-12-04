"""Owner-set layout (site key ``layout_override``): invariants LO1 to LO8.

LO1  Shape: mode, alley_m, optional row_m, bearing_deg for straight rows only; anything else is refused
     before an output directory exists.
LO2  CA1 holds: the alley is a whole multiple of the machinery width.
LO3  No geometry search: every candidate carries the owner's mode, alley, row width and bearing.
LO4  The layout runs the full confirm stage (every climate draw, both effect modes) and writes the same
     files as a searched run.
LO5  One scoring path: a pinned layout scores exactly as the search scores that same layout.
LO6  The override is recorded in manifest.json, best_design.json, the report and the Land Package.
LO7  Without an override, a run is unchanged from the release before this key existed (golden).
LO8  The override lifts only the searched-layout list and, off native grassland, the tree-cover cap, and
     records each exception. Native grassland keeps every integrity rule; a breach is refused.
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
from contour.designer import design, override_rule, parse_layout_override
from contour.optimize import DRAWS, EFFECT_MODES

GOLDEN = Path(__file__).parent / 'golden_designer_small.json'


def run(td, **extra):
    out = Path(td) / 'out'
    verdict, checks = design(dg.write_site(td, **extra), out, log=lambda *a: None)
    return out, verdict, checks


def load(out, name):
    return json.loads((out / name).read_text())


class Shape(unittest.TestCase):
    def site(self, ov, **kw):
        return dict({'machinery_m': 5.0, 'layout_override': ov}, **kw)

    def test_LO1_absent_is_none_and_defaults_fill(self):
        self.assertIsNone(parse_layout_override({'machinery_m': 5.0}))
        self.assertEqual(parse_layout_override(self.site({'mode': 'parallel_contour', 'alley_m': 20})),
                         {'mode': 'parallel_contour', 'alley_m': 20.0, 'row_m': 5.0, 'bearing_deg': None})
        self.assertEqual(parse_layout_override(self.site({'mode': 'straight', 'alley_m': 20, 'bearing_deg': 20}, row_m=4.0)),
                         {'mode': 'straight', 'alley_m': 20.0, 'row_m': 4.0, 'bearing_deg': 20.0})
        self.assertEqual(parse_layout_override(self.site({'mode': 'true_contour', 'alley_m': 10, 'row_m': 3}))['row_m'], 3.0)

    def test_LO1_bad_shapes_refused(self):
        bad = [[], {'mode': 'spiral', 'alley_m': 20}, {'mode': 'sparing_foot', 'alley_m': 20},
               {'mode': 'parallel_contour'}, {'mode': 'parallel_contour', 'alley_m': -5},
               {'mode': 'parallel_contour', 'alley_m': 20, 'row_m': 0},
               {'mode': 'parallel_contour', 'alley_m': True},
               {'mode': 'parallel_contour', 'alley_m': 20, 'tree_cells': 9},
               {'mode': 'straight', 'alley_m': 20}, {'mode': 'straight', 'alley_m': 20, 'bearing_deg': 180},
               {'mode': 'straight', 'alley_m': 20, 'bearing_deg': -1},
               {'mode': 'parallel_contour', 'alley_m': 20, 'bearing_deg': 20}]
        for ov in bad:
            with self.assertRaises(ValueError, msg=str(ov)):
                parse_layout_override(self.site(ov))

    def test_LO2_alley_is_machinery_multiple(self):
        for alley in (12, 22.5, 2.5):
            with self.assertRaises(ValueError) as cm:
                parse_layout_override(self.site({'mode': 'parallel_contour', 'alley_m': alley}))
            self.assertIn('CA1', str(cm.exception))
        self.assertEqual(parse_layout_override(self.site({'mode': 'parallel_contour', 'alley_m': 25}))['alley_m'], 25.0)

    def test_LO1_LO2_refused_before_any_output(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                run(td, layout_override={'mode': 'parallel_contour', 'alley_m': 12})
            self.assertFalse((Path(td) / 'out').exists())


class Rule(unittest.TestCase):
    RULE = {'modes': ['parallel_contour', 'windbreak'], 'tree_fraction_cap': 0.25}

    def test_LO8_exceptions_recorded_and_bounded(self):
        crop = {'land_cover': 'cropland'}
        inside = override_rule(self.RULE, {'mode': 'parallel_contour', 'alley_m': 20.0, 'row_m': 5.0}, crop)
        self.assertEqual((inside['modes'], inside['tree_fraction_cap'], inside['owner_set_exceptions']),
                         (self.RULE['modes'], 0.25, []))
        out = override_rule(self.RULE, {'mode': 'straight', 'alley_m': 10.0, 'row_m': 5.0}, crop)
        self.assertIn('straight', out['modes'])
        self.assertEqual(out['tree_fraction_cap'], 1.0)
        self.assertEqual(len(out['owner_set_exceptions']), 2)
        self.assertEqual(self.RULE['modes'], ['parallel_contour', 'windbreak'])      # the searched rule is not mutated
        grass = override_rule(dict(self.RULE, tree_fraction_cap=0.05),
                              {'mode': 'parallel_contour', 'alley_m': 20.0, 'row_m': 5.0}, {'land_cover': 'native_grassland'})
        self.assertEqual(grass['tree_fraction_cap'], 0.05)                           # NG1 cap is never lifted

    def test_LO8_native_grassland_breach_refused(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError) as cm:
                run(td, land_cover='native_grassland', layout_override={'mode': 'parallel_contour', 'alley_m': 20})
            self.assertIn('LO8', str(cm.exception))
            self.assertFalse((Path(td) / 'out').exists())


class Pinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.runs = {}
        for key, ov in (('contour', {'mode': 'parallel_contour', 'alley_m': 30}),
                        ('straight', {'mode': 'straight', 'alley_m': 10, 'row_m': 5, 'bearing_deg': 20})):
            (base / key).mkdir()
            cls.runs[key] = run(base / key, layout_override=ov)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_LO3_every_candidate_carries_the_owner_layout(self):
        out, _, _ = self.runs['contour']
        screen = load(out, 'screen.json')
        self.assertGreater(len(screen), 1)                       # mixes and habitat were still searched
        self.assertEqual({(s['mode'], s['alley_m']) for s in screen}, {('parallel_contour', 30.0)})
        self.assertEqual({(s['mode'], s['alley_m']) for s in load(out, 'finalists.json')}, {('parallel_contour', 30.0)})
        best = load(out, 'best_design.json')
        self.assertEqual((best['mode'], best['alley_m'], best['metrics']['row_m']), ('parallel_contour', 30.0, 5.0))
        out, _, _ = self.runs['straight']
        best = load(out, 'best_design.json')
        self.assertEqual((best['mode'], best['alley_m'], best['metrics']['bearing_deg']), ('straight', 10.0, 20.0))
        self.assertEqual({s['mode'] for s in load(out, 'screen.json')}, {'straight'})

    def test_LO4_full_confirm_and_same_files(self):
        gold = set(json.loads(GOLDEN.read_text()))
        for key, (out, verdict, checks) in self.runs.items():
            rows = [r for r in load(out, 'decisions.json') if r['design'] == load(out, 'best_design.json')['name']]
            self.assertEqual({(r['draw'], r['effects']) for r in rows},
                             {(d, e) for d in DRAWS for e in EFFECT_MODES}, key)
            self.assertTrue(checks['S_all_balances_close'], key)
            self.assertTrue(checks['NG1_integrity_rules_pass'], key)
            self.assertLessEqual(gold, {p.name for p in out.iterdir()}, key)
            self.assertTrue(verdict['verdict'], key)

    def test_LO5_pinned_layout_scores_as_the_search_scores_it(self):
        gold = json.loads(GOLDEN.read_text())
        want = {(s['portfolio'], s['habitat'], s['strip_fraction']): s for s in gold['screen.json']
                if (s['mode'], s['alley_m']) == ('parallel_contour', 30.0)}
        self.assertTrue(want)
        got = {(s['portfolio'], s['habitat'], s['strip_fraction']): s for s in load(self.runs['contour'][0], 'screen.json')}
        for key, w in want.items():
            g = got[key]
            for field in ('score', 'npv_vs_A', 'carbon', 'tree_fraction', 'mean_along_row_grade'):
                self.assertEqual(dg.differences(g[field], w[field]), [], (key, field))

    def test_LO6_override_recorded(self):
        out, _, _ = self.runs['straight']
        man = load(out, 'manifest.json')['layout_override']
        self.assertEqual({k: man[k] for k in ('mode', 'alley_m', 'row_m', 'bearing_deg')},
                         {'mode': 'straight', 'alley_m': 10.0, 'row_m': 5.0, 'bearing_deg': 20.0})
        self.assertEqual(len(man['exceptions']), 2)              # straight is outside a hill's layouts; 33% is over the cap
        self.assertEqual(load(out, 'rules.json')['owner_set_exceptions'], man['exceptions'])
        self.assertEqual(load(out, 'best_design.json')['layout_source'], 'owner_set')
        md = (out / 'report.md').read_text()
        self.assertIn('Layout set by the owner', md)
        self.assertIn('bearing 20 degrees', md)
        self.assertIn('geometry search was skipped', md)
        self.assertEqual(load(out, 'land_package.json')['extensions']['contour']['design']['layout_source'], 'owner_set')
        self.assertEqual(load(self.runs['contour'][0], 'manifest.json')['layout_override']['exceptions'], [])


class Golden(unittest.TestCase):
    def test_LO7_run_without_override_is_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            out, _, _ = run(td)
            self.assertEqual(dg.differences(dg.collect(out), json.loads(GOLDEN.read_text())), [])
            self.assertNotIn('layout_override', load(out, 'manifest.json'))
            self.assertNotIn('layout_source', load(out, 'best_design.json'))
            self.assertNotIn('owner_set_exceptions', load(out, 'rules.json'))


if __name__ == '__main__':
    unittest.main()
