"""A yard as a land type: invariants YD1 to YD5.

YD1  ``yard`` is a land cover the site builder and the designer both accept.
YD2  Its rule keeps the middle of the lot open (tree cover up to one half) and plants native species only.
YD3  Easy options offer a yard one layout: a native hedge at the narrowest width, within the limit.
YD4  A yard is never scored: the designer and the service refuse with a plain reason and write nothing,
     and easy options carry no carbon, money, verdict or job layouts.
YD5  Nothing changes for the other land types.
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
from contour import site_builder
from contour.designer import design, prepare
from contour.easy import options
from contour.landscape import COVERS, YARD_NOT_SCORED, YARD_TREE_CAP, hedge_width_range, is_scored, rules


def yard_site(td, rows=9, cols=9):
    """A house lot: 9 x 9 cells of 5 m, about a fifth of a hectare."""
    from contour.terrain import synthetic_hillslope
    path = dg.write_site(td, land_cover='yard')
    f = synthetic_hillslope(rows=rows, cols=cols, cell_m=5.0, grade=0.03, undulation_m=0.3)
    field = json.loads((Path(td) / 'field.json').read_text())
    field.update(rows=f.rows, cols=f.cols, z=list(f.z))
    (Path(td) / 'field.json').write_text(json.dumps(field))
    return path


class Yard(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.site = yard_site(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_YD1_yard_is_a_land_cover_everywhere(self):
        self.assertIn('yard', COVERS)
        self.assertEqual(site_builder.COVERS, COVERS)
        site_builder.check_site(name='Home', land_cover='yard', region='northeast', machinery_m=5.0)
        ctx = prepare(self.site)
        self.assertEqual(ctx['cls']['land_cover'], 'yard')
        self.assertTrue(ctx['cls']['design_family'].startswith('yard_planting_'))

    def test_YD2_the_rule_keeps_the_middle_open_and_plants_natives(self):
        rule = rules(prepare(self.site)['cls'])
        self.assertEqual(rule['tree_fraction_cap'], YARD_TREE_CAP)
        self.assertEqual(YARD_TREE_CAP, 0.5)
        self.assertTrue(rule['native_species_only'])
        self.assertFalse(rule['strips'])
        self.assertEqual(rule['fertilizer'], 'none')

    def test_YD3_one_native_hedge_at_the_narrowest_width(self):
        out = options(self.site)
        self.assertEqual([o['id'] for o in out['options']], ['hedge'])
        hedge = out['options'][0]
        area = out['field_area_ha']
        self.assertAlmostEqual(area, 81 * 25 / 1e4)
        self.assertEqual(hedge['layout'], {'mode': 'perimeter_hedge', 'hedge_width_m': hedge_width_range(area)['min_m'], 'planting': 'native'})
        self.assertEqual(hedge['layout']['hedge_width_m'], 5.0)
        self.assertLessEqual(hedge['preview']['figures']['tree_share'], YARD_TREE_CAP)
        self.assertGreater(hedge['preview']['figures']['tree_share'], 0.25, 'the old field limit is what kept a yard out')
        self.assertIn('yard', hedge['title'])
        self.assertEqual({s['id'] for s in out['skipped']}, {'rows', 'hedge-and-rows'})
        for s in out['skipped']:
            self.assertIn('a yard is offered a hedge', s['reason'])
        self.assertEqual(options(self.site), out)

    def test_YD3_a_lot_too_small_for_any_hedge_is_told_so(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        out = options(yard_site(td.name, rows=3, cols=3))                # 15 m across: a 5 m ring is 8 of 9 cells
        self.assertEqual(out['options'], [])
        self.assertIn("this land's limit is 0.5", next(s['reason'] for s in out['skipped'] if s['id'] == 'hedge'))

    def test_YD4_a_yard_is_never_scored(self):
        self.assertFalse(is_scored('yard'))
        out = options(self.site)
        self.assertIs(out['sketch_only'], True)
        self.assertEqual(out['job_layouts'], [])
        self.assertIn('not given carbon, money or a verdict', out['note'])
        self.assertNotRegex(json.dumps(out['options']), r'tCO2|usd|confirmed|come from a scored run')
        target = Path(self.td.name) / 'out'
        with self.assertRaises(ValueError) as caught:
            design(self.site, target, log=lambda *_: None)
        self.assertEqual(str(caught.exception), YARD_NOT_SCORED)
        self.assertFalse(target.exists(), 'a refused run writes nothing')
        with self.assertRaises(ValueError):
            design(self.site, target, log=lambda *_: None, layout_override=out['options'][0]['layout'])
        self.assertFalse(target.exists())

    def test_YD4_the_service_refuses_a_yard_job(self):
        import test_service as ts

        class One(ts.Live):
            def runTest(self):
                pass
        live = One()
        live.setUp()
        self.addCleanup(live.tearDown)
        site = json.loads(self.site.read_text())
        _, made = live.call('POST', '/v1/sites', ts.bundle(site={k: v for k, v in site.items() if k in ('name', 'land_cover', 'region', 'soil', 'machinery_m')} | {'land_cover': 'yard'}))
        sid = made['site_id']
        self.assertEqual(made['landscape']['land_cover'], 'yard')
        _, got = live.call('GET', f'/v1/sites/{sid}/options')
        self.assertIs(got['sketch_only'], True)
        refused = live.call('POST', '/v1/jobs', {'site_id': sid, 'name': 'Yard', 'layouts': [{'id': 'designer-choice', 'label': 'x'}]})
        self.assertEqual(refused[0], 422)
        self.assertIn('planting sketch, not a scored plan', json.dumps(refused[1]))

    def test_YD5_other_land_types_are_unchanged(self):
        for cover, cap in (('cropland', 0.25), ('hay_pasture', 0.25), ('native_grassland', 0.05)):
            self.assertTrue(is_scored(cover))
            td = tempfile.TemporaryDirectory()
            self.addCleanup(td.cleanup)
            ctx = prepare(dg.write_site(td.name, land_cover=cover))
            self.assertEqual(ctx['rule']['tree_fraction_cap'], cap)
            self.assertEqual(ctx['rule']['native_species_only'], cover == 'native_grassland')
            self.assertNotIn('scored', ctx['rule'], 'the rule is written into reports and must not grow a key')
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        out = options(dg.write_site(td.name))
        self.assertIs(out['sketch_only'], False)
        self.assertEqual(out['job_layouts'][0]['id'], 'designer-choice')
        self.assertIn('scored run', out['note'])


if __name__ == '__main__':
    unittest.main()
