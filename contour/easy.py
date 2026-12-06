"""Easy options: up to three ready layouts for a field, each with its preview, from one call.

    python3 -m contour.easy --site configs/site-franklin-vt-cropland.json

An app shows these as three cards so a landowner picks instead of filling in settings. Nothing here
simulates: every option is a ``layout_override`` and its ``contour.preview`` answer.

Invariants (docs/APP_ENGINE_CONTRACT.md):

EZ1  Only what the engine accepts. Each option is previewed with ``contour.preview.preview``; a layout
     the engine refuses is not offered and is listed under ``skipped`` with the engine's reason.
EZ2  Within the land's own limits. A ready option never plants more of the field than the landscape
     rule's tree-cover cap, so none needs the owner to set that rule aside. Other exceptions the
     preview reports are passed through unchanged.
EZ3  Defaults come from the engine: hedge width from ``hedge_width_range``, alley widths as whole
     numbers of machinery passes (CA1), row layout from the landscape rule's own list.
EZ4  Fixed order and ids: ``hedge``, ``rows``, ``hedge-and-rows``. Same site, same answer.
EZ5  Geometry only (PV3). No carbon, money or verdict; the answer says how to get them.
EZ6  ``job_layouts`` can be sent as a scored job's layouts as it stands, with ``designer-choice``
     (no layout: the designer searches) first.
YD3  A yard is offered one layout, a native hedge on the edge of the lot at the narrowest width the
     engine draws, when it fits under the yard limit. Tree rows are for fields and are not offered.
YD4  A yard is a sketch: ``sketch_only`` is true, ``job_layouts`` is empty and the note says why.
"""
import argparse
import json
import math
import sys

from . import __version__
from .designer import prepare
from .landscape import hedge_width_range, is_scored
from .preview import preview

SCHEMA = 'ContourEasyOptions-1'
ENGINE = 'contour-alley-designer'
ALLEY_TARGETS_M = (20.0, 30.0, 40.0, 60.0)          # rows are tried near these widths
TITLES = {
    'hedge': ('A native hedge around the field', 'A permanent hedge of native trees and shrubs on the field edge. The whole middle stays open for crops or hay.'),
    'rows': ('Tree rows across the field', 'Rows of fruit, nut and coppice trees on the contour, with alleys wide enough for your machinery between them.'),
    'hedge-and-rows': ('Hedge and tree rows', 'A native-width hedge on the edge and tree rows across the middle.'),
}
YARD_TITLE = ('A native hedge around your yard', 'A permanent hedge of native trees and shrubs along the edge of your lot. The middle stays open.')
YARD_NOTE = ('A planting sketch for a yard: where a native hedge would go and how much of the lot it takes. '
             'Yards are not given carbon, money or a verdict.')


def _alleys(machinery_m, min_passes):
    """Alley widths to try: the whole number of passes nearest each target, never below the rule's minimum (EZ3)."""
    out = []
    for target in ALLEY_TARGETS_M:
        passes = max(int(min_passes), int(math.floor(target / machinery_m + 0.5)))
        if passes * machinery_m not in out:
            out.append(passes * machinery_m)
    return out


def options(site_path):
    """Up to three ready layouts for a site (EZ1 to EZ6)."""
    ctx = prepare(site_path)
    site, field, rule = ctx['site'], ctx['field'], ctx['rule']
    area = len(field.active_cells()) * field.cell_ha
    cap = rule['tree_fraction_cap']
    width = hedge_width_range(area)
    scored = is_scored(ctx['cls']['land_cover'])
    ready, skipped = [], []

    def attempt(layout):
        """The preview, or None with the reason recorded (EZ1, EZ2)."""
        try:
            p = preview(site_path, layout)
        except ValueError as exc:
            return None, str(exc)
        if p['figures']['tree_share'] > cap + 1e-9:
            return None, f"plants {p['figures']['tree_share']:.3f} of the field; this land's limit is {cap}"
        return p, None

    def offer(key, layout, p):
        title, summary = TITLES[key] if scored else YARD_TITLE
        ready.append({'id': key, 'title': title, 'summary': summary, 'layout': layout, 'preview': p})

    def skip(key, reason):
        skipped.append({'id': key, 'reason': reason})

    hedge = {'mode': 'perimeter_hedge', 'hedge_width_m': width['default_m'] if scored else width['min_m'], 'planting': 'native'}   # YD3
    p, why = attempt(hedge)
    offer('hedge', hedge, p) if p else skip('hedge', why)

    rows = None
    if not scored:                                                                   # YD3
        skip('rows', 'tree rows are for fields; a yard is offered a hedge')
    elif 'parallel_contour' not in rule['modes']:
        skip('rows', 'this land is not suited to contour rows; ask the designer to choose a layout')
    else:
        target, best, why = rule['tree_fraction'][len(rule['tree_fraction']) // 2], None, None
        for alley in _alleys(float(site['machinery_m']), rule['min_alley_machinery_passes']):
            layout = {'mode': 'parallel_contour', 'alley_m': alley}
            p, reason = attempt(layout)
            if p is None:
                why = why or reason
                continue
            miss = abs(p['figures']['tree_share'] - target)
            if best is None or miss < best[0] - 1e-12:
                best = (miss, layout, p)
        if best:
            rows = best[1]
            offer('rows', rows, best[2])
        else:
            skip('rows', why or 'no alley width fits this field')

    if not scored:
        skip('hedge-and-rows', 'tree rows are for fields; a yard is offered a hedge')
    elif rows is None:
        skip('hedge-and-rows', 'needs tree rows, which are not offered for this land')
    else:
        why = None
        for w in dict.fromkeys((width['default_m'], width['min_m'])):                # default first, then the narrowest
            both = {'mode': 'perimeter_hedge', 'hedge_width_m': w, 'with_alleys': dict(rows)}
            p, why = attempt(both)
            if p:
                offer('hedge-and-rows', both, p)
                break
        else:
            skip('hedge-and-rows', why)

    return {
        'schema': SCHEMA, 'engine': {'name': ENGINE, 'version': __version__}, 'claim_class': 'derived',
        'note': 'Ready layouts and their geometry only. Carbon, money and the verdict come from a scored run of the layouts in job_layouts.'
                if scored else YARD_NOTE,
        'sketch_only': not scored,                                                                      # YD4
        'field_area_ha': area, 'tree_cover_limit': cap, 'hedge_width_range': width,
        'options': ready, 'skipped': skipped,
        'job_layouts': ([{'id': 'designer-choice', 'label': "The designer's own choice"}] +                # EZ6
                        [{'id': o['id'], 'label': o['title'], 'layout_override': o['layout']} for o in ready]) if scored else [],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--site', required=True)
    ap.add_argument('--no-map', action='store_true', help='leave the SVG maps out of the printed answer')
    a = ap.parse_args()
    try:
        out = options(a.site)
    except ValueError as exc:
        sys.exit(str(exc))
    if a.no_map:
        for o in out['options']:
            o['preview'].pop('map_svg', None)
    json.dump(out, sys.stdout, indent=1, sort_keys=True)
    print()


if __name__ == '__main__':
    main()
