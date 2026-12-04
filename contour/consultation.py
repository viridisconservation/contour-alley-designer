"""Consultation run: one JSON file that reproduces a study end to end.

    python3 -m contour.consultation --run-file configs/consultation-franklin-vt-example.json --output runs/study

A run file names the site, the layouts to score and the engine version. Each layout is an ordinary
designer run, so a consultation is the same calculation a landowner would run, saved so it can be
repeated next year or extended to the next field.

    {"schema": "ViridisConsultationRun-1", "name": "...", "date": "2026-12-03",
     "engine": {"name": "contour-alley-designer", "version": "0.6.4"},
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


def run(run_file, output, jobs=1, log=print):
    """Run every layout in the run file and write summary.json, summary.md and run_record.json."""
    spec, site_path = load_run_file(run_file)
    hashes = input_hashes(site_path)
    for key, want in (spec.get('inputs_sha256') or {}).items():
        if hashes.get(key) != want:
            raise RunFileError(f'input {key!r} does not match the hash in the run file (CR2)')
    out = Path(output)
    out.mkdir(parents=True, exist_ok=False)                                   # CR4
    work = [(str(site_path), str(out / lay['id']), lay.get('layout_override'), spec['date']) for lay in spec['layouts']]
    log(f"[{spec['name']}] {len(work)} layout(s), {jobs} at a time")
    if jobs > 1:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            errors = list(pool.map(_one, work))
    else:
        errors = [_one(w) for w in work]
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
