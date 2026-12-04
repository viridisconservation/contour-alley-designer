"""Consultation run file: invariants CR1 to CR6."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import designer_golden as dg
from contour import __version__, _land_package
from contour.consultation import RunFileError, input_hashes, load_run_file, run, summarize

LAYOUTS = [{'id': 'searched', 'label': 'Designer search'},
           {'id': 'contour-30', 'layout_override': {'mode': 'parallel_contour', 'alley_m': 30}},
           {'id': 'hedge-5', 'label': 'Hedge, 5 m', 'layout_override': {'mode': 'perimeter_hedge', 'hedge_width_m': 5}}]


def write_run(td, **edits):
    td = Path(td)
    if not (td / 'site.json').exists():
        dg.write_site(td)
    spec = {'schema': 'ViridisConsultationRun-1', 'name': 'Test study', 'date': '2026-12-03',
            'engine': {'name': 'contour-alley-designer', 'version': __version__}, 'site': 'site.json', 'layouts': LAYOUTS}
    spec.update(edits)
    spec = {k: v for k, v in spec.items() if v is not None}
    (td / 'run.json').write_text(json.dumps(spec))
    return td / 'run.json'


class RunFile(unittest.TestCase):
    def refused(self, needle, **edits):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(RunFileError) as cm:
                run(write_run(td, **edits), Path(td) / 'out', log=lambda *a: None)
            self.assertIn(needle, str(cm.exception))
            self.assertFalse((Path(td) / 'out').exists())             # nothing ran, nothing written

    def test_CR1_version_pin(self):
        self.refused('CR1', engine={'name': 'contour-alley-designer', 'version': '0.0.1'})
        self.refused('CR1', engine={'name': 'something-else', 'version': __version__})
        self.refused('CR1', engine=__version__)

    def test_CR2_input_hash_mismatch_refused(self):
        self.refused('CR2', inputs_sha256={'field': '0' * 64})
        self.refused('CR2', inputs_sha256={'site': 'abc'})

    def test_CR6_strict_file(self):
        self.refused('CR6', latitude=44.1)
        self.refused('CR6', owner='someone')
        self.refused('CR6', layouts=[{'id': 'a'}, {'id': 'a'}])
        self.refused('CR6', layouts=[{'id': '../escape'}])
        self.refused('CR6', layouts=[{'id': 'Upper Case'}])
        self.refused('CR6', layouts=[{'id': 'a', 'coordinates': [1, 2]}])
        self.refused('CR6', site={'field': 'inline'})
        self.refused('CR5', date='3 December 2026')
        self.refused('schema', schema='Other-1')
        self.refused('non-empty', layouts=[])
        self.refused('not found', site='missing.json')

    def test_CR6_shipped_example_names_no_position_and_loads(self):
        path = ROOT / 'configs' / 'consultation-franklin-vt-example.json'
        spec, site = load_run_file(path)
        self.assertEqual(site.name, 'site-franklin-vt-cropland.json')
        self.assertEqual(len(spec['layouts']), 8)
        text = path.read_text().lower()
        for word in ('lat', 'lon', 'coordinate', 'owner', 'address', 'parcel'):
            self.assertNotIn(f'"{word}', text)


class Study(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls.tmp.name)
        cls.run_file = write_run(cls.td)
        cls.summary = run(cls.run_file, cls.td / 'out', log=lambda *a: None)
        cls.again = run(cls.run_file, cls.td / 'again', jobs=2, log=lambda *a: None)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_CR2_inputs_recorded(self):
        rec = json.loads((self.td / 'out' / 'run_record.json').read_text())
        self.assertEqual(rec['inputs_sha256'], input_hashes(self.td / 'site.json'))
        self.assertEqual(set(rec['inputs_sha256']), {'site', 'field', 'climate_normals', 'wind', 'species_file'})
        self.assertEqual(rec['engine']['version'], __version__)
        self.assertEqual(rec['run_file'], json.loads(self.run_file.read_text()))
        with tempfile.TemporaryDirectory() as td:                       # the recorded hashes pin a rerun
            pinned = write_run(self.td, inputs_sha256=rec['inputs_sha256'])
            self.assertEqual(load_run_file(pinned)[0]['inputs_sha256'], rec['inputs_sha256'])
        write_run(self.td)

    def test_CR3_each_layout_is_a_designer_run_and_figures_match_its_files(self):
        rows = {r['id']: r for r in self.summary['layouts']}
        self.assertEqual(list(rows), ['searched', 'contour-30', 'hedge-5'])
        for lid, r in rows.items():
            out = self.td / 'out' / lid
            self.assertIsNone(r['error'], lid)
            best = json.loads((out / 'best_design.json').read_text())
            m = best['metrics']
            self.assertEqual(r['tree_area_ha'], m['tree_area_ha'])
            self.assertEqual(r['tree_share'], m['tree_cells'] / m['field_cells'])
            self.assertEqual(r['plants_total'], json.loads((out / 'implementation.json').read_text())['plants_total'])
            self.assertEqual(r['verdict'], json.loads((out / 'success.json').read_text())['verdict'])
            self.assertEqual(r, dict(summarize(out), id=lid, label=r['label'], error=None))
            self.assertEqual(_land_package.validate(json.loads((out / 'land_package.json').read_text()))[0], [])
        self.assertEqual((rows['searched']['layout_source'], rows['contour-30']['layout_source']), ('searched', 'owner_set'))
        self.assertEqual((rows['contour-30']['mode'], rows['contour-30']['alley_m']), ('parallel_contour', 30.0))
        self.assertEqual((rows['hedge-5']['hedge_width_m'], rows['hedge-5']['alley_m']), (5.0, None))
        self.assertEqual(rows['hedge-5']['hedge_share'], rows['hedge-5']['tree_share'])
        self.assertEqual(rows['searched']['hedge_share'], 0.0)
        # the searched layout is the designer's own run of the same site: it matches the golden
        gold = json.loads((Path(__file__).parent / 'golden_designer_small.json').read_text())
        self.assertEqual(dg.differences(dg.collect(self.td / 'out' / 'searched'), gold), [])

    def test_CR4_new_directory_only(self):
        with self.assertRaises(FileExistsError):
            run(self.run_file, self.td / 'out', log=lambda *a: None)

    def test_CR4_a_failed_layout_is_recorded_not_hidden(self):
        with tempfile.TemporaryDirectory() as td:
            rf = write_run(td, layouts=[LAYOUTS[1], {'id': 'bad', 'layout_override': {'mode': 'parallel_contour', 'alley_m': 12}}])
            s = run(rf, Path(td) / 'out', log=lambda *a: None)
            good, bad = s['layouts']
            self.assertIsNone(good['error'])
            self.assertIn('CA1', bad['error'])
            self.assertNotIn('tree_share', bad)
            self.assertIn('not run', (Path(td) / 'out' / 'summary.md').read_text())

    def test_CR5_same_run_file_same_bytes(self):
        a, b = self.td / 'out', self.td / 'again'
        self.assertEqual((a / 'summary.json').read_bytes(), (b / 'summary.json').read_bytes())
        self.assertEqual((a / 'run_record.json').read_bytes(), (b / 'run_record.json').read_bytes())
        for lay in LAYOUTS:
            names = sorted(p.name for p in (a / lay['id']).iterdir())
            self.assertEqual(names, sorted(p.name for p in (b / lay['id']).iterdir()))
            for n in names:
                self.assertEqual((a / lay['id'] / n).read_bytes(), (b / lay['id'] / n).read_bytes(), (lay['id'], n))
            pkg = json.loads((a / lay['id'] / 'land_package.json').read_text())
            self.assertEqual(pkg['created'], '2026-12-03')               # dated from the run file, not the clock

    def test_summary_is_labelled_as_model_output(self):
        md = (self.td / 'out' / 'summary.md').read_text()
        self.assertIn('(simulated)', md)
        self.assertIn('not a field guarantee', md)
        self.assertEqual(self.summary['claim_class'], 'simulated')
        self.assertIn('| Hedge, 5 m |', md)


if __name__ == '__main__':
    unittest.main()
