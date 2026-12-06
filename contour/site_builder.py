"""Site builder: a field outline on a map in, a position-free site bundle out.

    python3 -m contour.site_builder --outline outline.json --cover cropland --region northeast \\
        --name "North field" --out runs/north-field

An app has a field its member drew: a ring of longitude and latitude. The designer needs an elevation
grid, climate normals, a wind rose and soil figures. This module fetches those from public United
States services and returns two things: a ``ContourSiteBundle-1`` the design service accepts, with no
position in it, and a private ``placement`` the app keeps so it can put the designer's lines back on
its own map. Standard library only.

This is the one piece of the engine that sees where a field is. It runs beside the app's server, never
inside the design service (SV3).

Invariants:

SB1  Input is checked before any request: a ring of 3 to 200 [lon, lat] points inside the contiguous
     United States, a field of 0.2 to 100 ha, a land cover and region the engine knows.
SB2  The bundle is position-free: a local-frame grid (origin [0, 0], crs LOCAL), elevation relative to
     the field's lowest point, and no station id, name, coordinate or county. It passes the design
     service's own check.
SB3  Position goes only into ``private``: the placement of the grid and the stations and soil units
     used. The app keeps it; nothing here writes or logs it.
SB4  Nothing is invented. A source that fails or returns too little raises SiteBuildError naming the
     source. Soil is never defaulted.
SB5  Every part of the bundle names its source and method.
SB6  The engine loads the result (``designer.prepare``).
SB7  Requests go only to the public services in SOURCES, through one injectable ``fetch``.

The build also names the field's jurisdiction (JU1, JU2 in contour.jurisdiction).
"""
import argparse
import json
import math
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CELL_M = 5.0
MAX_CELLS = 40_000                      # the design service's own limit (SV7)
MIN_HA, MAX_HA = 0.2, 100.0
MAX_SAMPLES = 1000                      # elevation points per request the service returns
SOIL_POINTS = 12
SECTORS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
COVERS = ('cropland', 'hay_pasture', 'native_grassland', 'yard')
CONUS = (-125.0, 24.0, -66.5, 49.5)     # west, south, east, north
SOURCES = {
    'elevation': 'https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/getSamples',
    'stations': 'https://www.ncei.noaa.gov/access/services/search/v1/data',
    'climate': 'https://www.ncei.noaa.gov/access/services/data/v1',
    'soil': 'https://sdmdataaccess.sc.egov.usda.gov/Tabular/post.rest',
    'jurisdiction': 'https://geocoding.geo.census.gov/geocoder/geographies/coordinates',
}
A_WGS84, E2_WGS84 = 6378137.0, 0.00669437999014


class SiteBuildError(Exception):
    """The site could not be built. ``source`` names the input or service at fault; no coordinates in the text."""

    def __init__(self, source, message):
        super().__init__(f'{source}: {message}')
        self.source = source


def http_fetch(url, data=None, timeout=240):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': 'contour-alley-designer site builder'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ---- geometry (SB1, SB3) ---------------------------------------------------------------------------------

def check_outline(outline):
    if not isinstance(outline, list) or not all(isinstance(p, (list, tuple)) and len(p) == 2 and
                                                all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in p)
                                                for p in outline):
        raise SiteBuildError('outline', 'must be a list of [longitude, latitude] pairs (SB1)')
    ring = [[float(x), float(y)] for x, y in outline]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if not 3 <= len(ring) <= 200:
        raise SiteBuildError('outline', 'needs 3 to 200 corners (SB1)')
    w, s, e, n = CONUS
    if not all(w <= x <= e and s <= y <= n for x, y in ring):
        raise SiteBuildError('outline', 'must lie inside the contiguous United States, longitude first (SB1)')
    return ring


def local_frame(ring):
    """Metres east and north of the outline's south-west corner, on the ellipsoid at the field's latitude."""
    lon0, lat0 = min(p[0] for p in ring), min(p[1] for p in ring)
    phi = math.radians(sum(p[1] for p in ring) / len(ring))
    w = math.sqrt(1 - E2_WGS84 * math.sin(phi) ** 2)
    m_per_deg_lat = math.radians(1) * A_WGS84 * (1 - E2_WGS84) / w ** 3
    m_per_deg_lon = math.radians(1) * A_WGS84 / w * math.cos(phi)
    return {'lon0': lon0, 'lat0': lat0, 'm_per_deg_lon': m_per_deg_lon, 'm_per_deg_lat': m_per_deg_lat}


def to_xy(frame, lon, lat):
    return (lon - frame['lon0']) * frame['m_per_deg_lon'], (lat - frame['lat0']) * frame['m_per_deg_lat']


def to_lonlat(placement, x, y):
    """A point of the grid's frame (metres east and north of its south-west corner) back on the map."""
    return placement['lon0'] + x / placement['m_per_deg_lon'], placement['lat0'] + y / placement['m_per_deg_lat']


def _inside(poly, x, y):
    hit, j = False, len(poly) - 1
    for i in range(len(poly)):
        (xi, yi), (xj, yj) = poly[i], poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def grid_mask(ring, frame):
    """rows, cols and the cells whose centres fall inside the outline. Row 0 is the north edge."""
    poly = [to_xy(frame, *p) for p in ring]
    width, height = max(p[0] for p in poly), max(p[1] for p in poly)
    cols, rows = max(1, math.ceil(width / CELL_M)), max(1, math.ceil(height / CELL_M))
    if rows * cols > MAX_CELLS:
        raise SiteBuildError('outline', f'the box around this field is over {MAX_CELLS} cells of {CELL_M:g} m; draw a smaller field (SB1)')
    mask = [[_inside(poly, (c + .5) * CELL_M, (rows - r - .5) * CELL_M) for c in range(cols)] for r in range(rows)]
    ha = sum(map(sum, mask)) * CELL_M * CELL_M / 1e4
    if not MIN_HA <= ha <= MAX_HA:
        raise SiteBuildError('outline', f'the field is {ha:.2f} ha; the designer takes {MIN_HA} to {MAX_HA:g} ha (SB1)')
    return rows, cols, mask


# ---- elevation (SB4, SB5) --------------------------------------------------------------------------------

def elevation(frame, rows, cols, mask, fetch):
    """Elevation at every cell centre: sampled on a coarser lattice in one request, then bilinear."""
    step = 1
    while (math.ceil(rows / step) + 1) * (math.ceil(cols / step) + 1) > MAX_SAMPLES:
        step += 1
    nr, nc = math.ceil(rows / step) + 1, math.ceil(cols / step) + 1
    span = step * CELL_M
    height = rows * CELL_M
    pts = [list(to_lonlat(frame, j * span, height - i * span)) for i in range(nr) for j in range(nc)]
    body = urllib.parse.urlencode({'geometry': json.dumps({'points': pts, 'spatialReference': {'wkid': 4326}}),
                                   'geometryType': 'esriGeometryMultipoint', 'returnFirstValueOnly': 'true',
                                   'interpolation': 'RSP_BilinearInterpolation', 'f': 'json'}).encode()
    try:
        got = json.loads(fetch(SOURCES['elevation'], body)).get('samples') or []
    except (OSError, ValueError) as exc:
        raise SiteBuildError('elevation', f'the elevation service did not answer ({type(exc).__name__}) (SB4)')
    node = [None] * len(pts)
    for s in got:
        try:
            node[int(s['locationId'])] = float(s['value'])
        except (KeyError, TypeError, ValueError, IndexError):
            pass
    if sum(v is None for v in node):
        raise SiteBuildError('elevation', f'{sum(v is None for v in node)} of {len(node)} elevation samples are missing (SB4)')
    z = []
    for r in range(rows):
        fy = (r + .5) / step
        i = min(int(fy), nr - 2)
        ty = fy - i
        for c in range(cols):
            if not mask[r][c]:
                z.append(None)
                continue
            fx = (c + .5) / step
            j = min(int(fx), nc - 2)
            tx = fx - j
            a, b, d, e = node[i * nc + j], node[i * nc + j + 1], node[(i + 1) * nc + j], node[(i + 1) * nc + j + 1]
            z.append((a * (1 - tx) + b * tx) * (1 - ty) + (d * (1 - tx) + e * tx) * ty)
    low = min(v for v in z if v is not None)
    return [None if v is None else round(v - low, 3) for v in z], span


# ---- climate and wind (SB4, SB5) -------------------------------------------------------------------------

def _km(lon1, lat1, lon2, lat2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def nearest_stations(dataset, lon, lat, fetch, reaches=(0.5, 1.0, 2.0, 4.0)):
    """Station ids of a normals dataset, nearest first, widening the search until some are found."""
    for reach in reaches:
        q = urllib.parse.urlencode({'dataset': dataset, 'limit': 100,
                                    'bbox': f'{lat + reach},{lon - reach * 1.4},{lat - reach},{lon + reach * 1.4}'})
        try:
            rows = json.loads(fetch(f"{SOURCES['stations']}?{q}")).get('results') or []
        except (OSError, ValueError) as exc:
            raise SiteBuildError(dataset, f'the station search did not answer ({type(exc).__name__}) (SB4)')
        found = []
        for row in rows:
            try:
                slon, slat = row['location']['coordinates']
                found.append((_km(lon, lat, float(slon), float(slat)), str(row['name']).rsplit('.', 1)[0]))
            except (KeyError, TypeError, ValueError):
                continue
        if found:
            return sorted(found)
    raise SiteBuildError(dataset, 'no station within reach of this field (SB4)')


def _ra_mm_day(lat_deg, doy):
    """FAO-56 extraterrestrial radiation as equivalent evaporation, mm a day."""
    phi = math.radians(lat_deg)
    dr = 1 + 0.033 * math.cos(2 * math.pi * doy / 365)
    dec = 0.409 * math.sin(2 * math.pi * doy / 365 - 1.39)
    ws = math.acos(max(-1.0, min(1.0, -math.tan(phi) * math.tan(dec))))
    return 0.408 * 24 * 60 / math.pi * 0.0820 * dr * (ws * math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.sin(ws))


def hargreaves_monthly(lat, tmax, tmin):
    days = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    mid = [15, 46, 74, 105, 135, 166, 196, 227, 258, 288, 319, 349]
    return [round(max(0.0, 0.0023 * _ra_mm_day(lat, mid[m]) * ((tmax[m] + tmin[m]) / 2 + 17.8) *
                      math.sqrt(max(0.0, tmax[m] - tmin[m]))) * days[m], 1) for m in range(12)]


def _station_rows(dataset, station, types, fetch, **extra):
    q = urllib.parse.urlencode(dict({'dataset': dataset, 'stations': station, 'format': 'json', 'startDate': '0001-01-01',
                                     'endDate': '9996-12-31', 'dataTypes': ','.join(types)}, **extra))
    try:
        rows = json.loads(fetch(f"{SOURCES['climate']}?{q}"))
    except (OSError, ValueError):
        return []
    return rows if isinstance(rows, list) else []


def normals(lon, lat, fetch, tries=5):
    """Monthly normals from the nearest station that has all twelve months of rain and temperature."""
    types = ('MLY-PRCP-NORMAL', 'MLY-TMAX-NORMAL', 'MLY-TMIN-NORMAL', 'MLY-SNOW-NORMAL')
    for km, station in nearest_stations('normals-monthly-1991-2020', lon, lat, fetch)[:tries]:
        rows = sorted(_station_rows('normals-monthly-1991-2020', station, types, fetch, units='metric'), key=lambda r: r.get('DATE', ''))
        try:
            if len(rows) != 12:
                continue
            prcp, tmax, tmin = ([float(r[k]) for r in rows] for k in types[:3])
        except (KeyError, TypeError, ValueError):
            continue
        snow = []
        for r in rows:
            try:
                snow.append(max(0.0, float(r.get('MLY-SNOW-NORMAL') or 0)))
            except (TypeError, ValueError):
                snow.append(0.0)
        public = {'precip_mm_month': prcp, 'tmean_c': [round((a + b) / 2, 2) for a, b in zip(tmax, tmin)],
                  'snowfall_mm_month': snow, 'pet_hargreaves_mm_month': hargreaves_monthly(lat, tmax, tmin),
                  'source': 'NOAA NCEI U.S. Climate Normals 1991-2020 (monthly) at the nearest station with a full record; '
                            'PET by Hargreaves (FAO-56 Ra)', 'data_kind': 'observational'}
        return public, {'station': station, 'distance_km': round(km, 1)}
    raise SiteBuildError('climate normals', 'no nearby station has twelve months of rain and temperature normals (SB4)')


def wind_rose(lon, lat, fetch, tries=3):
    """A coarse eight-sector rose from the nearest station with hourly wind normals."""
    types = ('HLY-WIND-1STDIR', 'HLY-WIND-1STPCT', 'HLY-WIND-AVGSPD')
    for km, station in nearest_stations('normals-hourly-1991-2020', lon, lat, fetch, reaches=(1.0, 2.0, 4.0, 8.0))[:tries]:
        rows = _station_rows('normals-hourly-1991-2020', station, types, fetch)
        out = {}
        for season, months in (('annual', range(1, 13)), ('winter', (12, 1, 2)), ('summer', (6, 7, 8))):
            w = {s: 0.0 for s in SECTORS}
            for h in rows:
                try:
                    if int(str(h['DATE'])[:2]) not in months:
                        continue
                    k, p, v = int(float(h[types[0]])), float(h[types[1]]), float(h[types[2]])
                except (KeyError, TypeError, ValueError):
                    continue
                if 1 <= k <= 8 and p > 0 and v > 0:
                    w[SECTORS[k - 1]] += p * v * v
            total = sum(w.values())
            if total <= 0:
                break
            out[season] = {s: x / total for s, x in w.items()}
        else:
            out.update(source='NOAA NCEI hourly normals 1991-2020 at the nearest station with wind: modal direction weighted by '
                              'frequency x mean speed squared (coarse rose)', data_kind='observational')
            return out, {'station': station, 'distance_km': round(km, 1)}
    raise SiteBuildError('wind', 'no nearby station has hourly wind normals (SB4)')


# ---- soil (SB4, SB5) -------------------------------------------------------------------------------------

def _sda(query, fetch):
    try:
        return json.loads(fetch(SOURCES['soil'], urllib.parse.urlencode({'query': query, 'format': 'JSON'}).encode())).get('Table') or []
    except (OSError, ValueError) as exc:
        raise SiteBuildError('soil', f'the soil survey service did not answer ({type(exc).__name__}); try again (SB4)')


def soil(frame, rows, cols, mask, fetch):
    """Topsoil carbon and water capacity from SSURGO at sampled points of the field. Never defaulted (SB4)."""
    cells = [(r, c) for r in range(rows) for c in range(cols) if mask[r][c]]
    picks = [cells[int((k + .5) * len(cells) / SOIL_POINTS)] for k in range(min(SOIL_POINTS, len(cells)))]
    pts = [to_lonlat(frame, (c + .5) * CELL_M, (rows - r - .5) * CELL_M) for r, c in picks]
    hits = _sda(' UNION ALL '.join(f"SELECT {i} AS k, mukey FROM SDA_Get_Mukey_from_intersection_with_WktWgs84('point({x:.6f} {y:.6f})')"
                                   for i, (x, y) in enumerate(pts)), fetch)
    counts = {}
    for row in hits:
        try:
            counts[int(row[1])] = counts.get(int(row[1]), 0) + 1
        except (TypeError, ValueError, IndexError):
            pass
    if not counts:
        raise SiteBuildError('soil', 'the soil survey has no map unit at this field (SB4)')
    table = _sda('SELECT c.mukey,c.cokey,c.comppct_r,c.compname,m.muname,h.hzdept_r,h.hzdepb_r,h.om_r,h.dbthirdbar_r,h.awc_r,h.hzname '
                 'FROM component c JOIN mapunit m ON m.mukey=c.mukey LEFT JOIN chorizon h ON h.cokey=c.cokey '
                 f"WHERE c.mukey IN ({','.join(str(k) for k in sorted(counts))}) AND c.majcompflag='Yes' "
                 'ORDER BY c.mukey,c.comppct_r DESC,c.cokey,h.hzdept_r', fetch)
    units, lead = {}, {}
    for mk, ck, _pct, comp, mu, top, bot, om, bd, awc, hz in table:
        mk = int(mk)
        if lead.setdefault(mk, ck) != ck:                       # the dominant major component only
            continue
        u = units.setdefault(mk, {'name': mu, 'component': comp, 'soc': 0.0, 'aws': 0.0, 'samples': counts[mk]})
        if top in (None, '') or bot in (None, '') or (hz and str(hz).startswith('O')):
            continue                                            # organic surface horizons are litter, not field soil
        a, b = float(top), float(bot)
        if om not in (None, '') and bd not in (None, ''):
            u['soc'] += float(om) * 0.58 * float(bd) * max(0.0, min(b, 30) - min(a, 30))
        if awc not in (None, ''):
            u['aws'] += float(awc) * max(0.0, min(b, 100) - min(a, 100)) * 10
    units = {mk: u for mk, u in units.items() if u['soc'] > 0 and u['aws'] > 0}
    total = sum(u['samples'] for u in units.values())
    if not total:
        raise SiteBuildError('soil', 'the soil survey has no carbon and water figures for this field (SB4)')
    public = {'soc_tC_ha': round(sum(u['soc'] * u['samples'] for u in units.values()) / total, 1),
              'capacity_mm': round(sum(u['aws'] * u['samples'] for u in units.values()) / total, 1)}
    private = {'units': {str(mk): {'name': u['name'], 'component': u['component'], 'samples': u['samples'],
                                   'soc0_30_tC_ha': round(u['soc'], 1), 'aws0_100_mm': round(u['aws'], 1)} for mk, u in units.items()},
               'method': 'SSURGO dominant major component per map unit at sampled points; SOC = OM x 0.58 x BD x thickness '
                         '0-30 cm (O horizons excluded); AWS = AWC x thickness 0-100 cm',
               'limit': 'Map-unit values are not field measurements; sample the soil before design decisions.'}
    return public, private


# ---- jurisdiction (JU1, JU2) ------------------------------------------------------------------------------

def jurisdiction(lon, lat, fetch):
    """The state, county and town a point is in, from the Census Bureau. Fails if it cannot tell (JU1)."""
    q = urllib.parse.urlencode({'x': f'{lon:.6f}', 'y': f'{lat:.6f}', 'benchmark': 'Public_AR_Current', 'vintage': 'Current_Current',
                                'layers': 'States,Counties,County Subdivisions', 'format': 'json'})
    try:
        geo = json.loads(fetch(f"{SOURCES['jurisdiction']}?{q}"))['result']['geographies']
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SiteBuildError('jurisdiction', f'the Census geography service did not answer ({type(exc).__name__}) (JU1)')

    def first(layer):
        rows = geo.get(layer) or []
        row = rows[0] if rows and isinstance(rows[0], dict) else {}
        return {'name': str(row['NAME']), 'geoid': str(row['GEOID'])} if row.get('NAME') and row.get('GEOID') else None

    state, county = first('States'), first('Counties')
    if not state or not county:
        raise SiteBuildError('jurisdiction', 'could not tell which state and county this field is in (JU1)')
    return {'country': 'US', 'state': state, 'county': county, 'locality': first('County Subdivisions'),
            'source': 'U.S. Census Bureau geocoder, current geographies, at the centre of the field'}


# ---- the build ---------------------------------------------------------------------------------------------

def check_site(*, name, land_cover, region, machinery_m):
    """The site details a build needs, checked before any request (SB1)."""
    if land_cover not in COVERS:
        raise SiteBuildError('land cover', f'must be one of {", ".join(COVERS)} (SB1)')
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 120:
        raise SiteBuildError('name', 'a site needs a name of 1 to 120 characters (SB1)')
    if not isinstance(region, str) or not region:
        raise SiteBuildError('region', 'a species region is required (SB1)')
    if not isinstance(machinery_m, (int, float)) or isinstance(machinery_m, bool) or not 1 <= machinery_m <= 40:
        raise SiteBuildError('machinery', 'machinery width must be 1 to 40 m (SB1)')


def build(outline, *, name, land_cover, region, machinery_m=5.0, fetch=http_fetch):
    """Build a site from a field outline (SB1 to SB7). Returns {'bundle', 'private', 'summary'}."""
    ring = check_outline(outline)
    check_site(name=name, land_cover=land_cover, region=region, machinery_m=machinery_m)
    frame = local_frame(ring)
    rows, cols, mask = grid_mask(ring, frame)
    lon_c, lat_c = to_lonlat(frame, cols * CELL_M / 2, rows * CELL_M / 2)
    with ThreadPoolExecutor(max_workers=5) as pool:                          # the four sources are independent; ask them together
        jobs = [pool.submit(elevation, frame, rows, cols, mask, fetch), pool.submit(normals, lon_c, lat_c, fetch),
                pool.submit(wind_rose, lon_c, lat_c, fetch), pool.submit(soil, frame, rows, cols, mask, fetch),
                pool.submit(jurisdiction, lon_c, lat_c, fetch)]
        (z, span), (climate, climate_private), (wind, wind_private), (ground, ground_private), place = (j.result() for j in jobs)
    cells = sum(v is not None for v in z)
    bundle = {
        'schema': 'ContourSiteBundle-1',
        'site': {'name': name.strip(), 'land_cover': land_cover, 'region': region, 'soil': ground, 'machinery_m': float(machinery_m)},
        'field': {'schema': 'ViridisFieldDEM-1', 'rows': rows, 'cols': cols, 'cell_m': CELL_M, 'z': z,
                  'productivity': [1.0] * len(z), 'origin_m': [0, 0], 'crs': 'LOCAL',
                  'vertical_datum': 'relative to the field minimum',
                  'source': f'USGS 3DEP elevation sampled every {span:g} m and interpolated to {CELL_M:g} m; '
                            'field = cells inside the outline the owner drew; location removed',
                  'data_kind': 'observational'},
        'climate_normals': climate,
        'wind': wind,
    }
    return {
        'bundle': bundle,
        'private': {'note': 'Private. Keep with the parcel; never send to the design service or publish.',
                    'placement': dict(frame, rows=rows, cols=cols, cell_m=CELL_M,
                                      frame='x metres east and y metres north of (lon0, lat0), the grid\'s south-west corner'),
                    'jurisdiction': place,                                    # JU2: a coarse position, so private
                    'climate': climate_private, 'wind': wind_private, 'soil': ground_private},
        'summary': {'field_area_ha': round(cells * CELL_M * CELL_M / 1e4, 3), 'field_cells': cells,
                    'relief_m': max(v for v in z if v is not None),
                    'limits': ['Land cover is what the owner chose, not a survey of management history.',
                               'Soil figures are soil-survey map-unit values, not field measurements.',
                               'Climate and wind are from the nearest stations with a full record, not from the field.',
                               'Local, state and federal rules were not checked by the site builder; see contour.jurisdiction.notice.']},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--outline', required=True, help='JSON file: a list of [longitude, latitude] corners')
    ap.add_argument('--name', required=True)
    ap.add_argument('--cover', choices=COVERS, required=True)
    ap.add_argument('--region', required=True, help='species-table region, e.g. northeast')
    ap.add_argument('--machinery-m', type=float, default=5.0)
    ap.add_argument('--out', required=True, help='new directory for bundle.json and PRIVATE_site.json')
    a = ap.parse_args(argv)
    try:
        got = build(json.loads(Path(a.outline).read_text()), name=a.name, land_cover=a.cover, region=a.region, machinery_m=a.machinery_m)
    except SiteBuildError as exc:
        sys.exit(str(exc))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=False)
    (out / 'bundle.json').write_text(json.dumps(got['bundle']))
    (out / 'PRIVATE_site.json').write_text(json.dumps(got['private'], indent=1))
    s = got['summary']
    print(f"wrote {out.name}: {s['field_cells']} cells, {s['field_area_ha']} ha, relief {s['relief_m']} m")


if __name__ == '__main__':
    main()
