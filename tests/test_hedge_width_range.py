"""Default perimeter-hedge widths by land area: invariants HW1 to HW3.

HW1  Widths scale with the land: rings on a square of equal area taking 5%, 12.5% and 30%, in 5 m steps.
HW2  Bounds: 5 m to 200 m, least <= default <= widest, never narrower on wider land. A small field is
     never offered a whole-property strip.
HW3  A default, not a limit: a hedge with no width takes the default and says so; an owner-set width
     outside the range is allowed and recorded.
"""
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import designer_golden as dg
from contour.designer import design
from contour.landscape import hedge_width_range

AREAS = (0.1, 0.5, 1, 2, 4, 9.87, 20, 40, 100, 200, 400, 1000, 5000, 50000)


def ring_share(width, area_ha):
    side = math.sqrt(area_ha * 1e4)
    return 1 - (1 - 2 * width / side) ** 2


class Range(unittest.TestCase):
    def test_HW1_widths_take_the_stated_shares(self):
        for area in (9.87, 40, 100, 400):          # away from the floor and ceiling
            r = hedge_width_range(area)
            side = math.sqrt(area * 1e4)
            for key, share in (('min_m', 0.05), ('default_m', 0.125), ('max_m', 0.30)):
                exact = side / 2 * (1 - math.sqrt(1 - share))
                self.assertLessEqual(abs(r[key] - max(5.0, exact)), 2.5 + 1e-9, (area, key))
                self.assertEqual(r[key] % 5, 0)
            self.assertLess(abs(ring_share(r['default_m'], area) - 0.125), 0.04, area)

    def test_HW1_bad_area_refused(self):
        for a in (0, -1, None, '10', True):
            with self.assertRaises(ValueError, msg=str(a)):
                hedge_width_range(a)

    def test_HW2_bounds_and_order(self):
        prev = None
        for area in AREAS:
            r = hedge_width_range(area)
            self.assertTrue(5.0 <= r['min_m'] <= r['default_m'] <= r['max_m'] <= 200.0, (area, r))
            if prev:
                self.assertTrue(all(r[k] >= prev[k] for k in ('min_m', 'default_m', 'max_m')), (area, r, prev))
            prev = r

    def test_HW2_small_field_never_offered_a_property_strip(self):
        r = hedge_width_range(9.87)                 # a 24-acre field
        self.assertEqual((r['min_m'], r['default_m'], r['max_m']), (5.0, 10.0, 25.0))
        for area in (0.5, 1, 2, 4, 9.87, 20):
            self.assertLessEqual(hedge_width_range(area)['max_m'], 35.0, area)
            self.assertLess(hedge_width_range(area)['min_m'], 25.0, area)
        self.assertGreaterEqual(hedge_width_range(1000)['max_m'], 200.0)     # whole properties still reach 200 m


class InTheDesigner(unittest.TestCase):
    def run_site(self, td, ov):
        out = Path(td) / 'out'
        design(dg.write_site(td, layout_override=ov), out, log=lambda *a: None)
        return {n: json.loads((out / n).read_text()) for n in ('manifest.json', 'rules.json', 'best_design.json')}, \
            (out / 'report.md').read_text()

    def test_HW3_missing_width_takes_the_default_and_says_so(self):
        with tempfile.TemporaryDirectory() as td:
            got, md = self.run_site(td, {'mode': 'perimeter_hedge'})
            area = got['best_design.json']['metrics']['field_area_ha']
            want = hedge_width_range(area)
            man = got['manifest.json']['layout_override']
            self.assertEqual(man['hedge_width_m'], want['default_m'])
            self.assertEqual(man['hedge_width_source'], 'default_for_field_area')
            self.assertEqual(got['best_design.json']['metrics']['hedge_width_m'], want['default_m'])
            self.assertEqual(got['rules.json']['hedge_width_range'], want)
            self.assertFalse(any('hedge width' in e for e in man['exceptions']))
            self.assertIn('the default width for a field this size', md)

    def test_HW3_owner_width_outside_the_range_is_allowed_and_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            got, _ = self.run_site(td, {'mode': 'perimeter_hedge', 'hedge_width_m': 15})    # 0.42 ha field: range 5 to 5 m
            man = got['manifest.json']['layout_override']
            self.assertEqual((man['hedge_width_m'], man['hedge_width_source']), (15.0, 'owner_set'))
            self.assertTrue(any('outside the default range' in e for e in man['exceptions']))
            self.assertEqual(got['best_design.json']['metrics']['hedge_width_m'], 15.0)

    def test_HW3_runs_without_a_hedge_carry_no_range(self):
        gold = json.loads((Path(__file__).parent / 'golden_designer_small.json').read_text())
        self.assertNotIn('hedge_width_range', gold['rules.json'])
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out'
            design(dg.write_site(td, layout_override={'mode': 'parallel_contour', 'alley_m': 30}), out, log=lambda *a: None)
            self.assertNotIn('hedge_width_range', json.loads((out / 'rules.json').read_text()))


if __name__ == '__main__':
    unittest.main()
