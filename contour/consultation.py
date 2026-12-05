"""Consultation run: one JSON file that reproduces a study end to end.

    python3 -m contour.consultation --run-file configs/consultation-franklin-vt-example.json --output runs/study

A run file names the site, the layouts to score and the engine version. Each layout is an ordinary
designer run, so a consultation is the same calculation a landowner would run, saved so it can be
repeated next year or extended to the next field.

    {"schema": "ViridisConsultationRun-1", "name": "...", "date": "2026-12-03",
     "engine": {"name": "contour-alley-designer", "version": "0.7.0"},
     "site": "site-franklin-vt-cropland.json",
     "layouts": [{"id": "searched"},
                 {"id": "contour-30", "layout_override": {"mode": "parallel_contour", "alley_m": 30}}]}

Invariants
  CR1  Version pin. The run file names the engine version; a different installed version is refused.
  CR2  Inputs are recorded. The site file and every file it names are hashed into run_record.json.
       Hashes given in the run file (``inputs_sha256``) must match, or nothing runs.
  CR3  One calculation. Every layout is a normal designer run (``designer.design``), and each summary
       figure equals the figure in that run's own files. A layout with no ``layout_override`` is the
       designer's own search.
  CR4  A consultation writes to a new directory only. One failed layout does not hide the others: it
       is recorded with its error and the command exits non-zero.
  CR5  Reproducible. The same run file, inputs and version give the same summary.json and the same
       run files, byte for byte, on the same machine: the Land Package date comes from the run file.
  JR1  A job has an id made from the run file, the input hashes and the engine version. The same job
       always has the same id; any change to a layout, an input or the engine gives another.
  JR2  status.json exists from the start and names every layout as queued, running, done or failed,
       so a caller can show progress. It ends as done or failed.
  JR3  receipt.json is the one file an app imports: the summary row and the Land Package of every
       layout that passed, with the hash of each report. It holds no coordinates.
  JR4  A layout that failed is in the receipt with its error and no package.
  JR5  status.json and receipt.json are deterministic: no clock, no machine name.
  CR6  The run file is strict: unknown keys are refused, layout ids are unique file-safe names, and the
       site is named by path. It holds no coordinates and no owner details; inputs that belong to a
       client stay where the client's files live and are only hashed.

Standard library only.
"""
import argparse
import datetime
import hashlib
import json
import os
import platform
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import __version__

SCHEMA = 'ViridisConsultationRun-1'
ENGINE = 'contour-alley-designer'
RUN_KEYS = {'schema', 'name', 'date', 'engine', 'site', 'layouts', 'inputs_sha256', 'notes'}
LAYOUT_KEYS = {'id', 'label', 'layout_override'}
SITE_FILES = ('field', 'climate_normals', 'wind', 'species_file')
ID = re.compile(r'^[a-z0-9][a-z0-9._-]{0,63}$')


class RunFileError(ValueError):
    """The run file cannot be run as written."""


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _dump(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + '\n')


def load_run_file(path):
    """Read and check a run file (CR1, CR6). Returns (run, site_path)."""
    path = Path(path)
    run = json.loads(path.read_text())
    if not isinstance(run, dict) or run.get('schema') != SCHEMA:
        raise RunFileError(f'run file schema must be {SCHEMA}')
    extra = set(run) - RUN_KEYS
    if extra:
        raise RunFileError(f'run file has unknown keys {sorted(extra)} (CR6)')
    for key in ('name', 'date', 'engine', 'site', 'layouts'):
        if key not in run:
            raise RunFileError(f'run file needs {key!r}')
    try:
        datetime.date.fromisoformat(run['date'])
    except (TypeError, ValueError):
        raise RunFileError('date must be YYYY-MM-DD (CR5)')
    eng = run['engine']
    if not isinstance(eng, dict) or eng.get('name') != ENGINE or not isinstance(eng.get('version'), str):
        raise RunFileError(f'engine must be {{"name": "{ENGINE}", "version": "..."}} (CR1)')
    if eng['version'] != __version__:
        raise RunFileError(f"run file is pinned to {ENGINE} {eng['version']} but {__version__} is installed (CR1)")
    layouts = run['layouts']
    if not isinstance(layouts, list) or not layouts:
        raise RunFileError('layouts must be a non-empty list')
    seen = set()
    for lay in layouts:
        if not isinstance(lay, dict) or set(lay) - LAYOUT_KEYS:
            raise RunFileError(f'each layout takes only {sorted(LAYOUT_KEYS)} (CR6)')
        lid = lay.get('id')
        if not isinstance(lid, str) or not ID.match(lid) or lid in seen:
            raise RunFileError(f'layout id {lid!r} must be a unique lower-case file-safe name (CR6)')
        seen.add(lid)
    if not isinstance(run['site'], str):
        raise RunFileError('site must be a path to a site file (CR6)')
    site_path = (path.parent / run['site']).resolve()
    if not site_path.is_file():
        raise RunFileError(f"site file not found: {run['site']}")
    return run, site_path


def input_hashes(site_path):
    """SHA-256 of the site file and every input file it names (CR2)."""
    site_path = Path(site_path)
    site = json.loads(site_path.read_text())
    base = site_path.parent.parent if site_path.parent.name == 'configs' else site_path.parent
    out = {'site': _sha(site_path)}
    for key in SITE_FILES:
        if key in site:
            out[key] = _sha(base / site[key])
    return out


def _one(args):
    site_path, out_dir, override, date = args
    from .designer import design
    # CR5: the Land Package is dated from the run file, not from the clock
    epoch = int(datetime.datetime.fromisoformat(date).replace(tzinfo=datetime.timezone.utc).timestamp())
    before = os.environ.get('SOURCE_DATE_EPOCH')
    os.environ['SOURCE_DATE_EPOCH'] = str(epoch)
    try:
        _, checks = design(site_path, out_dir, log=lambda *a: None, layout_override=override)
    except Exception as exc:                      # recorded per layout (CR4)
        return f'{type(exc).__name__}: {exc}'
    finally:
        if before is None:
            del os.environ['SOURCE_DATE_EPOCH']
        else:
            os.environ['SOURCE_DATE_EPOCH'] = before
    bad = sorted(k for k, v in checks.items() if v is False)
    return ('failed checks: ' + ', '.join(bad)) if bad else None


def summarize(run_dir):
    """The figures a study reports, read back from one finished designer run (CR3)."""
    def load(name):
        return json.loads((Path(run_dir) / name).read_text())
    best, impl, success, manifest = (load(n) for n in ('best_design.json', 'implementation.json', 'success.json', 'manifest.json'))
    m = best['metrics']
    ov = manifest.get('layout_override')
    winner = next(s for s in load('finalists.json') if s['name'] == best['name'])
    return {
        'layout_source': 'owner_set' if ov else 'searched',
        'mode': best['mode'], 'alley_m': best['alley_m'], 'row_m': m.get('row_m'), 'bearing_deg': m.get('bearing_deg'),
        'hedge_width_m': m.get('hedge_width_m'),
        'field_area_ha': m['field_area_ha'], 'tree_area_ha': m['tree_area_ha'],
        'tree_share': m['tree_cells'] / m['field_cells'],
        'hedge_area_ha': m.get('hedge_area_ha', 0.0), 'hedge_share': m.get('hedge_cells', 0) / m['field_cells'],
        'alley_row_area_ha': m.get('alley_row_area_ha', m['tree_area_ha']),
        'habitat': best['habitat'], 'row_mix': [sp['id'] for sp in best['portfolio']], 'fixers': best['fixers'],
        'plants_total': impl['plants_total'],
        'verdict': success['verdict'], 'failing': success.get('failing', []),
        'worst_case_net_tCO2e': success['detail']['worst_net_tCO2e'],
        'worst_case_score_usd': winner['robust_score'],
        'exceptions': (ov or {}).get('exceptions', []),
        'output_sha256': _sha(Path(run_dir) / 'OUTPUT_SHA256.json'),
    }


def job_id(spec, hashes):
    """JR1: the id of a job, from what it will compute."""
    body = json.dumps({'run_file': {k: v for k, v in spec.items() if k not in ('notes', 'inputs_sha256')},
                       'inputs_sha256': hashes, 'engine': [ENGINE, __version__]}, sort_keys=True, separators=(',', ':'))
    return 'job-' + hashlib.sha256(body.encode()).hexdigest()[:24]


def _status(out, jid, spec, states, state):
    done = sum(1 for s in states.values() if s['state'] in ('done', 'failed'))
    _dump(out / 'status.json', {'schema': 'ContourJobStatus-1', 'job_id': jid, 'state': state, 'done': done, 'total': len(states),
                                'layouts': [{'id': lay['id'], **states[lay['id']]} for lay in spec['layouts']]})


def run(run_file, output, jobs=1, log=print):
    """Run every layout in the run file and write summary.json, summary.md, run_record.json, status.json
    and receipt.json."""
    spec, site_path = load_run_file(run_file)
    hashes = input_hashes(site_path)
    for key, want in (spec.get('inputs_sha256') or {}).items():
        if hashes.get(key) != want:
            raise RunFileError(f'input {key!r} does not match the hash in the run file (CR2)')
    out = Path(output)
    out.mkdir(parents=True, exist_ok=False)                                   # CR4
    work = [(str(site_path), str(out / lay['id']), lay.get('layout_override'), spec['date']) for lay in spec['layouts']]
    log(f"[{spec['name']}] {len(work)} layout(s), {jobs} at a time")
    jid = job_id(spec, hashes)
    states = {lay['id']: {'state': 'queued', 'error': None} for lay in spec['layouts']}

    def finished(i, err):                                                     # JR2: status follows each layout
        ok = err is None
        states[spec['layouts'][i]['id']] = {'state': 'done' if ok else 'failed', 'error': err}
        if i + 1 < len(work) and jobs == 1:
            states[spec['layouts'][i + 1]['id']]['state'] = 'running'
        _status(out, jid, spec, states, 'running')
    errors = []
    if jobs > 1:
        for lay in spec['layouts']:
            states[lay['id']]['state'] = 'running'
        _status(out, jid, spec, states, 'running')
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            for i, err in enumerate(pool.map(_one, work)):
                errors.append(err)
                finished(i, err)
    else:
        states[spec['layouts'][0]['id']]['state'] = 'running'
        _status(out, jid, spec, states, 'running')
        for i, w in enumerate(work):
            errors.append(_one(w))
            finished(i, errors[-1])
    rows = []
    for lay, err in zip(spec['layouts'], errors):
        row = {'id': lay['id'], 'label': lay.get('label', lay['id']), 'error': err}
        if err is None or err.startswith('failed checks'):
            row.update(summarize(out / lay['id']))
        rows.append(row)
        log(f"  {lay['id']}: " + (err or f"{row['verdict']}, trees on {row['tree_share'] * 100:.1f}% of the field"))
    summary = {'schema': 'ViridisConsultationSummary-1', 'name': spec['name'], 'date': spec['date'],
               'engine': {'name': ENGINE, 'version': __version__}, 'claim_class': 'simulated',
               'note': 'Every figure is a model result. "confirmed (model)" means every success criterion held in '
                       'every simulated draw; it is not a field guarantee.',
               'layouts': rows}
    _dump(out / 'summary.json', summary)
    (out / 'summary.md').write_text(summary_markdown(summary))
    _dump(out / 'run_record.json', {
        'schema': 'ViridisConsultationRecord-1', 'run_file': spec, 'run_file_sha256': _sha(run_file),
        'engine': {'name': ENGINE, 'version': __version__}, 'python': platform.python_version(),
        'inputs_sha256': hashes, 'summary_sha256': _sha(out / 'summary.json')})
    failed = any(r['error'] for r in rows)
    receipt = {'schema': 'ContourReceipt-1', 'job_id': jid, 'state': 'failed' if failed else 'done',
               'name': spec['name'], 'date': spec['date'], 'engine': {'name': ENGINE, 'version': __version__},
               'claim_class': 'simulated', 'note': summary['note'],
               'run_file_sha256': _sha(run_file), 'inputs_sha256': hashes, 'layouts': []}
    for row in rows:                                                          # JR3, JR4
        run_dir = out / row['id']
        pkg = run_dir / 'land_package.json'
        entry = dict(row, land_package=None, files={})
        if row['error'] is None and pkg.is_file():
            entry['land_package'] = json.loads(pkg.read_text())
            entry['files'] = {n: _sha(run_dir / n) for n in ('land_package.json', 'report.html', 'report.md') if (run_dir / n).is_file()}
        receipt['layouts'].append(entry)
    _dump(out / 'receipt.json', receipt)
    _status(out, jid, spec, states, 'failed' if failed else 'done')
    return summary


def summary_markdown(summary):
    L = [f"# {summary['name']}: layouts compared (simulated)", '',
         f"{summary['engine']['name']} {summary['engine']['version']}, run file dated {summary['date']}. {summary['note']}", '',
         '| Layout | Trees on | Hedge | Alley rows | Plants | Worst-case net carbon, tCO2e | Verdict |', '|---|---|---|---|---|---|---|']
    for r in summary['layouts']:
        if 'tree_share' not in r:
            L.append(f"| {r['label']} | not run: {r['error']} | | | | | |")
            continue
        L.append(f"| {r['label']} | {r['tree_share'] * 100:.1f}% ({r['tree_area_ha']:.2f} ha) | "
                 f"{(str(r['hedge_width_m']).rstrip('0').rstrip('.') + ' m, ' + format(r['hedge_share'] * 100, '.1f') + '%') if r['hedge_width_m'] else 'none'} | "
                 f"{(format(r['alley_m'], 'g') + ' m alleys') if r['alley_m'] else 'none'} | {r['plants_total']:,} | "
                 f"{r['worst_case_net_tCO2e']:,.1f} | {r['verdict']}{' (' + r['error'] + ')' if r['error'] else ''} |")
    return '\n'.join(L) + '\n'


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--run-file', required=True)
    ap.add_argument('--output', required=True, help='a new directory')
    ap.add_argument('--jobs', type=int, default=1, help='layouts to run at the same time')
    a = ap.parse_args()
    try:
        summary = run(a.run_file, a.output, jobs=max(1, a.jobs))
    except RunFileError as exc:
        raise SystemExit(f'not run: {exc}')
    if any(r['error'] for r in summary['layouts']):
        raise SystemExit('one or more layouts failed; see summary.json')


if __name__ == '__main__':
    main()
