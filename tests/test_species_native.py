"""Species native flag by region: invariants SN1 to SN4.

SN1  Every species in the shipped file states native true or false for every region, and the flag
     agrees with native_regions. A file that breaks this does not load.
SN2  The nursery stock in implementation.json and the report table carry the flag for the site's
     region, for every species planted, fixers included.
SN3  The flag describes; it does not choose. Suitability, mixes and every model number are unchanged.
SN4  A species file without the flag still loads; what it cannot state is reported as not stated.
"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import designer_golden as dg
from contour.designer import design
from contour.landscape import is_native, load_species_v2, native_label

SPECIES = ROOT / 'fixtures' / 'landscapes' / 'species-v2.json'


def load_edited(edit):
    t = json.loads(SPECIES.read_text())
    edit(t)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 's.json'
        p.write_text(json.dumps(t))
        return load_species_v2(p), p.read_text()


class File(unittest.TestCase):
    def test_SN1_shipped_file_is_complete_and_consistent(self):
        t = load_species_v2(SPECIES)
        self.assertEqual(len(t['species']), 28)
        for s in t['species']:
            self.assertEqual(set(s['native']), set(t['regions']), s['id'])
            self.assertEqual({r for r, v in s['native'].items() if v}, set(s['native_regions']), s['id'])
        by = {s['id']: s for s in t['species']}
        self.assertEqual((is_native(by['chokecherry'], 'northeast'), is_native(by['alder_speckled'], 'northeast'),
                          is_native(by['saskatoon'], 'northeast'), is_native(by['chestnut_hyb'], 'northeast')),
                         (True, True, False, False))
        self.assertIs(is_native(by['saskatoon'], 'northern_rockies_valleys'), True)

    def test_SN1_no_hybrid_is_called_native(self):
        for s in load_species_v2(SPECIES)['species']:
            if s['common'].lower().startswith('hybrid') or s['id'].endswith('_hyb'):
                self.assertEqual(s['native_regions'], [], s['id'])
                self.assertFalse(any(s['native'].values()), s['id'])

    def test_SN1_broken_flags_do_not_load(self):
        def missing_region(t): del t['species'][0]['native']['northeast']
        def not_bool(t): t['species'][0]['native']['northeast'] = 'yes'
        def disagrees(t): t['species'][0]['native']['northeast'] = True          # hybrid chestnut, native nowhere
        def disagrees_other_way(t): t['species'][12]['native']['northeast'] = False   # chokecherry
        for edit in (missing_region, not_bool, disagrees, disagrees_other_way):
            with self.assertRaises(ValueError, msg=edit.__name__) as cm:
                load_edited(edit)
            self.assertIn('SN1', str(cm.exception))

    def test_SN4_file_without_the_flag_still_loads(self):
        def strip(t):
            for s in t['species']:
                del s['native']
        t, _ = load_edited(strip)
        by = {s['id']: s for s in t['species']}
        self.assertIs(is_native(by['chokecherry'], 'northeast'), True)
        self.assertIsNone(is_native(by['saskatoon'], 'northeast'))               # cannot say no without the flag
        self.assertEqual([native_label(v) for v in (True, False, None)], ['native', 'not native', 'not stated'])


class Report(unittest.TestCase):
    def test_SN2_stock_and_table_carry_the_flag_and_SN3_nothing_else_moves(self):
        gold = json.loads((Path(__file__).parent / 'golden_designer_small.json').read_text())
        table = {s['id']: s for s in load_species_v2(SPECIES)['species']}
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out'
            design(dg.write_site(td), out, log=lambda *a: None)
            impl = json.loads((out / 'implementation.json').read_text())
            best = json.loads((out / 'best_design.json').read_text())
            planted = {sp['id'] for sp in best['portfolio']} | set(best['fixers'])
            self.assertEqual({s['species'] for s in impl['nursery_stock']}, planted)
            self.assertTrue(best['fixers'])
            md = (out / 'report.md').read_text()
            self.assertIn('| Species | Native to this region | Share of row |', md)
            for s in impl['nursery_stock']:
                want = table[s['species']]['native']['northern_rockies_valleys']
                self.assertIs(s['native_to_region'], want, s['species'])
                self.assertIn(f"| {s['common']} | {'native' if want else 'not native'} |", md)
            self.assertIn('check a state flora or extension list', md)
            # SN3: with the flag removed from the stock, every model output equals the golden
            got = dg.collect(out)
            bare = copy.deepcopy(got['implementation.json'])
            for s in bare['nursery_stock']:
                del s['native_to_region']
            want_impl = copy.deepcopy(gold['implementation.json'])
            for s in want_impl['nursery_stock']:
                s.pop('native_to_region', None)
            self.assertEqual(dg.differences(bare, want_impl), [])
            for name in ('suitability.json', 'portfolios.json', 'screen.json', 'finalists.json', 'decisions.json',
                         'success.json', 'best_design.json', 'predictions.csv', 'verification.json'):
                self.assertEqual(dg.differences(got[name], gold[name]), [], name)


if __name__ == '__main__':
    unittest.main()
