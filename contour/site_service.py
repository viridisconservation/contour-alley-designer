"""Site service: the site builder over HTTP, for an app server that cannot run Python.

    CONTOUR_SERVICE_TOKEN=... python3 -m contour.site_service --host 0.0.0.0 --port 8081

A build asks four public services and can take minutes, so it is a job: start it, poll it, fetch it once.

    GET  /healthz
    POST /v1/site-builds            {"outline", "name", "land_cover", "region", "machinery_m"?} -> {"build_id", "state"}
    GET  /v1/site-builds/<build_id> {"build_id", "state": "running"|"done"|"failed", "error"?, "result"?}

This process sees where a field is. It is separate from the design service, which never does (SV3).

Invariants (docs/SITE_BUILDER.md):

SS1  Same builder. The result is ``site_builder.build`` unchanged.
SS2  Nothing is kept. Results live in memory only, are dropped an hour after they finish, and nothing is
     written to disk. Coordinates are never logged; a build id is a hash and reveals nothing.
SS3  The same request is the same build while it is held: it is not fetched twice.
SS4  Off the loopback address the service will not start without a token, and every /v1 request needs it.
SS5  Input is bounded (body size, builds in flight); every error is JSON; a refused outline is 422 with the
     builder's reason, checked before the job is queued.
"""
import argparse
import hashlib
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

from . import __version__
from . import site_builder
from .service import ENGINE, LOOPBACK, Refused, _canonical, make_handler

KEEP_S = 3600
LIMITS = {'body_bytes': 200_000, 'builds_in_flight': 8}
FIELDS = {'outline', 'name', 'land_cover', 'region', 'machinery_m'}


class SiteService:
    def __init__(self, fetch=site_builder.http_fetch, limits=None, keep_s=KEEP_S, clock=time.monotonic):
        self.fetch, self.keep_s, self.clock = fetch, keep_s, clock
        self.limits = dict(LIMITS, **(limits or {}))
        self.lock = threading.Lock()
        self.builds = {}                                  # id -> {'state', 'error', 'result', 'at'}; memory only (SS2)
        self.pool = ThreadPoolExecutor(max_workers=self.limits['builds_in_flight'], thread_name_prefix='site-build')

    def _sweep(self):
        now = self.clock()
        for bid in [b for b, v in self.builds.items() if v['state'] != 'running' and now - v['at'] > self.keep_s]:
            del self.builds[bid]

    def start(self, body):
        if set(body) - FIELDS:
            raise Refused(400, f'a site build takes {sorted(FIELDS)}')
        args = {'name': body.get('name'), 'land_cover': body.get('land_cover'), 'region': body.get('region'),
                'machinery_m': body.get('machinery_m', 5.0)}
        try:                                              # SS5: the builder's own input check, before anything is queued
            ring = site_builder.check_outline(body.get('outline'))
            site_builder.grid_mask(ring, site_builder.local_frame(ring))
            site_builder.check_site(**args)
        except site_builder.SiteBuildError as exc:
            raise Refused(422, str(exc), source=exc.source)
        bid = 'build-' + hashlib.sha256(_canonical([ring, args]).encode()).hexdigest()[:24]
        with self.lock:
            self._sweep()
            if bid in self.builds and self.builds[bid]['state'] != 'failed':                     # SS3
                return self.view(bid), False
            if sum(v['state'] == 'running' for v in self.builds.values()) >= self.limits['builds_in_flight']:
                raise Refused(429, 'too many site builds are running; try again later', retry_after_s=120)
            self.builds[bid] = {'state': 'running', 'error': None, 'result': None, 'at': self.clock()}
        self.pool.submit(self._run, bid, ring, args)
        return self.view(bid), True

    def _run(self, bid, ring, args):
        try:
            result, error = site_builder.build(ring, fetch=self.fetch, **args), None             # SS1
        except site_builder.SiteBuildError as exc:
            result, error = None, {'source': exc.source, 'message': str(exc)}
        except Exception as exc:                                                                  # never a traceback with coordinates
            result, error = None, {'source': 'site builder', 'message': f'internal error: {type(exc).__name__}'}
        with self.lock:
            self.builds[bid] = {'state': 'failed' if error else 'done', 'error': error, 'result': result, 'at': self.clock()}

    def view(self, bid):
        v = self.builds.get(bid)
        if v is None:
            raise Refused(404, 'no such site build; it may have expired. Start it again')
        out = {'schema': 'ContourSiteBuild-1', 'build_id': bid, 'state': v['state'], 'engine': {'name': ENGINE, 'version': __version__}}
        if v['error']:
            out['error'] = v['error']
        if v['result']:
            out['result'] = v['result']
        return out

    def get(self, bid):
        with self.lock:
            self._sweep()
            return self.view(bid)

    # the routes, in the shape contour.service.make_handler calls
    def route(self, method, parts, read_body):
        if method == 'POST' and parts == ['site-builds']:
            view, created = self.start(read_body())
            return (202 if created else 200), view
        if method == 'GET' and len(parts) == 2 and parts[0] == 'site-builds':
            return 200, self.get(parts[1])
        raise Refused(404, 'no such route')


def serve(host='127.0.0.1', port=8081, token=None, **kw):
    if host not in LOOPBACK and not token:
        raise SystemExit('refusing to listen off the loopback address without CONTOUR_SERVICE_TOKEN (SS4)')
    if token is not None and len(token) < 24:
        raise SystemExit('CONTOUR_SERVICE_TOKEN must be at least 24 characters (SS4)')
    service = SiteService(**kw)
    server = ThreadingHTTPServer((host, port), make_handler(service, token))
    server.daemon_threads = True
    return server, service


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=int(os.environ.get('PORT', 8081)))
    a = ap.parse_args()
    server, _ = serve(a.host, a.port, os.environ.get('CONTOUR_SERVICE_TOKEN') or None)
    print(f'{ENGINE} {__version__} site service on {a.host}:{a.port}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
