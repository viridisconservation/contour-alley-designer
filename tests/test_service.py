"""Design service over HTTP: invariants SV1 to SV9."""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import designer_golden as dg
from contour import __version__, _land_package
from contour.preview import preview
from contour.service import Service, serve

TOKEN = 't' * 32
HEDGE = {'mode': 'perimeter_hedge', 'hedge_width_m': 5}


def bundle(**edits):
    """The small synthetic site as a bundle: no file paths, no position."""
    with tempfile.TemporaryDirectory() as td:
        site = json.loads(dg.write_site(td).read_text())
        files = {k: json.loads((Path(td) / site[k]).read_text()) for k in ('field', 'climate_normals', 'wind')}
    files['field'].update(origin_m=[0, 0], crs='LOCAL')
    b = {'schema': 'ContourSiteBundle-1', **files,
         'site': {k: v for k, v in site.items() if k not in ('field', 'climate_normals', 'wind', 'species_file')}}
    b.update(edits)
    return b


class Live(unittest.TestCase):
    """One server per test, on a free loopback port."""
    token = TOKEN
    runner = None
    limits = None

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.server, self.service = serve(self.td.name, port=0, token=self.token, runner=self.runner, limits=self.limits)
        self.server.quiet = True
        self.base = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.service.close()
        self.td.cleanup()

    def call(self, method, path, body=None, token=TOKEN, raw=False):
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if token:
            req.add_header('Authorization', 'Bearer ' + token)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                out = r.read()
                return r.status, (out if raw else json.loads(out))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def site(self):
        status, got = self.call('POST', '/v1/sites', bundle())
        self.assertEqual(status, 200, got)
        return got['site_id']

    def wait(self, jid, seconds=180):
        end = time.time() + seconds
        while time.time() < end:
            status, got = self.call('GET', f'/v1/jobs/{jid}')
            if got['state'] in ('done', 'failed'):
                return got
            time.sleep(0.2)
        self.fail('job did not finish')


class Sites(Live):
    def test_SV2_same_bundle_same_id_written_once(self):
        a, b = self.site(), self.site()
        self.assertEqual(a, b)
        self.assertRegex(a, r'^site-[0-9a-f]{24}$')
        self.assertEqual([p.name for p in (Path(self.td.name) / 'sites').iterdir()], [a])
        status, got = self.call('POST', '/v1/sites', bundle(site=dict(bundle()['site'], machinery_m=6.0)))
        self.assertNotEqual(got['site_id'], a)
        self.assertGreater(got['field_area_ha'], 0)
        self.assertEqual(got['engine']['version'], __version__)
        self.assertEqual(set(got['hedge_width_range']) >= {'min_m', 'default_m', 'max_m'}, True)

    def test_SV2_refused_bundles_leave_nothing(self):
        bad = [bundle(schema='Other-1'), bundle(extra=1), bundle(field='field.json'),
               bundle(site=dict(bundle()['site'], field='../../etc/passwd')),
               bundle(site=dict(bundle()['site'], layout_override=HEDGE)),
               bundle(site=dict(bundle()['site'], land_cover='car_park'))]
        for b in bad:
            status, got = self.call('POST', '/v1/sites', b)
            self.assertIn(status, (400, 422), got)
            self.assertIn('error', got)
        self.assertEqual(list((Path(self.td.name) / 'sites').iterdir()), [])

    def test_SV3_position_refused_and_never_returned(self):
        b = bundle()
        for where, edit in (('field.origin_m', dict(field=dict(b['field'], origin_m=[512300, 4912000]))),
                            ('field.crs', dict(field=dict(b['field'], crs='EPSG:32618'))),
                            ('climate_normals.lat', dict(climate_normals=dict(b['climate_normals'], lat=44.0))),
                            ('site.notes.Longitude', dict(site=dict(b['site'], notes={'Longitude': -72.0})))):
            status, got = self.call('POST', '/v1/sites', bundle(**edit))
            self.assertEqual((status, got.get('invariant')), (400, 'SV3'), got)
            self.assertIn(where, got['error'])
        sid = self.site()
        status, got = self.call('POST', '/v1/preview', {'site_id': sid, 'layout': HEDGE})
        text = json.dumps(got).lower()
        for word in ('"lat"', '"lon"', 'latitude', 'longitude', 'origin_m', 'epsg'):
            self.assertNotIn(word, text)


class Preview(Live):
    def test_SV1_preview_is_the_library_call(self):
        sid = self.site()
        for layout in (HEDGE, {'mode': 'parallel_contour', 'alley_m': 30}):
            status, got = self.call('POST', '/v1/preview', {'site_id': sid, 'layout': layout})
            self.assertEqual(status, 200, got)
            want = preview(Path(self.td.name) / 'sites' / sid / 'site.json', layout)
            self.assertEqual(got, json.loads(json.dumps(want)))

    def test_SV7_engine_refusal_is_a_message(self):
        sid = self.site()
        status, got = self.call('POST', '/v1/preview', {'site_id': sid, 'layout': {'mode': 'parallel_contour', 'alley_m': 32}})
        self.assertEqual(status, 422)
        self.assertIn('CA1', got['error'])
        self.assertEqual(self.call('POST', '/v1/preview', {'site_id': 'site-' + '0' * 24, 'layout': HEDGE})[0], 404)
        self.assertEqual(self.call('POST', '/v1/preview', b'not json')[0], 400)
        self.assertEqual(self.call('GET', '/v1/nothing')[0], 404)
        self.assertEqual(self.call('GET', '/v1/jobs/..%2F..')[0], 404)


class Auth(Live):
    def test_SV6_token_required_on_v1_only(self):
        self.assertEqual(self.call('GET', '/healthz', token=None)[0], 200)
        for tok in (None, 'wrong' * 8, TOKEN[:-1]):
            status, got = self.call('POST', '/v1/sites', bundle(), token=tok)
            self.assertEqual((status, got.get('invariant')), (401, 'SV6'))
        self.assertEqual(list((Path(self.td.name) / 'sites').iterdir()), [])

    def test_SV6_will_not_start_exposed_without_a_token(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(SystemExit) as cm:
                serve(td, host='0.0.0.0', port=0, token=None)
            self.assertIn('SV6', str(cm.exception))
            with self.assertRaises(SystemExit):
                serve(td, host='0.0.0.0', port=0, token='short')


class Limits(Live):
    limits = {'body_bytes': 200_000, 'field_cells': 100, 'layouts': 2}

    def test_SV7_bounds(self):
        status, got = self.call('POST', '/v1/sites', bundle())                     # 12 x 14 = 168 cells
        self.assertEqual((status, got.get('invariant')), (413, 'SV7'))
        self.assertEqual(self.call('POST', '/v1/sites', b'{"pad": "' + b'x' * 300_000 + b'"}')[0], 413)


class Jobs(Live):
    def test_SV4_SV9_job_runs_once_and_gives_a_receipt(self):
        sid = self.site()
        req = {'site_id': sid, 'name': 'Service test', 'date': '2026-12-04',
               'layouts': [{'id': 'hedge-5', 'label': 'Hedge, 5 m', 'layout_override': HEDGE}]}
        status, first = self.call('POST', '/v1/jobs', req)
        self.assertEqual(status, 202, first)
        jid = first['job_id']
        self.assertRegex(jid, r'^job-[0-9a-f]{24}$')
        status, again = self.call('POST', '/v1/jobs', req)                         # SV4
        self.assertEqual((status, again['job_id']), (200, jid))
        if first['state'] != 'done':
            code, early = self.call('GET', f'/v1/jobs/{jid}/receipt')
            if code == 409:                                                        # SV9
                self.assertEqual(early['invariant'], 'SV9')
        self.assertEqual(self.call('POST', '/v1/preview', {'site_id': sid, 'layout': HEDGE})[0], 200)   # SV5
        done = self.wait(jid)
        self.assertEqual(done['state'], 'done', done)
        status, receipt = self.call('GET', f'/v1/jobs/{jid}/receipt')
        self.assertEqual((status, receipt['schema'], receipt['job_id']), (200, 'ContourReceipt-1', jid))
        self.assertEqual(receipt['engine']['version'], __version__)
        pkg = receipt['layouts'][0]['land_package']
        self.assertEqual(_land_package.validate(pkg)[0], [])
        status, html = self.call('GET', f'/v1/jobs/{jid}/layouts/hedge-5/report', raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b'<html', html[:200].lower())
        self.assertEqual(self.call('POST', '/v1/jobs', req)[0], 200)               # still the same job after it finished
        self.assertEqual(len(list((Path(self.td.name) / 'jobs').iterdir())), 1)

    def test_SV7_bad_jobs_refused_before_queueing(self):
        sid = self.site()
        ok = {'site_id': sid, 'name': 'n', 'date': '2026-12-04', 'layouts': [{'id': 'a', 'layout_override': HEDGE}]}
        for edit, code in ((dict(layouts=[]), 413), (dict(layouts=[{'id': 'a'}] * 9), 413),
                           (dict(layouts=[{'id': '../x'}]), 422), (dict(date='tomorrow'), 422),
                           (dict(layouts=[{'id': 'a', 'layout_override': {'mode': 'parallel_contour', 'alley_m': 32}}]), 422),
                           (dict(engine_version='0.0.1'), 409), (dict(name=''), 400), (dict(owner='x'), 400)):
            status, got = self.call('POST', '/v1/jobs', dict(ok, **edit))
            self.assertEqual(status, code, got)
        self.assertEqual(list((Path(self.td.name) / 'jobs').iterdir()), [])


class Queue(Live):
    limits = {'queued_jobs': 1}
    gate = threading.Event()

    @staticmethod
    def runner(job_dir):
        Queue.gate.wait(30)
        return 'stopped by the test'

    def test_SV5_full_queue_answers_429_and_crash_is_reported(self):
        Queue.gate.clear()
        sid = self.site()
        req = lambda n: {'site_id': sid, 'name': n, 'date': '2026-12-04', 'layouts': [{'id': 'a', 'layout_override': HEDGE}]}
        status, one = self.call('POST', '/v1/jobs', req('one'))
        self.assertEqual(status, 202)
        status, two = self.call('POST', '/v1/jobs', req('two'))
        self.assertEqual(status, 429, two)
        self.assertEqual(len(list((Path(self.td.name) / 'jobs').iterdir())), 1)    # the refused job left nothing
        Queue.gate.set()
        done = self.wait(one['job_id'], 10)
        self.assertEqual((done['state'], done['layouts'][0]['error']), ('failed', 'stopped by the test'))
        self.assertEqual(self.call('GET', f"/v1/jobs/{one['job_id']}/receipt")[0], 409)


class Place(Live):
    """SV10: a waiting job says how many are before it."""
    limits = {'queued_jobs': 4}
    gate = threading.Event()

    @staticmethod
    def runner(job_dir):
        Place.gate.wait(30)
        return 'stopped by the test'

    def test_SV10_a_waiting_job_reports_its_place(self):
        Place.gate.clear()
        sid = self.site()
        req = lambda n, ids: {'site_id': sid, 'name': n, 'date': '2026-12-04',
                              'layouts': [{'id': i, 'layout_override': HEDGE} for i in ids]}
        jobs = [self.call('POST', '/v1/jobs', req(n, ids))[1] for n, ids in (('one', 'ab'), ('two', 'a'), ('three', 'abc'))]
        got = [self.call('GET', f"/v1/jobs/{j['job_id']}")[1] for j in jobs]
        self.assertEqual([(g['state'], g['ahead'], g['layouts_ahead']) for g in got],
                         [('queued', 0, 0), ('queued', 1, 2), ('queued', 2, 3)])
        self.assertEqual(jobs[2]['ahead'], 2)                                      # the answer to the submit carries it too
        for g in got:                                                              # counts only: no other job is named
            others = [j['job_id'] for j in jobs if j['job_id'] != g['job_id']]
            self.assertFalse(any(o in json.dumps(g) for o in others))
        Place.gate.set()
        for j in jobs:
            done = self.wait(j['job_id'], 10)
            self.assertEqual(done['state'], 'failed')
            self.assertNotIn('ahead', done)
            self.assertNotIn('layouts_ahead', done)
        self.assertEqual(self.service.order, [])

    def test_SV10_layouts_left_reads_progress(self):
        Place.gate.clear()
        sid = self.site()
        status, one = self.call('POST', '/v1/jobs', {'site_id': sid, 'name': 'one', 'date': '2026-12-04',
                                                     'layouts': [{'id': i, 'layout_override': HEDGE} for i in 'abc']})
        out = Path(self.td.name) / 'jobs' / one['job_id'] / 'out'
        self.assertEqual(self.service._layouts_left(one['job_id']), 3)
        out.mkdir(exist_ok=True)
        (out / 'status.json').write_text(json.dumps({'total': 3, 'done': 2}))
        self.assertEqual(self.service._layouts_left(one['job_id']), 1)
        (out / 'status.json').write_text('{half')
        self.assertEqual(self.service._layouts_left(one['job_id']), 3)
        (out / 'status.json').unlink()
        Place.gate.set()
        self.wait(one['job_id'], 10)


class Restart(unittest.TestCase):
    def test_SV8_unfinished_job_is_queued_again_under_the_same_id(self):
        with tempfile.TemporaryDirectory() as td:
            ran = []
            first = Service(td, runner=lambda d: ran.append(d.name) or 'interrupted')
            sid = first.add_site(bundle())['site_id']
            status, _ = first.submit({'site_id': sid, 'name': 'n', 'date': '2026-12-04',
                                      'layouts': [{'id': 'a', 'layout_override': HEDGE}]})
            jid = status['job_id']
            first.close()
            first.thread.join(10)
            (Path(td) / 'jobs' / jid / 'out').mkdir(exist_ok=True)                 # half-written output of a killed run
            (Path(td) / 'jobs' / jid / 'failed.txt').unlink(missing_ok=True)
            seen = threading.Event()
            second = Service(td, runner=lambda d: (ran.append(d.name), seen.set(), None)[2])
            self.assertTrue(seen.wait(10))
            second.close()
            self.assertEqual(ran, [jid, jid])
            self.assertFalse((Path(td) / 'jobs' / jid / 'out').exists())           # stale output cleared before the rerun


if __name__ == '__main__':
    unittest.main()
