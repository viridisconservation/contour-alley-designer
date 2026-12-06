"""Layout preview: what a layout looks like on a field, at once, with no simulation.

    python3 -m contour.preview --site configs/site-franklin-vt-cropland.json \\
        --layout '{"mode": "perimeter_hedge", "hedge_width_m": 10, "with_alleys": {"mode": "parallel_contour", "alley_m": 30}}'

An app shows this while an owner moves a width or picks a layout; the 40-year score comes later from
an ordinary designer or consultation run of the same layout.

Invariants
  PV1  One geometry. The preview is built by the designer's own setup (``designer.prepare``), so its
       tree cells, tree share and hedge area equal those of a scored run of the same layout.
  PV2  No simulation. Nothing is grown, scored or confirmed, and nothing is written. Every figure is
       geometry (claim class "derived"); the preview carries no carbon, money or yield.
  PV3  No coordinates. Geometry is in the field grid's own frame: metres east and north of the grid's
       south-west corner. The preview does not locate the field; an app that holds the field's
       position places the lines itself.
  PV4  The same rules refuse the same layouts: a layout the designer would refuse (LO1, LO2, LO8, HG1,
       HG6, NH1) raises the same error here, and the same exceptions are reported.
  PV5  Deterministic and plain JSON: the same site and layout give the same bytes.

Standard library only.
"""
import argparse
import json

from . import __version__
from .designer import HEDGE_MODE, base_parameters, prepare
from .landscape import check_design, is_scored, load_species_v2, pick_fixers
from .render import _rows_spec, design_map, outline_loops, row_segments, _signed_area

SCHEMA = 'ContourPreview-1'
FRAME = 'metres east (x) and north (y) of the field grid\'s south-west corner; not map coordinates'


def _r(v, d=2):
    return round(float(v), d)


def chain(segments, tol=0.01):
    """Join line segments that share an end point into polylines (order and direction made stable)."""
    key = lambda p: (round(p[0] / tol), round(p[1] / tol))
    ends = {}
    lines = [[(x0, y0), (x1, y1)] for x0, y0, x1, y1 in segments if (x0, y0) != (x1, y1)]
    for i, ln in enumerate(lines):
        for p in (ln[0], ln[-1]):
            ends.setdefault(key(p), []).append(i)
    used, out = set(), []
    for i in range(len(lines)):
        if i in used:
            continue
        used.add(i)
        line = list(lines[i])
        for front in (False, True):
            while True:
                tip = line[0] if front else line[-1]
                nxt = next((j for j in ends.get(key(tip), []) if j not in used), None)
                if nxt is None:
                    break
                used.add(nxt)
                seg = lines[nxt]
                seg = seg if key(seg[0]) == key(tip) else seg[::-1]
                line = (seg[::-1][:-1] + line) if front else (line + seg[1:])
        if line[0] > line[-1]:
            line.reverse()
        out.append(line)
    return sorted(out)


def preview(site_path, layout):
    """Preview one layout on a site (PV1 to PV5). ``layout`` has the ``layout_override`` shape."""
    if not isinstance(layout, dict):
        raise ValueError('layout must be an object in the layout_override shape (LO1)')
    ctx = prepare(site_path, layout)
    site, field, cls, rule, override, d = (ctx[k] for k in ('site', 'field', 'cls', 'rule', 'override', 'pinned'))
    native = override.get('planting') == 'native'
    if native:
        cls = dict(cls, native_species_only=True)
    table = load_species_v2(ctx['base'] / site['species_file'])
    P0, _, _ = base_parameters(site, cls, rule, pick_fixers(table, cls))
    m = d.metrics
    bad = check_design(rule, m['tree_cells'] / m['field_cells'], override['mode'], 0.0, P0)      # PV4: as the designer
    if bad:
        raise ValueError('layout_override breaks a landscape rule (LO8): ' + '; '.join(bad))
    H = field.rows * field.cell_m
    north = lambda pts: [[_r(x), _r(H - y)] for x, y in pts]                  # the map draws y down; the frame is y north
    spec = _rows_spec(d)
    rows = [north(line) for line in chain(row_segments(field, *spec))] if spec else []
    loops = outline_loops(field)
    sign = _signed_area(max(loops, key=lambda lp: abs(_signed_area(lp)))) > 0
    outer = [north(lp) for lp in loops if (_signed_area(lp) > 0) == sign]
    holes = [north(lp) for lp in loops if (_signed_area(lp) > 0) != sign]
    exceptions = list(rule.get('owner_set_exceptions', []))
    if native and override.get('with_alleys'):
        exceptions.append('native planting applies to every tree row in a scored run, hedge and alley rows alike: '
                          'the model plants one mix per field (NH4)')
    return {
        'schema': SCHEMA, 'engine': {'name': 'contour-alley-designer', 'version': __version__},
        'claim_class': 'derived',
        'note': ('Geometry only. Nothing here is a model result: carbon, money and the verdict come from a scored run of this layout.'
                 if is_scored(ctx['cls']['land_cover']) else
                 'Geometry only. Nothing here is a model result, and a yard is not given a scored run (YD4).'),
        'layout': {k: v for k, v in override.items()},
        'exceptions': exceptions,
        'hedge_width_range': rule.get('hedge_width_range'),
        'figures': {
            'field_area_ha': m['field_area_ha'], 'field_cells': m['field_cells'],
            'tree_area_ha': m['tree_area_ha'], 'tree_cells': m['tree_cells'], 'tree_share': m['tree_cells'] / m['field_cells'],
            'hedge_area_ha': m.get('hedge_area_ha', 0.0), 'hedge_cells': m.get('hedge_cells', 0),
            'hedge_share': m.get('hedge_cells', 0) / m['field_cells'],
            'alley_row_area_ha': m.get('alley_row_area_ha', 0.0 if d.hedge else m['tree_area_ha']),
            'machinery_passes_per_alley': (override['alley_m'] / site['machinery_m']) if override['alley_m'] else None,
            'mean_along_row_grade': m.get('mean_along_row_grade'),
        },
        'geometry': {
            'frame': FRAME, 'width_m': field.cols * field.cell_m, 'height_m': H, 'cell_m': field.cell_m,
            'field_outline': outer, 'field_holes': holes,
            'rows': {'row_m': override['row_m'], 'centrelines': rows,
                     'clip': 'centrelines run across the whole grid; draw them clipped to field_outline'} if rows else None,
            'hedge': {'width_m': m['hedge_width_m'], 'along': 'inside the field outline, holes excluded'} if d.hedge else None,
            'tree_cells': [i for i in range(field.n) if d.row[i]] if not rows and not d.hedge else None,
        },
        'map_svg': design_map(field, d, 'Layout preview: tree rows in green at true width, elevation lines every 2 m'),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--site', required=True)
    ap.add_argument('--layout', required=True, help='JSON in the layout_override shape')
    ap.add_argument('--no-map', action='store_true', help='leave the SVG map out of the output')
    a = ap.parse_args()
    try:
        out = preview(a.site, json.loads(a.layout))
    except (ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f'not previewed: {exc}')
    if a.no_map:
        out['map_svg'] = None
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))


if __name__ == '__main__':
    main()
