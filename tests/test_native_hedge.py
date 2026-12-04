"""Native hedge planting (``planting: native`` on a perimeter hedge): invariants NH1 to NH5.

NH1  ``planting`` is ``tree_crops`` (the default: the fruit, nut, feed and coppice row mix) or
     ``native``. It belongs to the perimeter hedge only.
NH2  A native hedge plants only species the species file states as native to the site's region: tree
     crops, coppice and nitrogen fixers alike. Every native run checks this.
NH3  Where no native tree crop suits the site, the run is refused before any output exists.
NH4  With alley rows inside the hedge, the native mix applies to every tree row, and the run says so:
     the model plants one mix per field.
NH5  The default is unchanged: a hedge with no ``planting`` key, or ``tree_crops``, gives the same run.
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
from contour.designer import design, parse_layout_override
from contour.landscape import load_species_v2, pick_fixers, portfolio_options, suitability

SPECIES = ROOT / 'fixtures' / 'landscapes' / 'species-v2.json'
HEDGE = {'mode': 'perimeter_hedge', 'hedge_width_m': 5}


def run(td, **extra):
    out = Path(td) / 'out'
    _, checks = design(dg.write_site(td, **extra), out, log=lambda *a: None)
    return out, checks


def load(out, name):
    return json.loads((out / name).read_text())


class Shape(unittest.TestCase):
    def test_NH1_planting_values_and_scope(self):
        site = lambda ov: {'machinery_m': 5.0, 'layout_override': ov}
        self.assertNotIn('planting', parse_layout_override(site(HEDGE)))
        self.assertNotIn('planting', parse_layout_override(site(dict(HEDGE, planting='tree_crops'))))
        self.assertEqual(parse_layout_override(site(dict(HEDGE, planting='native')))['planting'], 'native')
        for bad in (dict(HEDGE, planting='wild'), dict(HEDGE, planting=True),
                    {'mode': 'parallel_contour', 'alley_m': 20, 'planting': 'native'},
                    dict(HEDGE, with_alleys={'mode': 'parallel_contour', 'alley_m': 20, 'planting': 'native'})):
            with self.assertRaises(ValueError, msg=str(bad)):
                parse_layout_override(site(bad))


class Gate(unittest.TestCase):
    def test_NH2_gate_admits_natives_only_in_every_region(self):
        table = load_species_v2(SPECIES)
        by = {s['id']: s for s in table['species']}
        for region in table['regions']:
            cls = {'region': region, 'hardiness_zone_proxy': 5, 'aridity_p_over_pet': 1.0, 'land_cover': 'cropland',
                   'native_species_only': True}
            for role in ('tree_crop', 'coppice_crop', 'fixer_tree'):
                ok, bad = suitability(table, cls, role)
                self.assertTrue(all(by[sid]['native'][region] for sid, _ in ok), (region, role))
                if role == 'tree_crop':
                    self.assertTrue(any('native planting chosen' in why for _, why in bad), region)
            mixes = portfolio_options(table, cls, 0.7)
            self.assertTrue(mixes, region)
            planted = {sp['id'] for mix in mixes.values() for sp in mix} | set(pick_fixers(table, cls))
            self.assertTrue(all(by[sid]['native'][region] for sid in planted), (region, planted))
            open_cls = dict(cls, native_species_only=False)
            self.assertGreater(len(suitability(table, open_cls, 'tree_crop')[0]), len(suitability(table, cls, 'tree_crop')[0]))

    def test_NH3_no_native_crop_is_refused_before_output(self):
        t = json.loads(SPECIES.read_text())
        for s in t['species']:
            if 'tree_crop' in s['roles']:
                s['native_regions'] = []
                s['native'] = {r: False for r in t['regions']}
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / 'species.json'
            sp.write_text(json.dumps(t))
            with self.assertRaises(ValueError) as cm:
                run(td, species_file=str(sp), layout_override=dict(HEDGE, planting='native'))
            self.assertIn('NH3', str(cm.exception))
            self.assertFalse((Path(td) / 'out').exists())


class Runs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.runs = {}
        for key, ov in (('default', HEDGE), ('tree_crops', dict(HEDGE, planting='tree_crops')),
                        ('native', dict(HEDGE, planting='native')),
                        ('native_framed', dict(HEDGE, planting='native', with_alleys={'mode': 'parallel_contour', 'alley_m': 15}))):
            (base / key).mkdir()
            cls.runs[key] = run(base / key, layout_override=ov)
        cls.table = {s['id']: s for s in load_species_v2(SPECIES)['species']}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_NH2_every_planted_species_is_native_and_the_run_checks_it(self):
        for key in ('native', 'native_framed'):
            out, checks = self.runs[key]
            self.assertIs(checks['NH2_every_planted_species_native'], True, key)
            self.assertTrue(checks['S_all_balances_close'], key)
            stock = load(out, 'implementation.json')['nursery_stock']
            self.assertTrue(stock)
            for s in stock:
                self.assertIs(s['native_to_region'], True, (key, s['species']))
                self.assertTrue(self.table[s['species']]['native']['northern_rockies_valleys'])
            self.assertTrue(load(out, 'classification.json')['native_species_only'])
            self.assertEqual(load(out, 'best_design.json')['hedge_planting'], 'native')
            self.assertIn('species native to this region only', (out / 'report.md').read_text())
            self.assertNotIn('| not native |', (out / 'report.md').read_text())
            pkg = load(out, 'land_package.json')
            self.assertEqual(_land_package.validate(pkg)[0], [])
            self.assertEqual(pkg['extensions']['contour']['links'][0]['planting'], 'native')
            self.assertEqual(load(out, 'manifest.json')['layout_override']['planting'], 'native')

    def test_NH4_framed_native_run_says_the_mix_covers_every_row(self):
        man = load(self.runs['native_framed'][0], 'manifest.json')['layout_override']
        self.assertTrue(any('NH4' in e and 'every tree row' in e for e in man['exceptions']))
        self.assertFalse(any('NH4' in e for e in load(self.runs['native'][0], 'manifest.json')['layout_override']['exceptions']))

    def test_NH5_default_is_the_row_mix_and_unchanged(self):
        a, b = dg.collect(self.runs['default'][0]), dg.collect(self.runs['tree_crops'][0])
        self.assertEqual(dg.differences(a, b), [])
        out, checks = self.runs['default']
        self.assertNotIn('NH2_every_planted_species_native', checks)
        self.assertNotIn('native_species_only', load(out, 'classification.json'))
        self.assertNotIn('planting', load(out, 'manifest.json')['layout_override'])
        self.assertEqual(load(out, 'best_design.json')['hedge_planting'], 'tree_crops')
        self.assertEqual(load(out, 'land_package.json')['extensions']['contour']['links'][0]['planting'], 'tree_crops')
        # the open gate plants at least one species the native gate would refuse on this site
        self.assertTrue(any(not s['native_to_region'] for s in load(out, 'implementation.json')['nursery_stock']))
        gold = json.loads((Path(__file__).parent / 'golden_designer_small.json').read_text())
        with tempfile.TemporaryDirectory() as td:                        # and a run with no hedge is still the golden
            plain, _ = run(td)
            self.assertEqual(dg.differences(dg.collect(plain), gold), [])


if __name__ == '__main__':
    unittest.main()
