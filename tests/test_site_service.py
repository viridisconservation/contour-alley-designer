"""Site service: invariants SS1 to SS5. Offline: the builder's fetch is the fake from test_site_builder."""
import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_site_builder as tb
from contour import site_builder
from contour.site_service import SiteService, serve

TOKEN = 's' * 32
REQ = {'outline': tb.OUTLINE, 'name': 'Test field', 'land_cover': 'cropland', 'region': 'northeast'}


def wait(svc, bid, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        v = svc.get(bid)
        if v['state'] != 'running':
            return v
        time.sleep(0.02)
    raise AssertionError('build did not finish')


class Unit(unittest.TestCase):
    def test_SS1_result_is_the_builders(self):
        svc = SiteService(fetch=tb.Fake())
        view, created = svc.start(dict(REQ))
        self.assertTrue(created)
        self.assertRegex(view['build_id'], r'^build-[0-9a-f]{24}$')
        done = wait(svc, view['build_id'])
        self.assertEqual(done['state'], 'done')
        self.assertEqual(done['result'], site_builder.build(tb.OUTLINE, fetch=tb.Fake(), **tb.ARGS))

    def test_SS2_nothing_kept_past_an_hour_and_the_id_reveals_nothing(self):
        now = [0.0]
        svc = SiteService(fetch=tb.Fake(), clock=lambda: now[0])
        bid = svc.start(dict(REQ))[0]['build_id']
        wait(svc, bid)
        for secret in tb.SECRETS:
            self.assertNotIn(secret, bid)
        now[0] = 3601.0
        with self.assertRaises(Exception) as cm:
            svc.get(bid)
        self.assertEqual(cm.exception.status, 404)
        self.assertEqual(svc.builds, {})

    def test_SS3_same_request_is_fetched_once(self):
        gate, fake = threading.Event(), tb.Fake()
        slow = lambda url, data=None, timeout=None: (gate.wait(10), fake(url, data, timeout))[1]
        svc = SiteService(fetch=slow)
        first, created = svc.start(dict(REQ))
        again, created_again = svc.start(dict(REQ, outline=tb.OUTLINE + [tb.OUTLINE[0]]))          # a closed ring is the same field
        self.assertEqual((created, created_again, again['build_id']), (True, False, first['build_id']))
        gate.set()
        wait(svc, first['build_id'])
        self.assertEqual(svc.start(dict(REQ))[1], False)
        self.assertEqual(fake.calls.count(site_builder.SOURCES['elevation']), 1)

    def test_SS3_a_failed_build_can_be_started_again(self):
        svc = SiteService(fetch=tb.Fake(soil_down=True))
        bid = svc.start(dict(REQ))[0]['build_id']
        failed = wait(svc, bid)
        self.assertEqual((failed['state'], failed['error']['source']), ('failed', 'soil'))
        self.assertNotIn('result', failed)
        for secret in tb.SECRETS:
            self.assertNotIn(secret, json.dumps(failed))
        svc.fetch = tb.Fake()
        self.assertEqual(svc.start(dict(REQ))[1], True)
        self.assertEqual(wait(svc, bid)['state'], 'done')

    def test_SS5_bad_input_is_refused_before_queueing(self):
        svc = SiteService(fetch=tb.Fake(), limits={'builds_in_flight': 1})
        for edit, status in ((dict(outline=[[2.35, 48.85], [2.36, 48.85], [2.36, 48.86]]), 422), (dict(land_cover='car_park'), 422),
                             (dict(name=''), 422), (dict(owner='x'), 400)):
            with self.assertRaises(Exception) as cm:
                svc.start(dict(REQ, **edit))
            self.assertEqual(cm.exception.status, status, edit)
        self.assertEqual(svc.builds, {})
        gate = threading.Event()
        svc.fetch = lambda *a, **k: (gate.wait(10), b'{}')[1]
        svc.start(dict(REQ))
        with self.assertRaises(Exception) as cm:
            svc.start(dict(REQ, name='Another field'))
        self.assertEqual(cm.exception.status, 429)
        gate.set()


class Http(unittest.TestCase):
    def setUp(self):
        self.server, self.service = serve(port=0, token=TOKEN, fetch=tb.Fake())
        self.server.quiet = True
        self.base = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, token=TOKEN):
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(), method=method)
        if token:
            req.add_header('Authorization', 'Bearer ' + token)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_SS4_token_and_the_whole_flow(self):
        self.assertEqual(self.call('GET', '/healthz', token=None)[0], 200)
        self.assertEqual(self.call('POST', '/v1/site-builds', REQ, token=None)[0], 401)
        status, view = self.call('POST', '/v1/site-builds', REQ)
        self.assertEqual(status, 202, view)
        end = time.time() + 10
        while view['state'] == 'running' and time.time() < end:
            time.sleep(0.02)
            status, view = self.call('GET', '/v1/site-builds/' + view['build_id'])
        self.assertEqual((status, view['state'], view['result']['bundle']['schema']), (200, 'done', 'ContourSiteBundle-1'))
        self.assertIn('placement', view['result']['private'])
        self.assertEqual(self.call('GET', '/v1/site-builds/build-' + '0' * 24)[0], 404)
        self.assertEqual(self.call('POST', '/v1/sites', {})[0], 404)                # the design service's routes are not here
        with self.assertRaises(SystemExit):
            serve(host='0.0.0.0', port=0, token=None)


if __name__ == '__main__':
    unittest.main()
