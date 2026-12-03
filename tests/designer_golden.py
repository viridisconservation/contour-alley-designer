"""Shared helpers for the designer golden (LO7): a small synthetic site and a collector for its outputs.

    python3 tests/designer_golden.py --write tests/golden_designer_small.json

writes the golden from whichever ``contour`` package is first on PYTHONPATH. It was written from main
before layout_override existed, so the test that reads it proves a run without an override is unchanged.
manifest.json, OUTPUT_SHA256.json and land_package.json are left out: they hash the source files or
carry the date, so they change with every release by design.
"""
import csv
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT))      # after PYTHONPATH, so the golden can be written from another checkout
SPECIES = ROOT / 'fixtures' / 'landscapes' / 'species-v2.json'
KAL = {'monthly_precip_mm': [36, 24, 28, 34, 47, 72, 29, 19, 30, 34, 34, 38],
       'monthly_pet_mm': [10, 20, 45, 80, 115, 135, 160, 140, 90, 50, 18, 8],
       'monthly_tmean_c': [-4.6, -2.9, 1.4, 6.0, 10.9, 14.2, 18.3, 17.6, 12.4, 5.4, -0.3, -4.4]}
ROSE = {'N': .1, 'NE': 0, 'E': 0, 'SE': .1, 'S': .5, 'SW': 0, 'W': .1, 'NW': .2}
SKIP = {'manifest.json', 'OUTPUT_SHA256.json', 'land_package.json'}


def write_site(td, land_cover='hay_pasture', **extra):
    """Write a 12 x 14 synthetic hillslope site into ``td`` and return the site file path."""
    from contour.terrain import synthetic_hillslope
    f = synthetic_hillslope(rows=12, cols=14, cell_m=5.0, grade=0.08, undulation_m=1.0)
    td = Path(td)
    (td / 'field.json').write_text(json.dumps({'schema': 'ViridisFieldDEM-1', 'rows': f.rows, 'cols': f.cols,
                                               'cell_m': f.cell_m, 'z': list(f.z), 'origin_m': [0, 0], 'crs': 'LOCAL',
                                               'vertical_datum': 'rel', 'source': 'synthetic', 'data_kind': 'synthetic'}))
    (td / 'clim.json').write_text(json.dumps({'precip_mm_month': KAL['monthly_precip_mm'],
                                              'pet_hargreaves_mm_month': KAL['monthly_pet_mm'],
                                              'tmean_c': KAL['monthly_tmean_c']}))
    (td / 'wind.json').write_text(json.dumps({'summer': ROSE, 'winter': ROSE}))
    site = {'name': 'test', 'field': 'field.json', 'land_cover': land_cover, 'region': 'northern_rockies_valleys',
            'climate_normals': 'clim.json', 'wind': 'wind.json', 'soil': {'soc_tC_ha': 50, 'capacity_mm': 120},
            'machinery_m': 5.0, 'species_file': str(SPECIES), 'screen_years': 2, 'confirm_years': 3, 'top_k': 1}
    site.update(extra)
    (td / 'site.json').write_text(json.dumps(site))
    return td / 'site.json'


def collect(out):
    """Every output file except SKIP, as comparable data: parsed JSON, CSV rows, or text."""
    from contour import __version__
    got = {}
    for p in sorted(Path(out).iterdir()):
        if p.name in SKIP:
            continue
        text = p.read_text()
        if p.suffix == '.json':
            got[p.name] = json.loads(text)
        elif p.suffix == '.csv':
            got[p.name] = list(csv.reader(io.StringIO(text)))
        else:
            got[p.name] = text.replace(__version__, 'VERSION')    # the footer names the release
    return got


def differences(a, b, where='', rel=1e-9):
    """Paths where two collected outputs differ. Numbers match to ``rel``; everything else exactly."""
    def num(v):
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            try:
                return float(v)
            except ValueError:
                return None
        return None
    if isinstance(a, dict) and isinstance(b, dict):
        out = [f'{where}: keys differ {sorted(set(a) ^ set(b))}'] if set(a) != set(b) else []
        return out + [d for k in sorted(set(a) & set(b)) for d in differences(a[k], b[k], f'{where}/{k}', rel)]
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f'{where}: length {len(a)} vs {len(b)}']
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, f'{where}[{i}]', rel)]
    na, nb = num(a), num(b)
    if na is not None and nb is not None and type(a) is type(b):
        return [] if abs(na - nb) <= rel * max(1.0, abs(na), abs(nb)) else [f'{where}: {a!r} vs {b!r}']
    return [] if a == b else [f'{where}: {str(a)[:80]!r} vs {str(b)[:80]!r}']


def run_small(**extra):
    from contour.designer import design
    with tempfile.TemporaryDirectory() as td:
        design(write_site(td, **extra), Path(td) / 'out', log=lambda *a: None)
        return collect(Path(td) / 'out')


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--write':
        raise SystemExit(__doc__)
    Path(sys.argv[2]).write_text(json.dumps(run_small(), indent=1, sort_keys=True) + '\n')
    print('wrote', sys.argv[2])
