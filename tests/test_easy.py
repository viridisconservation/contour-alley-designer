"""Easy options: invariants EZ1 to EZ6."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import designer_golden as dg
import test_service as ts
from contour import consultation
from contour.designer import prepare
from contour.easy import SCHEMA, _alleys, options
from contour.landscape import hedge_width_range
from contour.preview import preview
from contour.service import Service

CONFIGS = ROOT / 'configs'


def site_with(td, **edits):
    path = dg.write_site(td)
    site = json.loads(path.read_text())
    site.update(edits)
    path.write_text(json.dumps(site))
    return path


class Easy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory()
        cls.site = dg.write_site(cls.td.name)
        cls.out = options(cls.site)

    @classmethod
    def tearDownClass(cls):
        cls.td.cleanup()

    def test_EZ1_every_option_is_the_engines_own_preview(self):
        self.assertEqual(self.out['schema'], SCHEMA)
        self.assertTrue(self.out['options'])
        for o in self.out['options']:
            self.assertEqual(o['preview'], preview(self.site, o['layout']), o['id'])

    def test_EZ1_refused_layouts_are_skipped_with_the_engines_reason(self):
        with tempfile.TemporaryDirectory() as td:
            out = options(site_with(td, land_cover='native_grassland'))
        offered, skipped = {o['id'] for o in out['options']}, {s['id']: s['reason'] for s in out['skipped']}
        self.assertEqual(offered | set(skipped), {'hedge', 'rows', 'hedge-and-rows'})
        self.assertFalse(offered & set(skipped))
        for o in out['options']:                                                   # NG1: the grassland cap is never lifted
            self.assertLessEqual(o['preview']['figures']['tree_share'], out['tree_cover_limit'] + 1e-9)
        self.assertTrue(skipped)
        self.assertTrue(all(isinstance(r, str) and r for r in skipped.values()))

    def test_EZ2_no_option_plants_more_than_the_lands_limit(self):
        for name in ('site-franklin-vt-cropland.json', 'site-hall-ne-cropland.json'):
            out = options(CONFIGS / name)
            rule = prepare(CONFIGS / name)['rule']
            self.assertEqual(out['tree_cover_limit'], rule['tree_fraction_cap'])
            for o in out['options']:
                self.assertLessEqual(o['preview']['figures']['tree_share'], rule['tree_fraction_cap'] + 1e-9, (name, o['id']))
                self.assertFalse([e for e in o['preview']['exceptions'] if 'above the search cap' in e], (name, o['id']))

    def test_EZ3_defaults_come_from_the_engine(self):
        ctx = prepare(self.site)
        by = {o['id']: o for o in self.out['options']}
        width = hedge_width_range(self.out['field_area_ha'])
        self.assertEqual(self.out['hedge_width_range'], width)
        if 'hedge' in by:
            self.assertEqual(by['hedge']['layout'], {'mode': 'perimeter_hedge', 'hedge_width_m': width['default_m'], 'planting': 'native'})
        if 'rows' in by:
            m = float(ctx['site']['machinery_m'])
            passes = by['rows']['layout']['alley_m'] / m
            self.assertEqual(passes, int(passes))                                  # CA1
            self.assertGreaterEqual(passes, ctx['rule']['min_alley_machinery_passes'])
            self.assertIn(by['rows']['layout']['mode'], ctx['rule']['modes'])
        self.assertEqual(_alleys(12.0, 2), [24.0, 36.0, 60.0])
        self.assertEqual(_alleys(5.0, 2), [20.0, 30.0, 40.0, 60.0])
        self.assertEqual(_alleys(30.0, 2), [60.0])

    def test_EZ3_plain_land_is_not_offered_contour_rows(self):
        out = options(CONFIGS / 'site-hall-ne-cropland.json')
        self.assertEqual([o['id'] for o in out['options']], ['hedge'])
        self.assertEqual([s['id'] for s in out['skipped']], ['rows', 'hedge-and-rows'])

    def test_EZ4_fixed_order_and_repeatable(self):
        order = ['hedge', 'rows', 'hedge-and-rows']
        ids = [o['id'] for o in self.out['options']]
        self.assertEqual(ids, [i for i in order if i in ids])
        self.assertEqual(json.dumps(options(self.site), sort_keys=True), json.dumps(self.out, sort_keys=True))

    def test_EZ5_geometry_only(self):
        self.assertEqual(self.out['claim_class'], 'derived')
        keys = set(self.out) | {k for o in self.out['options'] for k in list(o) + list(o['preview']) + list(o['preview']['figures'])}
        for word in ('tco2e', 'usd', 'verdict', 'npv', 'carbon', 'score'):
            self.assertFalse([k for k in keys if word in k.lower()], word)

    def test_EZ6_job_layouts_make_a_valid_run_file(self):
        layouts = self.out['job_layouts']
        self.assertEqual(layouts[0], {'id': 'designer-choice', 'label': "The designer's own choice"})
        self.assertEqual([l['id'] for l in layouts[1:]], [o['id'] for o in self.out['options']])
        run = Path(self.td.name) / 'run.json'
        run.write_text(json.dumps({'schema': consultation.SCHEMA, 'name': 'Easy', 'date': '2026-12-05', 'site': 'site.json',
                                   'engine': self.out['engine'], 'layouts': layouts}))
        spec, _ = consultation.load_run_file(run)
        self.assertEqual(len(spec['layouts']), len(layouts))

    def test_service_serves_the_same_answer_and_keeps_it(self):
        with tempfile.TemporaryDirectory() as td:
            svc = Service(td, runner=lambda d: None)
            try:
                sid = svc.add_site(ts.bundle())['site_id']
                first = svc.options(sid)
                self.assertEqual(first, json.loads(json.dumps(options(Path(td) / 'sites' / sid / 'site.json'))))
                self.assertTrue((Path(td) / 'sites' / sid / 'options.json').is_file())
                self.assertEqual(svc.options(sid), first)
                status, _ = svc.submit({'site_id': sid, 'name': 'Easy', 'date': '2026-12-05', 'layouts': first['job_layouts']})
                self.assertEqual(status['total'], len(first['job_layouts']))
            finally:
                svc.close()


if __name__ == '__main__':
    unittest.main()
