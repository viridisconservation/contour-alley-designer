"""Smooth design map in the designer report: invariants RD1 to RD6."""
import re
import sys
import unittest
import xml.dom.minidom
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from contour.layout import layout, perimeter_hedge, prairie_strips
from contour.optimize import build
from contour.render import design_map, level_segments, outline_loops, row_segments, _padded, _signed_area
from contour.terrain import Field, load_json, synthetic_hillslope
import dataclasses

CLS = {'summer_wind_from': 'W', 'winter_wind_from': 'NW'}


def hill(rows=30, cols=34):
    return synthetic_hillslope(rows=rows, cols=cols, cell_m=5.0, grade=0.08, undulation_m=1.0)


def seg_len(segs):
    return sum(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 for x0, y0, x1, y1 in segs)


def cell_of(field, x, y):
    r, c = int(y // field.cell_m), int(x // field.cell_m)
    return (r, c) if 0 <= r < field.rows and 0 <= c < field.cols else None


class Rows(unittest.TestCase):
    def check_follows_design(self, f, mode, alley, bearing=None):
        d, _ = build(f, CLS, mode, alley, 5.0, 5.0, 0.0, 'X', bearing)
        segs = row_segments(f, mode, alley, 5.0, bearing)
        inside = []
        for x0, y0, x1, y1 in segs:
            mid = cell_of(f, (x0 + x1) / 2, (y0 + y1) / 2)
            if mid and f.z[mid[0] * f.cols + mid[1]] is not None:
                inside.append((x0, y0, x1, y1, mid))
        self.assertTrue(inside)
        near = 0
        for *_, (r, c) in inside:                                  # RD2: the line lies on or beside a row cell
            near += any(0 <= rr < f.rows and 0 <= cc < f.cols and d.row[rr * f.cols + cc]
                        for rr in (r - 1, r, r + 1) for cc in (c - 1, c, c + 1))
        self.assertGreater(near / len(inside), 0.97, mode)
        drawn_ha = seg_len([s[:4] for s in inside]) * 5.0 / 1e4     # RD2: length x true width = tree-row area
        self.assertLess(abs(drawn_ha - d.metrics['tree_area_ha']) / d.metrics['tree_area_ha'], 0.15, (mode, drawn_ha))
        return d

    def test_RD1_RD2_contour_rows_follow_the_engine(self):
        f = hill()
        for mode in ('parallel_contour', 'true_contour'):
            self.check_follows_design(f, mode, 20.0)

    def test_RD1_RD2_straight_rows_follow_the_engine_and_stay_straight(self):
        f = hill()
        self.check_follows_design(f, 'straight', 20.0, 20.0)
        segs = row_segments(f, 'straight', 20.0, 5.0, 20.0)
        for x0, y0, x1, y1 in segs:                                # bearing 20 degrees clockwise from north (up)
            if abs(x1 - x0) + abs(y1 - y0) > 1e-6:
                cross = (x1 - x0) * -0.9396926 - (y1 - y0) * 0.3420201   # screen direction (sin 20, -cos 20)
                self.assertAlmostEqual(cross / (((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5), 0.0, places=6)

    def test_RD1_rows_drawn_at_true_width(self):
        f = hill()
        for row_m in (5.0, 8.0):
            d = layout(f, 'C', 'parallel_contour', alley_m=20.0, row_m=row_m, tree_cells=200, machinery_m=5.0)
            svg = design_map(f, d, 't')
            self.assertEqual(re.search(r'stroke-width="([\d.]+)" stroke-linecap="round" class="rows"', svg).group(1),
                             f'{row_m:g}')
        self.assertIn(f'viewBox="0 0 {f.cols * 5} ', svg)             # one user unit is one metre

    def test_RD1_hedge_band_is_its_width_and_skips_holes(self):
        z = [None if (5 <= r <= 6 and 6 <= c <= 7) else 100 + 0.3 * (12 - r) for r in range(12) for c in range(14)]
        f = Field(12, 14, 5.0, tuple(z), tuple(1.0 for _ in z), data_kind='synthetic').validate()
        d = perimeter_hedge(f, 'H', 10)
        svg = design_map(f, d, 't')
        m = re.search(r'<path d="([^"]+)" fill="none" stroke="#2b6a43" stroke-width="([\d.]+)" [^>]*class="hedge"', svg)
        self.assertEqual(m.group(2), '20')                           # stroked 2 x 10 m, clipped to the field
        self.assertEqual(m.group(1).count('Z'), 1)                   # the outer loop only
        loops = outline_loops(f)
        self.assertEqual(len(loops), 2)
        self.assertLess(_signed_area(loops[0]) * _signed_area(loops[1]), 0)
        self.assertEqual(abs(sum(_signed_area(lp) for lp in loops)), len(f.active_cells()) * 25.0)


class Furniture(unittest.TestCase):
    def test_RD3_contours_every_two_metres(self):
        f = hill()
        zg = _padded(f, list(f.z))
        lo, hi = min(f.z), max(f.z)
        levels = [k * 2.0 for k in range(int(lo // 2), int(hi // 2) + 2) if lo < k * 2.0 < hi]
        self.assertGreater(len(levels), 3)
        for lv in levels:
            self.assertTrue(level_segments(f, zg, lv), lv)
        flat = [[1.0] * 5 for _ in range(5)]
        self.assertEqual(level_segments(f, flat, 2.0), [])
        x0, y0, x1, y1 = level_segments(Field(1, 1, 10.0, (1.0,), (1.0,)), [[0, 0, 0], [2, 2, 2], [2, 2, 2]], 1.0)[0]
        self.assertEqual((y0, y1), (0.0, 0.0))                       # halfway between node rows at y = -5 and y = 5

    def test_RD4_scale_bar_and_north_arrow(self):
        for f, bar in ((hill(), '50 m (160 ft)'), (load_json(ROOT / 'fixtures/franklin-vt-pilot/field.json'), '100 m (330 ft)')):
            d = layout(f, 'C', 'parallel_contour', alley_m=20.0, row_m=5.0, tree_cells=len(f.active_cells()) // 5)
            svg = design_map(f, d, 'Chosen <design>')
            self.assertIn(f'>{bar}</text>', svg)
            self.assertIn(f'h{bar.split()[0]}M', svg)                 # the bar is that many map metres long
            self.assertIn('class="north"', svg)
            self.assertIn('>N</text>', svg)
            self.assertIn('Chosen &lt;design&gt;', svg)

    def test_RD5_self_contained_valid_and_deterministic(self):
        f = hill()
        d, _ = build(f, CLS, 'parallel_contour', 20.0, 5.0, 5.0, 0.08, 'X')
        a, b = design_map(f, d, 't'), design_map(f, d, 't')
        self.assertEqual(a, b)
        xml.dom.minidom.parseString(a)
        for banned in ('<script', 'http://', 'href', '<image', 'url(http', '@import'):
            self.assertNotIn(banned, a.replace('http://www.w3.org/2000/svg', ''), banned)
        self.assertNotIn('\n', a)                                    # one line, so the report can place it
        src = (ROOT / 'contour' / 'render.py').read_text()
        self.assertEqual(sorted(set(re.findall(r'^(?:import|from) ([\w.]+)', src, re.M))), ['.layout', 'html', 'math'])

    def test_RD6_blocks_and_strips_fall_back_to_cells(self):
        f = hill()
        d = layout(f, 'D', 'sparing_foot', alley_m=20.0, row_m=5.0, tree_cells=120)
        svg = design_map(f, d, 't')
        self.assertNotIn('class="rows"', svg)
        self.assertEqual(re.search(r'<path d="([^"]+)" fill="#2b6a43"/>', svg).group(1).count('Z'), 120)
        c, dn = build(f, CLS, 'parallel_contour', 20.0, 5.0, 5.0, 0.08, 'X')
        svg = design_map(f, c, 't')
        self.assertEqual(re.search(r'<path d="([^"]+)" fill="#c9a227"/>', svg).group(1).count('Z'), sum(c.strip))
        w, _ = build(f, CLS, 'windbreak', 30.0, 5.0, 5.0, 0.0, 'X')   # wind-aligned belts are straight rows
        self.assertIn('class="rows"', design_map(f, w, 't'))


class InTheReport(unittest.TestCase):
    def test_report_carries_the_smooth_map(self):
        import json, tempfile
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import designer_golden as dg
        from contour.designer import design
        with tempfile.TemporaryDirectory() as td:
            design(dg.write_site(td), Path(td) / 'out', log=lambda *a: None)
            page = (Path(td) / 'out' / 'report.html').read_text()
            self.assertEqual(page.count('<div class="map"><svg'), 1)
            self.assertIn('class="rows"', page)
            self.assertIn('class="north"', page)
            self.assertNotIn('<rect x="0" y="0" width="6" height="6"', page)      # the old grid map is gone
            gold = json.loads((Path(__file__).parent / 'golden_designer_small.json').read_text())
            got = dg.collect(Path(td) / 'out')
            # the map is the only thing this change moved: every other output still matches main
            self.assertEqual(dg.differences({k: v for k, v in got.items() if not k.startswith('report.')},
                                            {k: v for k, v in gold.items() if not k.startswith('report.')}), [])


if __name__ == '__main__':
    unittest.main()
