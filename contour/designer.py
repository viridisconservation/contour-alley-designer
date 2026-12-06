"""Landscape designer: field -> classify -> optimize -> confirm -> monitoring -> report (v0.6).

    python3 -m contour.designer --site configs/site-hall-ne-cropland.json --output runs/hall

Writes to a NEW directory only. Every number is a labeled assumption except the declared
terrain, soils, land cover and climate normals; a 'confirmed (model)' verdict means the
design met every success criterion in every simulated draw, not that it will succeed in the
field. The monitoring plan is how the field tests that claim.
"""
import argparse
import hashlib
import json
import math
import platform
from pathlib import Path

from . import __version__
from .accounting import compare, cost_share_estimate, vmd0054_leakage
from .landscape import (YARD_NOT_SCORED, check_design, is_scored, classify, hedge_width_range, is_native, load_species_v2, native_label, matrix_parameters, pick_fixers,
                        portfolio_options, rules, suitability)
from .monitoring import (implementation, predictions, sampling_plan, schedule, success, write_predictions_csv)
from .optimize import DRAWS, build as build_layout, run_search
from .params import export, merge, validate, equilibrium_soc_decay
from .render import design_map
from .report import share_html, share_lines, _fmt
from .terrain import load_json

SITE_KEYS = {'name', 'field', 'land_cover', 'region', 'climate_normals', 'wind', 'soil', 'machinery_m', 'row_m',
             'species_file', 'parameters', 'assumed_effects', 'carbon_price_usd_t', 'screen_years', 'confirm_years',
             'top_k', 'notes', 'cost_share_reference', 'vmd0054', 'layout_override'}
REQUIRED = {'name', 'field', 'land_cover', 'region', 'climate_normals', 'wind', 'soil', 'machinery_m', 'species_file'}
# Assumed effects by aridity class (LG16, grounded 2026-11-01; see docs/research/AGROFORESTRY_PARAMETER_GROUNDING.md).
# Shelter saves water mainly in dry, windy climates (CSIRO EA02006), so et_beta falls toward humid sites. Edge
# competition is strong near rows (Lyles 1984 Kansas ~75% at 0.5H; Rivest 2005 Quebec 51-63% at 2 m; Ontario
# 71-75%), decays over 0.5-1.5H, and root pruning recovers 10-44% (Brandle 2009): values assume root-pruned rows.
# Sheltered-zone gains follow Kort 1988 protected-zone means (corn +12%, soybean +15%) via yield_gamma x shelter.
# The zero-effect run stays the control.
ASSUMED_BY_CLASS = {
    'semiarid': {'effects': {'et_beta': 0.25, 'yield_gamma': 0.25, 'competition_c0': 0.30, 'competition_len_H': 0.75,
                             'porosity': 0.45}, 'snow_trap_gamma': 0.6, 'pollination_gain': 0.15},
    'subhumid': {'effects': {'et_beta': 0.15, 'yield_gamma': 0.25, 'competition_c0': 0.25, 'competition_len_H': 0.6,
                             'porosity': 0.45}, 'snow_trap_gamma': 0.6, 'pollination_gain': 0.15},
    'humid': {'effects': {'et_beta': 0.05, 'yield_gamma': 0.15, 'competition_c0': 0.25, 'competition_len_H': 0.6,
                          'porosity': 0.45}, 'snow_trap_gamma': 0.3, 'pollination_gain': 0.15},
}
DEFAULT_ASSUMED = ASSUMED_BY_CLASS['subhumid']
# Woody growth per ha of row by aridity (Cardinael 2018 temperate hedgerow/windbreak ~1.1 tC/ha/yr per ha of system;
# COMET-Planner windbreak ~0.7 dry / ~1.2 moist tC per ha of windbreak; alley rows up to ~4-6 per ha of row)
GROWTH_BY_CLASS = {'semiarid': 1.5, 'subhumid': 2.5, 'humid': 3.5}
# Leaf and fine-root turnover (tC per ha of row per year at full canopy; LG18). Temperate deciduous leaf fall is
# ~1.5-2 tC/ha/yr in closed stands; narrower rows and drier sites lower. REVIEW.
LITTER_BY_CLASS = {'semiarid': (0.8, 0.6), 'subhumid': (1.2, 0.8), 'humid': (1.5, 1.0)}


def n2o_factors(cls):
    """IPCC 2019 Refinement disaggregated EF1/EF4: wet temperate when P/PET > 1, otherwise dry."""
    if cls['aridity_p_over_pet'] > 1.0:
        return {'ef1': 0.016, 'ef1_organic': 0.006, 'ef4': 0.014}
    return {'ef1': 0.005, 'ef1_organic': 0.005, 'ef4': 0.005}


OVERRIDE_MODES = ('parallel_contour', 'true_contour', 'straight')
HEDGE_MODE = 'perimeter_hedge'
HEDGE_PLANTINGS = ('tree_crops', 'native')     # the row mix (fruit, nut, feed, coppice), or native species only


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def parse_layout_override(site):
    """Owner-set layout (LO1, LO2). Returns None when the site has no ``layout_override``, otherwise the
    override with defaults filled: {'mode', 'alley_m', 'row_m', 'bearing_deg'}. Raises ValueError on any
    other shape, so a bad override stops the run before an output directory exists.

    LO1  mode is parallel_contour, true_contour or straight; alley_m and row_m are positive; bearing_deg
         (row direction, degrees clockwise from north, 0 <= b < 180) is required for straight rows and
         refused for contour rows; no other keys.
    LO2  alley_m is a whole multiple of machinery_m (CA1).
    """
    if 'layout_override' not in site:
        return None
    ov = site['layout_override']
    if not isinstance(ov, dict):
        raise ValueError('layout_override must be an object (LO1)')
    if ov.get('mode') == HEDGE_MODE:
        return _parse_hedge(site, ov)
    return _parse_rows(site, ov)


def _parse_hedge(site, ov):
    """HG6  perimeter_hedge takes hedge_width_m (positive) and optionally with_alleys, an alley layout in
    the LO1 shape that must itself satisfy CA1. Row keys at the top level are refused."""
    extra = set(ov) - {'mode', 'hedge_width_m', 'with_alleys', 'planting'}
    if extra:
        raise ValueError(f'layout_override has unknown keys {sorted(extra)} for a perimeter hedge (HG6)')
    width = ov.get('hedge_width_m')       # None: take the default for the field's size (HW3)
    if width is not None and (not _num(width) or width <= 0):
        raise ValueError('layout_override.hedge_width_m must be a positive number (HG6)')
    planting = ov.get('planting', 'tree_crops')
    if planting not in HEDGE_PLANTINGS:
        raise ValueError(f'layout_override.planting must be one of {list(HEDGE_PLANTINGS)} (NH1)')
    inner = None
    if ov.get('with_alleys') is not None:
        if not isinstance(ov['with_alleys'], dict):
            raise ValueError('layout_override.with_alleys must be an object (HG6)')
        inner = _parse_rows(site, ov['with_alleys'])
    return {'mode': HEDGE_MODE, 'hedge_width_m': float(width) if width is not None else None, 'with_alleys': inner,
            **({'planting': 'native'} if planting == 'native' else {}),      # absent for the default, so older runs read the same
            'alley_m': inner['alley_m'] if inner else None,
            'row_m': inner['row_m'] if inner else float(site.get('row_m', 5.0)),
            'bearing_deg': inner['bearing_deg'] if inner else None}


def _parse_rows(site, ov):
    if not isinstance(ov, dict):
        raise ValueError('layout_override must be an object (LO1)')
    extra = set(ov) - {'mode', 'alley_m', 'row_m', 'bearing_deg'}
    if extra:
        raise ValueError(f'layout_override has unknown keys {sorted(extra)} (LO1)')
    mode = ov.get('mode')
    if mode not in OVERRIDE_MODES:
        raise ValueError(f'layout_override.mode must be one of {list(OVERRIDE_MODES)} (LO1)')
    alley = ov.get('alley_m')
    row = ov.get('row_m', site.get('row_m', 5.0))
    if not _num(alley) or alley <= 0 or not _num(row) or row <= 0:
        raise ValueError('layout_override.alley_m and row_m must be positive numbers (LO1)')
    bearing = ov.get('bearing_deg')
    if mode == 'straight':
        if not _num(bearing) or not 0 <= bearing < 180:
            raise ValueError('layout_override.bearing_deg must be in [0, 180) for straight rows (LO1)')
    elif bearing is not None:
        raise ValueError('layout_override.bearing_deg applies to straight rows only (LO1)')
    machinery = site.get('machinery_m')
    if not _num(machinery) or machinery <= 0:
        raise ValueError('machinery_m must be a positive number')
    k = alley / machinery
    if abs(k - round(k)) > 1e-9 or round(k) < 1:
        raise ValueError('layout_override.alley_m must be an integer multiple of machinery width (CA1, LO2)')
    return {'mode': mode, 'alley_m': float(alley), 'row_m': float(row),
            'bearing_deg': float(bearing) if mode == 'straight' else None}


def override_rule(rule, override, cls, tree_fraction=None):
    """The landscape rule as it applies to an owner-set layout (LO8).

    The mode list and, off native grassland, the tree-cover cap bound what the search may propose. An
    owner may set a layout outside them, and each exception is recorded. Native grassland keeps every
    integrity rule (NG1): its cap is not lifted.
    """
    r = dict(rule)
    exceptions = []
    if override['mode'] not in rule['modes']:
        r['modes'] = list(rule['modes']) + [override['mode']]
        exceptions.append(f"layout {override['mode']} is outside the searched layouts for this landscape "
                          f"({', '.join(rule['modes'])})")
    nominal = (tree_fraction if tree_fraction is not None
               else override['row_m'] / (override['alley_m'] + override['row_m']))
    if cls['land_cover'] != 'native_grassland' and nominal > rule['tree_fraction_cap'] + 1e-9:
        r['tree_fraction_cap'] = 1.0
        exceptions.append(f"tree cover {nominal:.3f} is above the search cap {rule['tree_fraction_cap']}")
    r['owner_set_exceptions'] = exceptions
    return r


def max_cut_fraction(P):
    """Largest share of a row cell's above-ground wood that one cutting event can remove (HG4): fixer
    coppice plus every coppice crop falling in the same month. Roots and stools are never removed."""
    return (P['coppice']['cut_frac'] * P['fixer']['share']
            + sum(cs['cut_frac'] * cs['share'] for cs in P['coppice_crops']['species']))


def max_cutfrac_pct(P):
    return 100.0 * max_cut_fraction(P)


def Pc_of(res, best):
    return res['confirm'][best['name']]['runs'][('central', 'zero_effect')][1]


def hedge_verification(d, P, field):
    """Run-time checks for a perimeter hedge (HG1, HG2, HG4)."""
    m = d.metrics
    return {
        'HG1_hedge_area_is_cells_times_cell_area': (m['hedge_cells'] == sum(d.hedge)
                                                    and abs(m['hedge_area_ha'] - sum(d.hedge) * field.cell_ha) < 1e-12),
        'HG2_no_cell_counted_twice': (m['hedge_and_alley_row_overlap_cells'] == 0
                                      and m['hedge_cells'] + m['alley_row_cells'] == m['tree_cells']
                                      and all(d.row[i] for i in range(field.n) if d.hedge[i])),
        'HG4_hedge_permanent': max_cut_fraction(P) < 1.0,
    }


def effective_row_m(d):
    """Row width for the cost-share row length. A hedge counts once along the edge at its own width."""
    m = d.metrics
    if not d.hedge:
        return m['row_m']
    length = m['hedge_area_ha'] / m['hedge_width_m'] + (m['alley_row_area_ha'] / m['row_m'] if m['alley_row_cells'] else 0.0)
    return m['tree_area_ha'] / length


def _j(o):
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {str(k): _j(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_j(v) for v in o]
    return o


def dump(path, obj):
    Path(path).write_text(json.dumps(_j(obj), indent=2, sort_keys=True, allow_nan=False) + '\n')


def _norm(rose):
    t = sum(rose.values())
    return {k: v / t for k, v in rose.items()}


def base_parameters(site, cls, rule, fixers):
    so = site['soil']
    clim = json.loads(Path(site['_base'] / site['climate_normals']).read_text())
    wind = json.loads(Path(site['_base'] / site['wind']).read_text())
    ov = {
        'climate': {'monthly_precip_mm': clim['precip_mm_month'], 'monthly_pet_mm': clim['pet_hargreaves_mm_month'],
                    'monthly_tmean_c': clim['tmean_c'], 'season_months': cls['growing_season_months'],
                    'wind_sectors': _norm(wind['summer']), 'wind_sectors_winter': _norm(wind['winter'])},
        # untilled perennial rows and strips decompose SOC at 0.7x the tilled rate; with litter this gives row-zone
        # SOC gains ~0.2-0.25 tC/ha-row/yr, below Cardinael et al. 2018 hedgerow ~0.45 (conservative). REVIEW.
        'soil': {'soc_tC_ha': so['soc_tC_ha'], 'capacity_mm': so['capacity_mm'], 'init_equilibrium': True,
                 'perennial_decay_factor': 0.7},
        'snow': {'enabled': cls['snow_climate'], 'loss_basis': 'snowfall'},
        'establishment': {'mortality_max_yr': 0.5},
        'tree': {'height_model': 'age', 'h_tau_yr': 10.0, 'growth_tC_ha_yr': GROWTH_BY_CLASS[cls['aridity_class']],
                 'leaf_litter_tC_ha_yr': LITTER_BY_CLASS[cls['aridity_class']][0],
                 'fine_root_litter_tC_ha_yr': LITTER_BY_CLASS[cls['aridity_class']][1]},
        'snow_basis': None,
        'emissions': n2o_factors(cls),
        # on-farm kiln char without documented >=450 C production: Fperm 0.70 (IPCC 2019 Ap4 0.65-0.80; Woolf 2021 ~0.72
        # at 10 C soil); decay is inside Fperm, so no extra biochar reversal hazard (avoids double counting)
        'biochar': {'f_perm_100yr': 0.70},
        'reversal': {'biochar_yr': 0.0},
        'cover': {'enabled': rule['cover_sowing'], 'mow_months': [m for m in (6, 8) if m in cls['growing_season_months']]
                  or [cls['growing_season_months'][len(cls['growing_season_months']) // 2]]},
        'fixer': {'share': 0.3 if fixers else 0.0},
    }
    ov.pop('snow_basis')
    P = merge(ov)
    P = merge(matrix_parameters(site['land_cover']), P)
    P = merge(site.get('parameters', {}), P)
    if not rule['cover_sowing']:
        P['cover']['enabled'] = False
    P = validate(P)
    act = site['_field'].active_cells()
    k = equilibrium_soc_decay(P, sum(site['_field'].productivity[i] for i in act) / len(act))
    return validate(merge({'soil': {'soc_decay_yr': k}}, P)), clim, wind


def prepare(site_path, layout_override=None):
    """Everything a run settles before it simulates: the site, the field, the landscape class, the rule as
    it applies, and the owner-set layout built once. Writes nothing. The designer and the layout preview
    both start here, so a preview and a scored run of one layout are the same geometry (PV1)."""
    site_path = Path(site_path)
    site = json.loads(site_path.read_text())
    if layout_override is not None:
        if 'layout_override' in site:
            raise ValueError('the site file already sets layout_override; it cannot be given twice')
        site['layout_override'] = layout_override
    if set(site) - SITE_KEYS or not REQUIRED <= set(site):
        raise ValueError(f'site keys must be within {sorted(SITE_KEYS)} and include {sorted(REQUIRED)}')
    override = parse_layout_override(site)
    base = site_path.parent.parent if site_path.parent.name == 'configs' else site_path.parent
    site['_base'] = base
    field = load_json(base / site['field'])
    site['_field'] = field
    clim = json.loads((base / site['climate_normals']).read_text())
    wind = json.loads((base / site['wind']).read_text())
    cls = classify(field, {'monthly_precip_mm': clim['precip_mm_month'], 'monthly_pet_mm': clim['pet_hargreaves_mm_month'],
                           'monthly_tmean_c': clim['tmean_c'], 'wind_summer': wind['summer'], 'wind_winter': wind['winter']},
                   site['land_cover'], site['region'])
    rule = rules(cls)
    pinned = None
    hedge_range = None
    if override and override['mode'] == HEDGE_MODE:
        hedge_range = hedge_width_range(len(field.active_cells()) * field.cell_ha)
        if override['hedge_width_m'] is None:
            override = dict(override, hedge_width_m=hedge_range['default_m'], hedge_width_source='default_for_field_area')
        else:
            override = dict(override, hedge_width_source='owner_set')
    if override:
        # build the owner's layout once, so the rule sees its real tree cover (a hedge has no nominal share)
        pinned, _ = build_layout(field, cls, override['mode'], override['alley_m'], override['row_m'],
                                 site['machinery_m'], 0.0, 'X', override['bearing_deg'],
                                 override if override['mode'] == HEDGE_MODE else None)
        rule = override_rule(rule, override, cls, pinned.metrics['tree_cells'] / pinned.metrics['field_cells'])
        if hedge_range:
            rule['hedge_width_range'] = hedge_range
            if not hedge_range['min_m'] <= override['hedge_width_m'] <= hedge_range['max_m']:
                rule['owner_set_exceptions'].append(
                    f"hedge width {override['hedge_width_m']:g} m is outside the default range for a field this size "
                    f"({hedge_range['min_m']:g} to {hedge_range['max_m']:g} m)")
    return {'site': site, 'base': base, 'field': field, 'cls': cls, 'rule': rule, 'override': override, 'pinned': pinned}


def design(site_path, output, log=print, layout_override=None):
    """layout_override: an owner-set layout to apply to this run, as the site key of the same name would
    (used by consultation runs to score several layouts on one unchanged site file)."""
    ctx = prepare(site_path, layout_override)          # raises before any output directory exists
    site, base, field, cls, rule, override, pinned = (ctx[k] for k in ('site', 'base', 'field', 'cls', 'rule', 'override', 'pinned'))
    if not is_scored(cls['land_cover']):               # YD4: before any output directory exists
        raise ValueError(YARD_NOT_SCORED)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=False)
    log(f"[{site['name']}] {cls['design_family']} | grade {cls['smoothed_grade']:.3f} | P/PET {cls['aridity_p_over_pet']:.2f} "
        f"| zone~{cls['hardiness_zone_proxy']} | snow months {cls['snow_months']}")
    native_planting = bool(override) and override.get('planting') == 'native'
    if native_planting:
        cls = dict(cls, native_species_only=True)        # NH2: the species gate admits natives only
        if override['with_alleys']:
            rule['owner_set_exceptions'].append('native planting applies to every tree row in this run, hedge and '
                                                'alley rows alike: the model plants one mix per field (NH4)')
    table = load_species_v2(base / site['species_file'])
    fixers = pick_fixers(table, cls)
    P0, _, _ = base_parameters(site, cls, rule, fixers)
    crop_share = 1 - P0['fixer']['share']
    portfolios = portfolio_options(table, cls, crop_share)
    if not portfolios and native_planting:
        out.rmdir()
        raise ValueError(f"no tree crop native to {cls['region']} suits this site, so a native hedge cannot be planted "
                         'from the species file (NH3); use planting tree_crops or widen the species table')
    if not portfolios:
        raise ValueError('no suitable tree crops for this landscape; widen the species table')
    heights = {s['id']: s['height_m'] for s in table['species']}
    fix_h = max([heights[f] for f in fixers], default=0.0)

    def h_of(pf):
        return min(20.0, max([heights[s['id']] for s in pf] + [fix_h]))
    suit = {role: dict(zip(('eligible', 'rejected'), suitability(table, cls, role)))
            for role in ('tree_crop', 'coppice_crop', 'fixer_tree', 'cover_legume')}
    assumed = site.get('assumed_effects', ASSUMED_BY_CLASS[cls['aridity_class']])
    T = site.get('confirm_years', 40)
    search_kw = {}
    if override:
        search_kw['override'] = override
        # LO8: an owner-set layout that breaks a rule the override cannot lift is refused, not adjusted
        bad = check_design(rule, pinned.metrics['tree_cells'] / pinned.metrics['field_cells'], override['mode'], 0.0, P0)
        if bad:
            out.rmdir()
            raise ValueError('layout_override breaks a landscape rule (LO8): ' + '; '.join(bad))
    res = run_search(field, cls, rule, P0, portfolios, h_of, machinery_m=site['machinery_m'],
                     row_m=override['row_m'] if override else site.get('row_m', 5.0),
                     assumed=assumed, carbon_price=site.get('carbon_price_usd_t', 50.0),
                     screen_years=site.get('screen_years', 15), confirm_years=T, top_k=site.get('top_k', 3), log=log,
                     **search_kw)
    best = res['best']
    conf = res['confirm'][best['name']]
    d = conf['design']
    pf = portfolios[best['portfolio']]
    rc, Pc = conf['runs'][('central', 'zero_effect')]
    viol = check_design(rule, d.metrics['tree_cells'] / d.metrics['field_cells'], best['mode'], best['strip_fraction'], Pc)
    elig_ids = [x for x, _ in suit['tree_crop']['eligible'] + suit['coppice_crop']['eligible']]
    gate_ok = all(sp['id'] in elig_ids for sp in pf) and \
        all(f in [x for x, _ in suit['fixer_tree']['eligible']] for f in fixers)
    verdict = success(conf, res['baseline'], T, viol, gate_ok)
    years = list(range(1, T + 1))
    pred = predictions(conf, field, years)
    plan = sampling_plan(field, d, h_of(pf))
    impl = implementation(cls, rule, d, Pc, pf, fixers, rc, field, table)
    # decision rows for every finalist, draw and effect mode at the final horizon
    table_rows = []
    for name, c in res['confirm'].items():
        for (draw, em), (r, P) in c['runs'].items():
            row = compare(r[T], res['baseline'][draw][1][T], P)
            table_rows.append(dict(design=name, draw=draw, effects=em, **{k: v for k, v in row.items()
                                                                          if not isinstance(v, dict)}))
    # water: July alley soil water vs A in the dry draw
    jul = {}
    for (draw, em), (r, P) in conf['runs'].items():
        jul[f'{draw}/{em}'] = r['monthly_alley_soil_water_mm'].get(7)
    julA = {draw: res['baseline'][draw][1]['monthly_alley_soil_water_mm'].get(7) for draw in DRAWS}
    hedge_checks = hedge_verification(d, Pc, field) if d.hedge else {}
    if native_planting:
        by_id = {s['id']: s for s in table['species']}
        hedge_checks['NH2_every_planted_species_native'] = all(
            is_native(by_id[sid], cls['region']) is True for sid in [sp['id'] for sp in pf] + list(fixers))
    checks = {
        **hedge_checks,
        'LG1_regression_hook': 'see tests/test_landscape.py::test_v050_golden',
        'S_all_balances_close': verdict['criteria']['S6_balances_close'],
        'NG1_integrity_rules_pass': not viol,
        'LG12_species_gate_pass': gate_ok,
        'finalists_robustly_ranked': all('robust_score' in s for s in res['finalists']),
    }
    dump(out / 'classification.json', cls)
    dump(out / 'rules.json', rule)
    dump(out / 'suitability.json', suit)
    dump(out / 'portfolios.json', portfolios)
    dump(out / 'screen.json', res['screen'])
    dump(out / 'finalists.json', res['finalists'])
    dump(out / 'decisions.json', table_rows)
    dump(out / 'success.json', verdict)
    dump(out / 'implementation.json', impl)
    dump(out / 'monitoring_plan.json', {'sampling_points': plan, 'schedule': schedule(cls, cls['snow_climate'])})
    write_predictions_csv(out / 'predictions.csv', pred)
    dump(out / 'parameters_best_central_zero_effect.json', export(Pc))
    dump(out / 'water_july_alley_soil_mm.json', {'design': jul, 'A': julA})
    best_out = {'layout_source': 'owner_set'} if override else {}     # LO6; absent on a searched run (LO7)
    if d.hedge:
        best_out['hedge_planting'] = 'native' if native_planting else 'tree_crops'
    dump(out / 'best_design.json', {**best_out, 'name': best['name'], 'mode': best['mode'], 'alley_m': best['alley_m'],
                                    'strip_fraction': best['strip_fraction'], 'habitat': best['habitat'],
                                    'pollinator_habitat_ha': rc[T]['pollinator_habitat_ha'],
                                    'field_share_within_forage_range': rc[T]['field_share_within_forage_range'],
                                    'portfolio': pf, 'fixers': fixers,
                                    'metrics': d.metrics, 'tree_cells': [i for i in range(field.n) if d.row[i]],
                                    'strip_cells': [i for i in range(field.n) if d.strip and d.strip[i]],
                                    **({'hedge_cells': [i for i in range(field.n) if d.hedge[i]],
                                        'hedge_max_cut_fraction': max_cut_fraction(Pc)} if d.hedge else {})})
    dump(out / 'verification.json', checks)
    write_report(out, site, cls, rule, suit, res, best, d, pf, fixers, verdict, impl, table_rows, jul, julA, field, T,
                 override=override)
    manifest_extra = {'layout_override': dict(override, exceptions=rule['owner_set_exceptions'])} if override else {}
    dump(out / 'manifest.json', {
        **manifest_extra,
        'model': 'contour.designer', 'version': __version__, 'python': platform.python_version(),
        'claim_class': 'simulated', 'data_kind': field.data_kind,
        'source_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sorted(Path(__file__).parent.glob('*.py'))},
        'limitations': ['monthly bucket hydrology; no irrigation, groundwater or event hydraulics',
                        'illustrative shelter, competition and snow-trap effects (zero-effect runs are the control)',
                        'species yields, prices, bearing ages, hardiness and invasive statuses are REVIEW REQUIRED',
                        'hardiness from a monthly-normal proxy, not the USDA map',
                        'wind rose from modal hourly directions, a coarse proxy',
                        'no calibration against field measurements'],
    })
    if not any(v is False for v in checks.values()):
        # The same result as a Land Package, the open file other tools read (failed runs are not exported).
        from .land_package_export import write as write_land_package
        write_land_package(out, site['name'])
    dump(out / 'OUTPUT_SHA256.json', {str(p.relative_to(out)): hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in sorted(out.rglob('*')) if p.is_file()})
    log(f"[{site['name']}] best {best['name']} {best['mode']} alley {best['alley_m']} m, {best['portfolio']}: "
        f"{verdict['verdict']} {verdict['failing']}")
    return verdict, checks


def write_report(out, site, cls, rule, suit, res, best, d, pf, fixers, verdict, impl, rows, jul, julA, field, T,
                 override=None):
    L = []
    L.append(f"# {site['name']}: landscape design report (simulated)\n")
    L.append('Research software output. Terrain, soils, land cover and climate normals are public data; process '
             'rates, prices, species performance and shelter effects are labeled assumptions. A "confirmed (model)" '
             'verdict is a statement about the simulations, not a field guarantee.\n')
    L.append('## Landscape class\n')
    L.append(f"- Family: **{cls['design_family']}** (slope {cls['slope_class']}, smoothed grade {cls['smoothed_grade'] * 100:.1f}%)")
    L.append(f"- Climate: P {cls['annual_precip_mm']:.0f} mm, PET {cls['annual_pet_mm']:.0f} mm, P/PET {cls['aridity_p_over_pet']:.2f} "
             f"({cls['aridity_class']}); {cls['snow_months']} months below 0 °C; hardiness zone proxy {cls['hardiness_zone_proxy']}")
    L.append(f"- Wind: summer from {cls['summer_wind_from']}, winter from {cls['winter_wind_from']}")
    for n in rule['notes']:
        L.append(f'- {n}')
    L.append('\n## Tree crops (after Smith, *Tree Crops*)\n')
    L.append('Eligible: ' + ', '.join(f'{i} ({why})' for i, why in suit['tree_crop']['eligible']) + '\n')
    L.append('Rejected: ' + '; '.join(f'{i}: {why}' for i, why in suit['tree_crop']['rejected']) + '\n')
    L.append(f"Nitrogen fixers in the row: {', '.join(fixers) or 'none'}\n")
    L.append('## Search\n')
    if override:
        def rows_text(o):
            return ((f"straight rows at bearing {o['bearing_deg']:g} degrees" if o['mode'] == 'straight'
                     else o['mode'].replace('_', ' ') + ' rows') + f", alley {o['alley_m']:g} m, row {o['row_m']:g} m")
        if override['mode'] == HEDGE_MODE:
            how = (f"permanent perimeter hedge {override['hedge_width_m']:g} m wide on the outer field edge"
                   + (' (the default width for a field this size)' if override.get('hedge_width_source') == 'default_for_field_area' else '')
                   + f" (default range for this field {rule['hedge_width_range']['min_m']:g} to {rule['hedge_width_range']['max_m']:g} m)"
                   + (', with ' + rows_text(override['with_alleys']) + ' inside it' if override['with_alleys'] else '')
                   + ('; planted with species native to this region only' if override.get('planting') == 'native' else ''))
        else:
            how = rows_text(override)
        L.append(f"**Layout set by the owner** (`layout_override` in the site file): {how}. "
                 f"The geometry search was skipped. The tree-crop mix and the native "
                 'habitat were still searched on this layout, and it was confirmed and scored like any other design.'
                 + (' Outside the range the search would propose: ' + '; '.join(rule['owner_set_exceptions']) + '.'
                    if rule['owner_set_exceptions'] else '') + '\n')
    ok = [s for s in res['screen'] if not s['violations']]
    L.append(f"{len(res['screen'])} candidates (staged: geometry, then tree-crop mix, then strips), {len(ok)} admissible, screened {site.get('screen_years', 15)} years "
             f"(central climate, assumed effects). Finalists re-run {T} years under dry/central/wet climate x zero/assumed "
             'effects and ranked by their worst case.\n')
    L.append('| Candidate | Layout | Alley m | Native habitat | Row mix | Screen score | Worst-case score |')
    L.append('|---|---|---|---|---|---|---|')
    for s in sorted(ok, key=lambda s: -s['score'])[:10]:
        L.append(f"| {s['name']} | {s['mode']} | {_fmt(s['alley_m'], 0)} | {s['habitat'].replace('_', ' ')} | {s['portfolio']} | "
                 f"{_fmt(s['score'], 0)} | {_fmt(s.get('robust_score'), 0)} |")
    L.append('\nScore = NPV vs conventional (2026 USD) + carbon at '
             f"${site.get('carbon_price_usd_t', 50.0):.0f}/t on the reversal-adjusted, leakage-net removal (field total).\n")
    hab = [s for s in res['finalists'] if s.get('pollinator_habitat_ha', 0) > 0]
    nohab = [s for s in res['finalists'] if s.get('pollinator_habitat_ha', 0) == 0]
    if hab and nohab:
        bh, bn = max(hab, key=lambda s: s['robust_score']), max(nohab, key=lambda s: s['robust_score'])
        L.append(f"Price of pollinator habitat (best habitat finalist vs best without, worst case): "
                 f"${bn['robust_score'] - bh['robust_score']:,.0f} over {T} years for {bh['pollinator_habitat_ha']:.2f} ha "
                 f"({bh['habitat'].replace('_', ' ')}). Pollination gains count only in the assumed-effects runs until measured.\n")
    L.append(f"## Chosen design: {best['name']}\n")
    if d.hedge:
        m = d.metrics
        L.append(f"- Perimeter hedge {m['hedge_width_m']:g} m wide: {m['hedge_area_ha']:.2f} ha "
                 f"({m['hedge_cells'] / m['field_cells'] * 100:.1f}% of the field), permanent: planted once, never cleared; "
                 f"the largest single cut takes {max_cutfrac_pct(Pc_of(res, best)):.0f}% of the standing wood above ground"
                 + (f". Alley rows inside the hedge: {m['inner_mode'].replace('_', ' ')}, alley {m['alley_m']:g} m, "
                    f"{m['alley_row_area_ha']:.2f} ha" if m['alley_row_cells'] else ''))
    alley_text = (f"alley {best['alley_m']:.0f} m ({best['alley_m'] / site['machinery_m']:.0f} machinery passes), "
                  if best['alley_m'] else '')
    L.append(f"- Layout {best['mode']}, {alley_text}"
             f"tree rows {d.metrics['tree_area_ha']:.2f} ha of {d.metrics['field_area_ha']:.2f} ha; native habitat: "
             f"{best['habitat'].replace('_', ' ')}"
             + (f" ({best['strip_fraction'] * 100:.0f}% of field)" if best['strip_fraction'] else ''))
    rc, Pc = res['confirm'][best['name']]['runs'][('central', 'zero_effect')]
    L.append(f"- Pollinator habitat {rc[T]['pollinator_habitat_ha']:.2f} ha; "
             f"{rc[T]['field_share_within_forage_range'] * 100:.0f}% of the field within {Pc['pollination']['range_m']:.0f} m of it")
    if rc[T]['coppice_product_t'] > 0:
        L.append(f"- Coppice harvest over {T} years: {rc[T]['coppice_product_t']:.1f} t dry matter "
                 + ', '.join(f'{k} {v:.1f} t' for k, v in rc[T]['coppice_product_by_species_t'].items()))
    L.append('- Row mix: ' + ', '.join(f"{sp['id']} {sp['share'] * 100:.0f}%" for sp in pf)
             + (f", fixers {', '.join(fixers)}" if fixers else ''))
    L.append(f"\n{design_map(field, d, 'Chosen design: tree rows in green at true width, native strips in gold, elevation lines every 2 m')}\n")
    L.append(f"## Long-term success test: **{verdict['verdict']}**\n")
    for k, v in verdict['criteria'].items():
        L.append(f"- {'PASS' if v else 'FAIL'} {k}: {verdict['definitions'][k]}")
    dd = verdict['detail']
    L.append(f"\nWorst-case net carbon {_fmt(dd['worst_net_tCO2e'])} tCO2e, best {_fmt(dd['best_net_tCO2e'])}; "
             f"breakeven year (central) {dd['breakeven_year_central'] or 'not within horizon'}; "
             f"minimum establishment survival {_fmt(dd['min_establishment_survival'], 2)}. "
             f"Upfront support that would bring breakeven to year 25 (central): ${_fmt(dd['upfront_support_for_year25_breakeven_usd'], 0)} "
             f"(${_fmt(dd['upfront_support_per_row_ha_usd'], 0)} per ha of tree row), the size of a cost-share or "
             'pre-purchase agreement that closes the gap.\n')
    L.append(f'## Outcomes at year {T} vs conventional (chosen design)\n')
    L.append('| Draw | Effects | Net carbon tCO2e | Reversal-adj. tCO2e | With food/feed substitution | NPV vs A $ | Outflow change mm | July alley water mm (A) |')
    L.append('|---|---|---|---|---|---|---|---|')
    for r in rows:
        if r['design'] != best['name']:
            continue
        L.append(f"| {r['draw']} | {r['effects']} | {_fmt(r['net_additional_tCO2e'])} | {_fmt(r['reversal_adjusted_net_tCO2e'])} | "
                 f"{_fmt(r['net_additional_with_substitution_tCO2e'])} | {_fmt(r['npv_vs_A_usd2026'], 0)} | "
                 f"{_fmt(r['field_outflow_change_mm'])} | {_fmt(jul.get(r['draw'] + '/' + r['effects']))} ({_fmt(julA[r['draw']])}) |")
    L.append('\nThe substitution column credits tree food/feed against displaced crop output; it is reported, never used as the headline.\n')
    # grounding checks (LG16): field-scale carbon vs literature, and leakage-factor sensitivity
    rcz = res['confirm'][best['name']]['runs'][('central', 'zero_effect')][0]
    rA = res['baseline']['central'][1]
    fha = d.metrics['field_area_ha']
    dc = {k: rcz[T]['pool_change_tC'][k] - rA[T]['pool_change_tC'][k] for k in ('woody', 'soc', 'biochar')}
    tha = max(d.metrics['tree_area_ha'], 1e-9)
    L.append(f"Carbon gain vs A (central, zero effects): woody {dc['woody'] / tha / T:.2f} tC per ha of tree row per year "
             f"({dc['woody'] / fha / T:.2f} per field ha); soil {dc['soc'] / fha / T:.2f} and biochar {dc['biochar'] / fha / T:.2f} "
             'tC per field ha per year. Benchmarks: COMET-Planner windbreak ~0.7 (dry) to ~1.2 (moist) tC per planted ha per year; '
             'Cardinael et al. 2018 temperate hedgerow SOC ~0.45 tC/ha/yr. The model\'s row-zone SOC response is not yet calibrated.\n')
    cz = next(r for r in rows if r['design'] == best['name'] and r['draw'] == 'central' and r['effects'] == 'zero_effect')
    lam = res['confirm'][best['name']]['runs'][('central', 'zero_effect')][1]['leakage']['crop_tco2e_per_t']
    sens = {f: cz['gross_additional_tCO2e'] - lam * f * cz['crop_product_deficit_t'] for f in (0.25, 1.0, 3.0)}
    L.append(f"Leakage-factor sensitivity (central, zero effects; the defensible range spans ~0.2-3 tCO2e/t grain): net carbon "
             f"{sens[0.25]:,.1f} / {sens[1.0]:,.1f} / {sens[3.0]:,.1f} tCO2e at {lam * 0.25:.2f} / {lam:.2f} / {lam * 3:.2f} tCO2e per t.\n")
    # LG19: Verra VMD0054 v1.1 leakage (one-time land conversion) beside the per-tonne factor
    vmd = {}
    for (draw, em), (r, P) in res['confirm'][best['name']]['runs'].items():
        v = vmd0054_leakage(r, res['baseline'][draw][1], fha, site.get('vmd0054'))
        cr = next(x for x in rows if x['design'] == best['name'] and x['draw'] == draw and x['effects'] == em)
        v['net_tCO2e'] = cr['gross_additional_tCO2e'] - v['leakage_tCO2e']
        v['reversal_adjusted_net_tCO2e'] = v['net_tCO2e'] - cr['reversal_exposure_tCO2e']
        vmd[f'{draw}/{em}'] = v
    vc = vmd['central/zero_effect']
    worst_v = min(v['reversal_adjusted_net_tCO2e'] for v in vmd.values())
    L.append(f"Verra VMD0054 v1.1 leakage (leakage-only defaults IS 75% x NL 40%, new land assumed forest at "
             f"{vc['parameters']['delta_cs_tC_ha']:.0f} tC/ha, counted once): peak displaced output "
             f"{vc['max_annual_deficit_t']:,.1f} t/yr at a regional yield of {vc['regional_yield_t_ha_yr']:.2f} t/ha/yr "
             f"= {vc['converted_area_ha']:.2f} ha converted, {vc['leakage_tCO2e']:,.1f} tCO2e (central, zero effects; "
             f"the per-tonne factor charges {cz['leakage_tCO2e']:,.1f}). Reversal-adjusted net under VMD0054: "
             f"{vc['reversal_adjusted_net_tCO2e']:,.1f} central, {worst_v:,.1f} worst case; S1 under VMD0054 "
             f"{'holds' if worst_v > 0 else 'fails'}. Cross-commodity netting of the new tree crops (v1.1) is "
             'allowed but not computed here.\n')
    dump(out / 'leakage_vmd0054.json', vmd)
    cs = cost_share_estimate(site.get('cost_share_reference'), d.metrics['tree_area_ha'], effective_row_m(d),
                             impl['plants_total'], best['strip_fraction'] * fha)
    if cs['items']:
        need = dd['upfront_support_for_year25_breakeven_usd'] or 0.0
        L.append('Indicative cost-share from published NRCS schedules (standard rates; actual contracts set by the NRCS planner):\n')
        for i in cs['items']:
            L.append(f"- {i['program']} FY{i['fiscal_year']} {i['practice']}, {i['component']}: ${i['rate_usd']:.2f} per "
                     f"{i['unit'].replace('_', ' ')} x {i['quantity']:,.0f} = ${i['payment_usd']:,.0f}")
        L.append(f"\nTotal ${cs['total_usd']:,.0f} against ${need:,.0f} upfront support needed for year-25 breakeven"
                 + ((' (fully covered).' if cs['total_usd'] >= need else f" ({cs['total_usd'] / need * 100:.0f}% covered).")
                    if need > 0 else '.') + '\n')
        dump(out / 'cost_share.json', dict(cs, support_needed_usd=need))
    L.append('## Implementation\n')
    L.append(f"- Row area {impl['row_area_ha']:.2f} ha, {impl['plants_total']:,} plants, replanting allowance "
             f"{impl['replanting_allowance_plants']:,} (central draw)")
    L.append('\n| Species | Native to this region | Share of row | Plants | First harvest yr | Full bearing yr |')
    L.append('|---|---|---|---|---|---|')
    for s in impl['nursery_stock']:
        L.append(f"| {s['common']} | {native_label(s['native_to_region'])} | {s['share_of_row']:.2f} | {s['plants']:,} | "
                 f"{_fmt(s['first_harvest_year'])} | {_fmt(s['full_bearing_year'])} |")
    L.append(f"\nNative means native to the {cls['region'].replace('_', ' ')} region as the species file states it. The file is "
             'an analyst draft: check a state flora or extension list before describing a planting as native.\n')
    for c in impl['calendar']:
        L.append(f'- {c}')
    L.append('\n## Monitoring\n')
    L.append('Predictions with envelopes (all draws and effect modes) are in `predictions.csv`; stratified sampling points '
             'and the schedule are in `monitoring_plan.json`. Field observations checked with '
             '`python3 -m contour.monitor_check` return on_track / watch / off_track per indicator and year.\n')
    (out / 'report.md').write_text('\n'.join(L + [''] + share_lines(__version__)) + '\n')
    (out / 'report.html').write_text(html_page(site['name'], L, footer=share_html(__version__)))


def html_page(title, lines, footer=''):
    import html as _h
    from .report import _md_to_html
    svgs, md = [], []
    for ln in lines:
        if ln.strip().startswith('<svg'):
            svgs.append(ln.strip())
            md.append(f'SVGSLOT{len(svgs) - 1}')
        else:
            md.append(ln)
    body = _md_to_html('\n'.join(md))
    for k, sv in enumerate(svgs):
        body = body.replace(f'<p>SVGSLOT{k}</p>', f'<div class="map">{sv}</div>')
    css = ('body{font:15px/1.5 system-ui,sans-serif;max-width:980px;margin:24px auto;padding:0 16px;'
           'background:#fbfaf6;color:#1d2a22}table{border-collapse:collapse;font-size:13px;margin:8px 0}'
           'td,th{border:1px solid #c8ccc4;padding:3px 6px;text-align:left}.map{max-width:560px}'
           '@media (prefers-color-scheme: dark){body{background:#141a16;color:#e3e8e1}td,th{border-color:#3b463e}}')
    return (f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{_h.escape(title)}</title><style>{css}</style></head><body>{body}{footer}</body></html>')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--site', required=True)
    ap.add_argument('--output', required=True)
    a = ap.parse_args()
    verdict, checks = design(a.site, a.output)
    bad = [k for k, v in checks.items() if v is False]
    if bad:
        raise SystemExit(f'verification failed: {bad}')


if __name__ == '__main__':
    main()
