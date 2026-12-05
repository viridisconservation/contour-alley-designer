"""Site builder: invariants SB1 to SB7. No network: every request goes to a recorded-shape fake."""
import json
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from contour import site_builder as sb
from contour.designer import prepare
from contour.service import Service, _position_keys

# A made-up field: about 200 m by 150 m. The coordinates are arbitrary and name no real farm.
OUTLINE = [[-95.0000, 41.0000], [-94.9976, 41.0000], [-94.9976, 41.00135], [-95.0000, 41.00135]]
ARGS = dict(name='Test field', land_cover='cropland', region='northeast', machinery_m=5.0)
SECRETS = ('-95.0', '-94.99', '41.00', 'USC00TEST', 'USW00TEST', 'Testville', 'Loamy test soil', 'Teststate', 'Test County')


class Fake:
    """Answers the four services. ``edit`` lets a test break one answer."""

    def __init__(self, **edit):
        self.calls, self.edit = [], edit

    def __call__(self, url, data=None, timeout=None):
        self.calls.append(url.split('?')[0])
        text = urllib.parse.unquote_plus((data or b'').decode()) + urllib.parse.unquote_plus(url)
        if url.startswith(sb.SOURCES['elevation']):
            pts = json.loads(urllib.parse.parse_qs(data.decode())['geometry'][0])['points']
            self.points = len(pts)
            samples = [{'locationId': i, 'value': str(100 + (p[1] - 41.0) * 4000 + (p[0] + 95.0) * 1500)} for i, p in enumerate(pts)]
            return json.dumps({'samples': self.edit.get('elevation', lambda s: s)(samples)}).encode()
        if url.startswith(sb.SOURCES['stations']):
            if 'monthly' in text:
                rows = [{'name': 'USC00FAR.csv', 'location': {'coordinates': [-95.4, 41.3]}},
                        {'name': 'USC00TEST.csv', 'location': {'coordinates': [-95.05, 41.02]}}]
            else:
                rows = [] if text.count('42.0,') else [{'name': 'USW00TEST.csv', 'location': {'coordinates': [-95.9, 41.3]}}]
                rows = [{'name': 'USW00TEST.csv', 'location': {'coordinates': [-95.9, 41.3]}}]
            return json.dumps({'results': self.edit.get('stations', lambda r, t: r)(rows, text)}).encode()
        if url.startswith(sb.SOURCES['climate']):
            if 'monthly' in text:
                bad = 'USC00TEST' in text and self.edit.get('short_normals')
                rows = [{'DATE': f'{m:02d}', 'NAME': 'Testville', 'LATITUDE': '41.02', 'LONGITUDE': '-95.05', 'MLY-PRCP-NORMAL': str(60 + m),
                         'MLY-TMAX-NORMAL': str(2 * m), 'MLY-TMIN-NORMAL': str(2 * m - 10), 'MLY-SNOW-NORMAL': '5'} for m in range(1, 4 if bad else 13)]
            else:
                rows = [] if self.edit.get('no_wind') else [
                    {'DATE': f'{m:02d}-15T{h:02d}:00:00', 'HLY-WIND-1STDIR': str(7 if m < 6 else 5), 'HLY-WIND-1STPCT': '40', 'HLY-WIND-AVGSPD': '4'}
                    for m in range(1, 13) for h in (0, 12)]
            return json.dumps(rows).encode()
        if url.startswith(sb.SOURCES['soil']):
            if self.edit.get('soil_down'):
                raise TimeoutError('timed out')
            if 'SDA_Get_Mukey' in text:
                self.soil_points = text.count('SDA_Get_Mukey')
                return json.dumps({'Table': self.edit.get('mukeys', [[str(i), '111' if i < 9 else '222'] for i in range(self.soil_points)])}).encode()
            rows = [['111', '9001', '80', 'Testloam', 'Loamy test soil', '0', '5', '50', '0.3', '0.4', 'Oi'],
                    ['111', '9001', '80', 'Testloam', 'Loamy test soil', '5', '30', '3.0', '1.3', '0.18', 'Ap'],
                    ['111', '9001', '80', 'Testloam', 'Loamy test soil', '30', '120', '0.5', '1.5', '0.12', 'Bw'],
                    ['111', '9002', '15', 'Other', 'Loamy test soil', '0', '30', '9.0', '1.0', '0.3', 'A'],
                    ['222', '9003', '90', 'Testclay', 'Clayey test soil', '0', '40', '2.0', '1.4', '0.15', 'A']]
            return json.dumps({'Table': self.edit.get('horizons', rows)}).encode()
        if url.startswith(sb.SOURCES['jurisdiction']):
            geo = {'States': [{'NAME': 'Teststate', 'GEOID': '99'}], 'Counties': [{'NAME': 'Test County', 'GEOID': '99001'}],
                   'County Subdivisions': [{'NAME': 'Testville town', 'GEOID': '9900112345'}]}
            return json.dumps({'result': {'geographies': self.edit.get('geographies', lambda g: g)(geo)}}).encode()
        raise AssertionError('request to a host outside SOURCES: ' + url)


class Build(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = Fake()
        cls.out = sb.build(OUTLINE, fetch=cls.fake, **ARGS)

    def refused(self, source, outline=OUTLINE, fake=None, **edits):
        fake = fake or Fake()
        with self.assertRaises(sb.SiteBuildError) as cm:
            sb.build(outline, fetch=fake, **dict(ARGS, **edits))
        self.assertEqual(cm.exception.source, source)
        for secret in SECRETS:                                               # SB3: an error never carries position
            self.assertNotIn(secret, str(cm.exception))
        return fake

    def test_SB1_input_is_checked_before_any_request(self):
        cases = [('outline', dict(outline='x')), ('outline', dict(outline=OUTLINE[:2])), ('outline', dict(outline=[[41.0, -95.0]] * 3)),
                 ('outline', dict(outline=[[2.35, 48.85], [2.36, 48.85], [2.36, 48.86]])),
                 ('outline', dict(outline=[[-95, 41], [-94.9999, 41], [-94.9999, 41.0001]])),          # far under 0.2 ha
                 ('outline', dict(outline=[[-95, 41], [-94.97, 41], [-94.97, 41.02], [-95, 41.02]])),  # box over the cell limit
                 ('land cover', dict(land_cover='car_park')), ('name', dict(name='')), ('region', dict(region='')),
                 ('machinery', dict(machinery_m=0))]
        for source, kw in cases:
            fake = self.refused(source, **kw)
            self.assertEqual(fake.calls, [], (source, kw))

    def test_SB2_bundle_is_position_free_and_the_service_takes_it(self):
        bundle = self.out['bundle']
        self.assertEqual(_position_keys(bundle), ['field.origin_m'])
        self.assertEqual((bundle['field']['origin_m'], bundle['field']['crs']), ([0, 0], 'LOCAL'))
        text = json.dumps(bundle)
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        self.assertEqual(min(v for v in bundle['field']['z'] if v is not None), 0.0)
        with tempfile.TemporaryDirectory() as td:
            svc = Service(td, runner=lambda d: None)
            try:
                site = svc.add_site(bundle)
                self.assertAlmostEqual(site['field_area_ha'], self.out['summary']['field_area_ha'], 6)
            finally:
                svc.close()

    def test_SB3_position_is_only_in_private(self):
        place = self.out['private']['placement']
        self.assertAlmostEqual(place['lon0'], -95.0)
        self.assertAlmostEqual(place['lat0'], 41.0)
        lon, lat = sb.to_lonlat(place, *sb.to_xy(place, -94.9976, 41.00135))
        self.assertAlmostEqual(lon, -94.9976, 9)
        self.assertAlmostEqual(lat, 41.00135, 9)
        x, y = sb.to_xy(place, -94.9976, 41.00135)                           # about 202 m by 150 m at this latitude
        self.assertAlmostEqual(x, 201.9, delta=0.5)
        self.assertAlmostEqual(y, 149.9, delta=0.5)
        self.assertEqual(self.out['private']['climate'], {'station': 'USC00TEST', 'distance_km': 4.8})
        self.assertIn('111', self.out['private']['soil']['units'])
        self.assertEqual(_position_keys(self.out['summary']), [])

    def test_SB4_nothing_is_invented(self):
        self.refused('elevation', fake=Fake(elevation=lambda s: s[:-3]))
        self.refused('elevation', fake=Fake(elevation=lambda s: []))
        self.refused('climate normals', fake=Fake(short_normals=True, stations=lambda r, t: [x for x in r if 'FAR' not in x['name']]))
        self.refused('wind', fake=Fake(no_wind=True))
        self.refused('normals-hourly-1991-2020', fake=Fake(stations=lambda r, t: r if 'monthly' in t else []))
        self.refused('soil', fake=Fake(soil_down=True))
        self.refused('soil', fake=Fake(mukeys=[]))
        self.refused('soil', fake=Fake(horizons=[['111', '9001', '80', 'x', 'y', None, None, None, None, None, None]]))

    def test_SB4_falls_back_to_the_next_nearest_station_with_a_full_record(self):
        out = sb.build(OUTLINE, fetch=Fake(short_normals=True), **ARGS)
        self.assertEqual(out['private']['climate']['station'], 'USC00FAR')

    def test_SB5_sources_and_figures(self):
        b = self.out['bundle']
        for part in (b['field'], b['climate_normals'], b['wind']):
            self.assertTrue(part['source'])
            self.assertEqual(part['data_kind'], 'observational')
        self.assertEqual(len(b['climate_normals']['pet_hargreaves_mm_month']), 12)
        self.assertEqual(b['climate_normals']['tmean_c'][0], -3.0)
        self.assertAlmostEqual(sum(b['wind']['winter'].values()), 1.0)
        self.assertEqual(max(b['wind']['winter'], key=b['wind']['winter'].get), 'W')         # sector 7
        self.assertEqual(max(b['wind']['summer'], key=b['wind']['summer'].get), 'S')         # sector 5
        # unit 111: O horizon skipped; 3.0 x 0.58 x 1.3 x 25 = 56.55 tC/ha; AWS 0.18 x 25 x 10 + 0.12 x 70 x 10 = 129 mm
        units = self.out['private']['soil']['units']
        self.assertEqual((units['111']['soc0_30_tC_ha'], units['111']['aws0_100_mm']), (56.5, 129.0))   # 56.55 in floating point
        self.assertEqual(units['111']['component'], 'Testloam')                              # the dominant component only
        self.assertEqual(b['site']['soil'], {'soc_tC_ha': round((56.55 * 9 + 48.72 * 3) / 12, 1), 'capacity_mm': round((129 * 9 + 60 * 3) / 12, 1)})
        self.assertEqual(self.fake.soil_points, sb.SOIL_POINTS)
        self.assertTrue(self.out['summary']['limits'])

    def test_SB5_elevation_is_one_request_and_interpolates_a_plane_exactly(self):
        self.assertLessEqual(self.fake.points, sb.MAX_SAMPLES)
        self.assertEqual(self.fake.calls.count(sb.SOURCES['elevation']), 1)
        f = self.out['bundle']['field']
        z = f['z']
        self.assertEqual(len(z), f['rows'] * f['cols'])
        place = self.out['private']['placement']
        want = lambda r, c: 100 + (sb.to_lonlat(place, (c + .5) * 5, (f['rows'] - r - .5) * 5)[1] - 41.0) * 4000 + \
            (sb.to_lonlat(place, (c + .5) * 5, (f['rows'] - r - .5) * 5)[0] + 95.0) * 1500
        cells = [(r, c) for r in range(f['rows']) for c in range(f['cols']) if z[r * f['cols'] + c] is not None]
        low = min(want(r, c) for r, c in cells)
        for r, c in cells[:: max(1, len(cells) // 50)]:
            self.assertAlmostEqual(z[r * f['cols'] + c], want(r, c) - low, 2)
        self.assertGreater(z[0 * f['cols'] + 1] if z[1] is not None else 1, 0)               # row 0 is the north, higher, edge

    def test_SB6_the_engine_loads_it(self):
        with tempfile.TemporaryDirectory() as td:
            svc = Service(td, runner=lambda d: None)
            try:
                sid = svc.add_site(self.out['bundle'])['site_id']
                ctx = prepare(Path(td) / 'sites' / sid / 'site.json')
                self.assertEqual(len(ctx['field'].active_cells()), self.out['summary']['field_cells'])
                self.assertIn(ctx['cls']['land_cover'], ('cropland',))
            finally:
                svc.close()

    def test_SB7_requests_go_only_to_the_named_services(self):
        self.assertTrue(self.fake.calls)
        for url in self.fake.calls:
            self.assertIn(url, sb.SOURCES.values())
        self.assertTrue(all(u.startswith('https://') for u in sb.SOURCES.values()))


if __name__ == '__main__':
    unittest.main()
