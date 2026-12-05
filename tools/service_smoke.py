"""Smoke-test a running design service with the shipped Vermont example field.

    python3 tools/service_smoke.py http://127.0.0.1:8080 TOKEN

Sends the field as a bundle in a local frame, asks for one preview and checks it against the library
call on the same files (SV1). Runs no scored job.
"""
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from contour.preview import preview

SITE = ROOT / 'configs' / 'site-franklin-vt-cropland.json'
LAYOUT = {'mode': 'perimeter_hedge', 'hedge_width_m': 10}
KEEP = {'field': None, 'climate_normals': ('precip_mm_month', 'pet_hargreaves_mm_month', 'tmean_c', 'snowfall_mm_month'),
        'wind': ('annual', 'winter', 'summer')}


def example_bundle():
    site = json.loads(SITE.read_text())
    out = {'schema': 'ContourSiteBundle-1', 'site': {k: v for k, v in site.items() if k in ('name', 'land_cover', 'region', 'soil', 'machinery_m')}}
    for key, keep in KEEP.items():
        data = json.loads((ROOT / site[key]).read_text())
        out[key] = data if keep is None else {k: data[k] for k in keep if k in data}
    out['field'].update(origin_m=[0, 0], crs='LOCAL')          # the service takes no position (SV3)
    return out


def post(base, token, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method='POST',
                                 headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def main():
    base, token = sys.argv[1].rstrip('/'), sys.argv[2]
    site = post(base, token, '/v1/sites', example_bundle())
    got = post(base, token, '/v1/preview', {'site_id': site['site_id'], 'layout': LAYOUT})
    want = preview(SITE, LAYOUT)
    for key in ('tree_share', 'hedge_area_ha', 'field_area_ha'):
        if abs(got['figures'][key] - want['figures'][key]) > 1e-9:
            raise SystemExit(f"{key}: service {got['figures'][key]} != library {want['figures'][key]} (SV1)")
    print(f"ok: {site['site_id']}, {site['field_area_ha']:.2f} ha, hedge on {got['figures']['hedge_share'] * 100:.1f}% of the field")


if __name__ == '__main__':
    main()
