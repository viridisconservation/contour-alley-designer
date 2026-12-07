"""Design service: the engine contract over HTTP, for an app that cannot run Python itself.

One process, standard library only. It answers the four calls in docs/APP_ENGINE_CONTRACT.md and
computes nothing of its own: a preview is ``contour.preview.preview`` and a scored job is
``python3 -m contour.consultation`` in a separate process.

    python3 -m contour.service --data /var/lib/contour --port 8080

Routes (all JSON):

    GET  /healthz                              engine name and version; no token needed
    POST /v1/sites                             a site bundle  -> {"site_id": ...}
    POST /v1/preview                           {"site_id", "layout"} -> ContourPreview-1
    POST /v1/jobs                              {"site_id", "name", "layouts", "date"?} -> ContourJobStatus-1
    GET  /v1/sites/<site_id>/options           ContourEasyOptions-1: up to three ready layouts with previews
    GET  /v1/jobs/<job_id>                     ContourJobStatus-1
    GET  /v1/jobs/<job_id>/receipt             ContourReceipt-1, once the job has finished
    GET  /v1/jobs/<job_id>/layouts/<id>/report the layout's report.html

Invariants (docs/DESIGN_SERVICE.md):

SV1  Same engine. Every figure comes from the preview or the consultation run unchanged.
SV2  A site is stored under an id made from its content. The same bundle gives the same id and is
     written once. A bundle the engine cannot load is refused and nothing is kept.
SV3  No position. A bundle that carries map coordinates anywhere is refused, and the field grid must be in a
     local frame (origin_m [0, 0], crs "LOCAL"); nothing sent back has any.
SV4  A repeat request is the same job (JR1): it returns the job that exists and never runs twice.
SV5  A job runs in its own process and the queue is bounded. A full queue answers 429; a preview is
     answered while a job runs.
SV6  Off the loopback address the service will not start without a token, and every /v1 request must
     carry it. The token is compared in constant time and never logged.
SV7  Input is bounded: body size, field cells and layouts per job. Every error is JSON with a message.
SV8  A job found unfinished when the service starts is queued again under the same id.
SV9  A receipt is served only for a finished job; before that the answer is 409 with the status.
SV10 A job that has not started says where it stands: `ahead` is the number of jobs before it, the
     running one included, and `layouts_ahead` the layouts those jobs still have to work out. Both are
     counts and name no other job. A job that has started, finished or failed carries neither.
"""
import argparse
import datetime
import hashlib
import hmac
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__
from . import consultation
from .designer import SITE_KEYS, prepare
from .easy import options as easy_options
from .landscape import YARD_NOT_SCORED, hedge_width_range, is_scored
from .preview import preview

ENGINE = consultation.ENGINE
BUNDLE_SCHEMA = 'ContourSiteBundle-1'
BUNDLE_KEYS = {'schema', 'site', 'field', 'climate_normals', 'wind', 'species'}
FILE_KEYS = ('field', 'climate_normals', 'wind')
# what a site may set in a bundle: the site file's keys less the file paths and the layout (a layout is per request)
SITE_FIELDS = SITE_KEYS - {'field', 'climate_normals', 'wind', 'species_file', 'layout_override'}
POSITION_KEYS = {'lat', 'lon', 'lng', 'latitude', 'longitude', 'origin_m', 'bbox', 'geometry', 'coordinates',
                 'centroid', 'address', 'parcel_id'}                              # SV3
SITE_ID = re.compile(r'^site-[0-9a-f]{24}$')
JOB_ID = re.compile(r'^job-[0-9a-f]{24}$')
LIMITS = {'body_bytes': 8_000_000, 'field_cells': 40_000, 'layouts': 8, 'queued_jobs': 16}
LOOPBACK = {'127.0.0.1', '::1', 'localhost'}


class Refused(Exception):
    """A request the service will not carry out. Carries the HTTP status."""

    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.body = status, dict(error=message, **extra)


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _position_keys(obj, path=''):
    """Every place in a bundle that names a position (SV3)."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in POSITION_KEYS:
                found.append(f'{path}{k}')
            found += _position_keys(v, f'{path}{k}.')
    elif isinstance(obj, list) and obj and isinstance(obj[0], (dict, list)):
        for i, v in enumerate(obj):
            found += _position_keys(v, f'{path}{i}.')
    return found


def default_species():
    """The species table shipped with the engine: a source checkout first, then an installed wheel."""
    here = Path(__file__).resolve().parent
    for p in (here.parent / 'fixtures' / 'landscapes' / 'species-v2.json',
              here / '_bundled' / 'fixtures' / 'landscapes' / 'species-v2.json'):
        if p.is_file():
            return p
    raise FileNotFoundError('species-v2.json is not shipped with this install')


class Service:
    """The service's state: a data directory, a job queue and one runner thread."""

    def __init__(self, data, jobs=1, limits=None, runner=None):
        self.data = Path(data)
        self.sites, self.jobs_dir = self.data / 'sites', self.data / 'jobs'
        self.sites.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.jobs = max(1, int(jobs))
        self.limits = dict(LIMITS, **(limits or {}))
        self.runner = runner or self._run_process
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        self.pending = set()                                                    # queued or running job ids
        self.order = []                                                         # the same ids, in the order they run (SV10)
        for d in sorted(self.jobs_dir.iterdir()):                               # SV8
            if JOB_ID.match(d.name) and (d / 'run.json').is_file() and not (d / 'out' / 'receipt.json').is_file():
                shutil.rmtree(d / 'out', ignore_errors=True)
                self._enqueue(d.name)
        self.thread = threading.Thread(target=self._work, name='contour-jobs', daemon=True)
        self.thread.start()

    # ---- sites (SV2, SV3, SV7) -------------------------------------------------------------------------
    def add_site(self, bundle):
        if not isinstance(bundle, dict) or bundle.get('schema') != BUNDLE_SCHEMA:
            raise Refused(400, f'bundle schema must be {BUNDLE_SCHEMA}')
        if set(bundle) - BUNDLE_KEYS:
            raise Refused(400, f'bundle has unknown keys {sorted(set(bundle) - BUNDLE_KEYS)} (SV2)')
        for key in ('site',) + FILE_KEYS:
            if not isinstance(bundle.get(key), dict):
                raise Refused(400, f'bundle needs {key!r} as an object (SV2)')
        if 'species' in bundle and not isinstance(bundle['species'], dict):
            raise Refused(400, "bundle 'species' must be an object (SV2)")
        if set(bundle['site']) - SITE_FIELDS:
            raise Refused(400, f"bundle site takes only {sorted(SITE_FIELDS)}; files are sent beside it, a layout "
                               f"with each request (SV2)")
        field = bundle['field']
        where = [w for w in _position_keys(bundle) if w != 'field.origin_m']
        if field.get('origin_m') not in ([0, 0], [0.0, 0.0]) or field.get('crs') != 'LOCAL':
            where.append('field.origin_m / field.crs (send origin_m [0, 0] and crs "LOCAL")')
        if where:
            raise Refused(400, f'bundle carries a position at {sorted(where)}; the service takes none (SV3)', invariant='SV3')
        cells = field.get('rows', 0) * field.get('cols', 0) if all(isinstance(field.get(k), int) for k in ('rows', 'cols')) else None
        if cells is None or not 0 < cells <= self.limits['field_cells']:
            raise Refused(413, f"field grid must have rows x cols between 1 and {self.limits['field_cells']} cells (SV7)", invariant='SV7')
        sid = 'site-' + hashlib.sha256(_canonical(bundle).encode()).hexdigest()[:24]
        dest = self.sites / sid
        with self.lock:
            if not dest.is_dir():
                tmp = Path(tempfile.mkdtemp(dir=self.sites, prefix='.new-'))
                try:
                    site = dict(bundle['site'], species_file='species.json', **{k: f'{k}.json' for k in FILE_KEYS})
                    for k in FILE_KEYS:
                        (tmp / f'{k}.json').write_text(_canonical(bundle[k]))
                    if 'species' in bundle:
                        (tmp / 'species.json').write_text(_canonical(bundle['species']))
                    else:
                        shutil.copyfile(default_species(), tmp / 'species.json')
                    (tmp / 'site.json').write_text(_canonical(site))
                    prepare(tmp / 'site.json')                                  # the engine's own check
                    tmp.rename(dest)
                except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
                    shutil.rmtree(tmp, ignore_errors=True)
                    raise Refused(422, f'the engine cannot load this site: {exc}')
        return self.describe_site(sid)

    def site_path(self, sid):
        if not isinstance(sid, str) or not SITE_ID.match(sid) or not (self.sites / sid / 'site.json').is_file():
            raise Refused(404, 'no such site; send the bundle to /v1/sites first')
        return self.sites / sid / 'site.json'

    def describe_site(self, sid):
        ctx = prepare(self.site_path(sid))
        field = ctx['field']
        area = len(field.active_cells()) * field.cell_ha
        return {'schema': 'ContourSite-1', 'site_id': sid, 'engine': {'name': ENGINE, 'version': __version__},
                'field_area_ha': area, 'field_cells': len(field.active_cells()), 'cell_m': field.cell_m,
                'landscape': {k: ctx['cls'][k] for k in ('slope_class', 'aridity_class', 'land_cover', 'design_family') if k in ctx['cls']},
                'modes': list(ctx['rule'].get('modes', [])), 'hedge_width_range': hedge_width_range(area)}

    def options(self, sid):
        """Ready layouts for a site (EZ1 to EZ6), computed once and kept beside the site (SV1, SV2)."""
        site_path = self.site_path(sid)
        kept = site_path.parent / 'options.json'
        if kept.is_file():
            return json.loads(kept.read_text())
        out = easy_options(site_path)
        tmp = kept.with_suffix('.tmp-%d' % threading.get_ident())
        tmp.write_text(_canonical(out))
        tmp.replace(kept)
        return out

    # ---- preview (SV1) ---------------------------------------------------------------------------------
    def preview(self, body):
        try:
            return preview(self.site_path(body.get('site_id')), body.get('layout'))
        except ValueError as exc:
            raise Refused(422, str(exc))

    # ---- jobs (SV4, SV5, SV8, SV9) ---------------------------------------------------------------------
    def submit(self, body):
        site_path = self.site_path(body.get('site_id'))
        if set(body) - {'site_id', 'name', 'date', 'layouts', 'engine_version'}:
            raise Refused(400, 'a job takes site_id, name, layouts and optionally date and engine_version')
        if body.get('engine_version', __version__) != __version__:
            raise Refused(409, f"request is pinned to {ENGINE} {body['engine_version']} but {__version__} is running (CR1)", invariant='CR1')
        layouts = body.get('layouts')
        if not isinstance(layouts, list) or not 0 < len(layouts) <= self.limits['layouts']:
            raise Refused(413, f"a job takes 1 to {self.limits['layouts']} layouts (SV7)", invariant='SV7')
        spec = {'schema': consultation.SCHEMA, 'name': body.get('name'), 'engine': {'name': ENGINE, 'version': __version__},
                'date': body.get('date') or datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
                'site': f'../../sites/{site_path.parent.name}/site.json', 'layouts': layouts}
        if not isinstance(spec['name'], str) or not 0 < len(spec['name']) <= 120:
            raise Refused(400, 'a job needs a name of 1 to 120 characters')
        with self.lock:
            scratch = Path(tempfile.mkdtemp(dir=self.jobs_dir, prefix='.new-'))
            try:
                (scratch / 'run.json').write_text(_canonical(spec))
                try:
                    checked, _ = consultation.load_run_file(scratch / 'run.json')      # the engine's own check
                    if not is_scored(prepare(site_path)['cls']['land_cover']):         # YD4
                        raise ValueError(YARD_NOT_SCORED)
                    for lay in layouts:                                                # a layout that cannot be built is refused now
                        if lay.get('layout_override') is not None:
                            prepare(site_path, lay['layout_override'])
                except ValueError as exc:
                    raise Refused(422, str(exc))
                jid = consultation.job_id(checked, consultation.input_hashes(site_path))
                dest = self.jobs_dir / jid
                if dest.is_dir():                                                      # SV4
                    return self.status(jid), False
                if len(self.pending) >= self.limits['queued_jobs']:                    # SV5
                    raise Refused(429, 'the job queue is full; try again later', retry_after_s=300)
                scratch.rename(dest)
                scratch = None
                self._enqueue(jid)
            finally:
                if scratch is not None:
                    shutil.rmtree(scratch, ignore_errors=True)
        return self.status(jid), True

    def _enqueue(self, jid):
        self.pending.add(jid)
        self.order.append(jid)
        self.queue.put(jid)

    def _job_dir(self, jid):
        if not JOB_ID.match(jid) or not (self.jobs_dir / jid / 'run.json').is_file():
            raise Refused(404, 'no such job')
        return self.jobs_dir / jid

    def status(self, jid):
        d = self._job_dir(jid)
        try:
            return json.loads((d / 'out' / 'status.json').read_text())
        except (OSError, ValueError):                                                  # not started, or mid-write
            spec = json.loads((d / 'run.json').read_text())
            crashed = (d / 'failed.txt').is_file()
            out = {'schema': 'ContourJobStatus-1', 'job_id': jid, 'state': 'failed' if crashed else 'queued',
                   'done': 0, 'total': len(spec['layouts']),
                   'layouts': [{'id': lay['id'], 'state': 'failed' if crashed else 'queued',
                                'error': (d / 'failed.txt').read_text() if crashed else None} for lay in spec['layouts']]}
            order = list(self.order)
            if not crashed and jid in order:                                           # SV10
                before = order[:order.index(jid)]
                out['ahead'] = len(before)
                out['layouts_ahead'] = sum(self._layouts_left(other) for other in before)
            return out

    def _layouts_left(self, jid):
        """Layouts a queued or running job still has to work out (SV10)."""
        d = self.jobs_dir / jid
        try:
            status = json.loads((d / 'out' / 'status.json').read_text())
            return max(0, int(status['total']) - int(status['done']))
        except (OSError, ValueError, KeyError, TypeError):
            try:
                return len(json.loads((d / 'run.json').read_text())['layouts'])
            except (OSError, ValueError, KeyError, TypeError):
                return 1

    def receipt(self, jid):
        d = self._job_dir(jid)
        if not (d / 'out' / 'receipt.json').is_file():                                 # SV9
            raise Refused(409, 'the job has not finished', job=self.status(jid), invariant='SV9')
        return json.loads((d / 'out' / 'receipt.json').read_text())

    def report(self, jid, layout_id):
        d = self._job_dir(jid)
        if not consultation.ID.match(layout_id) or not (d / 'out' / layout_id / 'report.html').is_file():
            raise Refused(404, 'no report for that layout')
        return (d / 'out' / layout_id / 'report.html').read_bytes()

    def _run_process(self, job_dir):
        """Run one job as the command line does (SV1, SV5). Returns an error string or None."""
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(Path(__file__).resolve().parent.parent),
                                                                        os.environ.get('PYTHONPATH')])))
        # PX2: share the processors between the layouts of a job and the simulations inside each layout
        env.setdefault('CONTOUR_SIM_WORKERS', str(max(1, (os.cpu_count() or 1) // max(1, self.jobs))))
        proc = subprocess.run([sys.executable, '-m', 'contour.consultation', '--run-file', str(job_dir / 'run.json'),
                               '--output', str(job_dir / 'out'), '--jobs', str(self.jobs)],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if (job_dir / 'out' / 'receipt.json').is_file():
            return None                                    # a failed layout is in the receipt, not a crash
        return (proc.stderr or '').strip().splitlines()[-1][:300] if proc.stderr.strip() else f'exit {proc.returncode}'

    def _work(self):
        while True:
            jid = self.queue.get()
            if jid is None:
                return
            d = self.jobs_dir / jid
            try:
                err = self.runner(d)
            except Exception as exc:                       # the runner thread must outlive any one job
                err = f'{type(exc).__name__}: {exc}'
            if err:
                (d / 'failed.txt').write_text(err)
            self.pending.discard(jid)
            if jid in self.order:
                self.order.remove(jid)

    def close(self):
        self.queue.put(None)


def make_handler(service, token):
    class Handler(BaseHTTPRequestHandler):
        server_version = f'contour-design-service/{__version__}'

        def log_message(self, fmt, *args):                 # SV6: the default log line is method, path and status only
            if not getattr(self.server, 'quiet', False):
                sys.stderr.write('%s %s\n' % (self.log_date_time_string(), fmt % args))

        def _send(self, status, body, content_type='application/json'):
            data = body if isinstance(body, bytes) else (json.dumps(body, sort_keys=True, allow_nan=False) + '\n').encode()
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            if status == 429:
                self.send_header('Retry-After', '300')
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self):
            if token is None:
                return True
            got = self.headers.get('Authorization', '')
            return got.startswith('Bearer ') and hmac.compare_digest(got[7:].encode(), token.encode())

        def _body(self):
            try:
                length = int(self.headers.get('Content-Length', ''))
            except ValueError:
                raise Refused(411, 'Content-Length is required')
            if not 0 < length <= service.limits['body_bytes']:
                raise Refused(413, f"body must be 1 to {service.limits['body_bytes']} bytes (SV7)", invariant='SV7')
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                raise Refused(400, 'body must be JSON')
            if not isinstance(body, dict):
                raise Refused(400, 'body must be a JSON object')
            return body

        def _route(self, method):
            path = self.path.split('?', 1)[0].rstrip('/')
            if method == 'GET' and path == '/healthz':
                return 200, {'engine': {'name': ENGINE, 'version': __version__}, 'ok': True}
            if not path.startswith('/v1/'):
                raise Refused(404, 'no such route')
            if not self._authorised():
                raise Refused(401, 'a valid bearer token is required (SV6)', invariant='SV6')
            parts = path[4:].split('/')
            if hasattr(service, 'route'):                  # another service on the same handler (contour.site_service)
                return service.route(method, parts, self._body)
            if method == 'POST' and parts == ['sites']:
                return 200, service.add_site(self._body())
            if method == 'POST' and parts == ['preview']:
                return 200, service.preview(self._body())
            if method == 'POST' and parts == ['jobs']:
                status, created = service.submit(self._body())
                return (202 if created else 200), status
            if method == 'GET' and len(parts) == 3 and parts[0] == 'sites' and parts[2] == 'options':
                return 200, service.options(parts[1])
            if method == 'GET' and len(parts) == 2 and parts[0] == 'jobs':
                return 200, service.status(parts[1])
            if method == 'GET' and len(parts) == 3 and parts[0] == 'jobs' and parts[2] == 'receipt':
                return 200, service.receipt(parts[1])
            if method == 'GET' and len(parts) == 5 and parts[0] == 'jobs' and parts[2] == 'layouts' and parts[4] == 'report':
                return 200, service.report(parts[1], parts[3])
            raise Refused(404, 'no such route')

        def _handle(self, method):
            try:
                status, body = self._route(method)
                self._send(status, body, 'text/html; charset=utf-8' if isinstance(body, bytes) else 'application/json')
            except Refused as exc:
                self._send(exc.status, exc.body)
            except Exception as exc:                       # SV7: never a bare traceback to the caller
                self._send(500, {'error': f'internal error: {type(exc).__name__}'})

        def do_GET(self):
            self._handle('GET')

        def do_POST(self):
            self._handle('POST')

    return Handler


def serve(data, host='127.0.0.1', port=8080, token=None, jobs=1, limits=None, runner=None):
    """Build the server (SV6). Returns (server, service); call ``server.serve_forever()``."""
    if host not in LOOPBACK and not token:
        raise SystemExit('refusing to listen off the loopback address without CONTOUR_SERVICE_TOKEN (SV6)')
    if token is not None and len(token) < 24:
        raise SystemExit('CONTOUR_SERVICE_TOKEN must be at least 24 characters (SV6)')
    service = Service(data, jobs=jobs, limits=limits, runner=runner)
    server = ThreadingHTTPServer((host, port), make_handler(service, token))
    server.daemon_threads = True
    return server, service


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--data', required=True, help='directory for sites and jobs')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=int(os.environ.get('PORT', 8080)))
    ap.add_argument('--jobs', type=int, default=int(os.environ.get('CONTOUR_SERVICE_JOBS', 1)),
                    help='layouts of one job to run at the same time')
    a = ap.parse_args()
    server, _ = serve(a.data, a.host, a.port, os.environ.get('CONTOUR_SERVICE_TOKEN') or None, a.jobs)
    print(f'{ENGINE} {__version__} design service on {a.host}:{a.port}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
