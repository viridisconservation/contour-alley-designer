"""Smooth design map for the designer report: one self-contained SVG, standard library only.

The grid map drew one square per cell. This one draws what will be planted:

RD1  Rows are drawn as lines of true width. Each row is a level set of the same scalar field the
     layout engine bands (``layout._scalar``), at the engine's own row positions, stroked ``row_m``
     wide in map units. A perimeter hedge is a band of ``hedge_width_m`` inside the field outline.
RD2  The drawing follows the design: every drawn row centreline lies on or beside the engine's row
     cells, and drawn row area (length x width) matches the design's tree-row area.
RD3  Elevation contours are drawn every 2 m (index lines every 10 m) from the field's own grid.
RD4  A scale bar (metres and feet) and a north arrow are always present. Grid north is up; the map
     carries no coordinates, so it does not locate the field.
RD5  Self-contained and deterministic: no script, no external asset, no dependency beyond the
     standard library, and the same design gives the same bytes.
RD6  Anything the level-set drawing cannot express (a land-sparing block, prairie strips) falls back
     to filled cells, so no planted cell is left off the map.

Units: one SVG user unit is one metre.
"""
import html
import math

from .layout import _scalar

SOIL_LOW, SOIL_HIGH = (239, 230, 196), (210, 192, 136)       # low ground pale, high ground deeper tan
TREE, TREE_EDGE, STRIP, OUTLINE, INK, CONTOUR = '#2b6a43', '#1c4a2e', '#c9a227', '#6b5d33', '#142d24', '#8a7a4a'
CONTOUR_INTERVAL_M = 2.0
SMOOTH_ROWS = {'parallel_contour': 3, 'true_contour': 0}     # box-filter passes on the row field before drawing


def _n(v):
    """Short, stable number text."""
    s = f'{v:.1f}'
    return s[:-2] if s.endswith('.0') else s


# ---------------- grids (padded by one ring so drawing reaches the outer half of edge cells) ----------------

def _padded(field, values):
    """values per cell (None where unknown) -> padded 2-D list, gaps filled from the nearest known cell."""
    R, C = field.rows + 2, field.cols + 2
    g = [[None] * C for _ in range(R)]
    for i, v in enumerate(values):
        if v is not None:
            r, c = divmod(i, field.cols)
            g[r + 1][c + 1] = float(v)
    frontier = [(r, c) for r in range(R) for c in range(C) if g[r][c] is not None]
    while frontier:                                   # breadth-first fill: each gap takes its first neighbour's value
        nxt = []
        for r, c in frontier:
            for rr, cc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                if 0 <= rr < R and 0 <= cc < C and g[rr][cc] is None:
                    g[rr][cc] = g[r][c]
                    nxt.append((rr, cc))
        frontier = nxt
    return g


def _box(g, passes):
    R, C = len(g), len(g[0])
    for _ in range(passes):
        out = [[0.0] * C for _ in range(R)]
        for r in range(R):
            for c in range(C):
                vals = [g[rr][cc] for rr in range(max(0, r - 1), min(R, r + 2)) for cc in range(max(0, c - 1), min(C, c + 2))]
                out[r][c] = sum(vals) / len(vals)
        g = out
    return g


def _xy(field, r, c):
    """Map position (m) of padded-grid node (r, c): cell centres, y down from the north edge."""
    return (c - 0.5) * field.cell_m, (r - 0.5) * field.cell_m


def level_segments(field, g, level):
    """Marching squares on the padded grid: line segments [(x0, y0, x1, y1)] where g crosses ``level``."""
    R, C = len(g), len(g[0])
    segs = []

    def cut(ra, ca, rb, cb):
        a, b = g[ra][ca] - level, g[rb][cb] - level
        t = a / (a - b)
        xa, ya = _xy(field, ra, ca)
        xb, yb = _xy(field, rb, cb)
        return xa + t * (xb - xa), ya + t * (yb - ya)
    for r in range(R - 1):
        row0, row1 = g[r], g[r + 1]
        for c in range(C - 1):
            corners = ((r, c, row0[c]), (r, c + 1, row0[c + 1]), (r + 1, c + 1, row1[c + 1]), (r + 1, c, row1[c]))
            above = [v >= level for _, _, v in corners]
            if all(above) or not any(above):
                continue
            pts = []
            for k in range(4):
                (ra, ca, _), (rb, cb, _) = corners[k], corners[(k + 1) % 4]
                if above[k] != above[(k + 1) % 4]:
                    pts.append(cut(ra, ca, rb, cb))
            for k in range(0, len(pts) - 1, 2):
                segs.append(pts[k] + pts[k + 1])
    return segs


def _path(segs):
    return ''.join(f'M{_n(x0)} {_n(y0)}L{_n(x1)} {_n(y1)}' for x0, y0, x1, y1 in segs)


# ---------------- field outline (exact cell edges, corners cut smooth) ----------------

def outline_loops(field):
    """Closed loops [(x, y), ...] around the field cells, holes included, traced on cell edges."""
    R, C, m = field.rows, field.cols, field.cell_m

    def on(r, c):
        return 0 <= r < R and 0 <= c < C and field.z[r * C + c] is not None
    edges = {}
    for r in range(R):
        for c in range(C):
            if not on(r, c):
                continue
            if not on(r - 1, c):
                edges.setdefault((c, r), []).append((c + 1, r))
            if not on(r, c + 1):
                edges.setdefault((c + 1, r), []).append((c + 1, r + 1))
            if not on(r + 1, c):
                edges.setdefault((c + 1, r + 1), []).append((c, r + 1))
            if not on(r, c - 1):
                edges.setdefault((c, r + 1), []).append((c, r))
    loops = []
    for start in sorted(edges):
        while edges.get(start):
            loop, at = [start], start
            while True:
                at = edges[at].pop(0)
                if at == start:
                    break
                loop.append(at)
            loops.append([(x * m, y * m) for x, y in loop])
    return loops


def _chaikin(loop, passes=2):
    for _ in range(passes):
        out = []
        for k, (x0, y0) in enumerate(loop):
            x1, y1 = loop[(k + 1) % len(loop)]
            out += [(0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1), (0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1)]
        loop = out
    return loop


def _signed_area(loop):
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1])) / 2


def _outline_d(field, outer_only=False):
    """SVG path of the field outline. outer_only leaves out the holes (the hedge does not wrap them, HG1)."""
    loops = outline_loops(field)
    if outer_only:
        sign = _signed_area(max(loops, key=lambda lp: abs(_signed_area(lp)))) > 0
        loops = [lp for lp in loops if (_signed_area(lp) > 0) == sign]
    return ''.join('M' + 'L'.join(f'{_n(x)} {_n(y)}' for x, y in _chaikin(loop)) + 'Z' for loop in loops)


# ---------------- rows ----------------

def row_field(field, mode, bearing_deg):
    """The engine's row scalar on the padded grid, measured from the engine's reference cell."""
    cells = field.active_cells()
    if mode == 'straight':
        th = math.radians(bearing_deg)
        nx, ny = math.cos(th), -math.sin(th)
        d = _scalar(field, 'straight', bearing_deg, 0.5)
        ref = min(cells, key=lambda i: (abs(d[i]), i))
        H = field.rows * field.cell_m
        g = [[0.0] * (field.cols + 2) for _ in range(field.rows + 2)]
        for r in range(field.rows + 2):
            for c in range(field.cols + 2):
                x, y = _xy(field, r, c)
                g[r][c] = x * nx + (H - y) * ny - d[ref]          # exact everywhere: straight rows stay straight
        return g
    d = _scalar(field, mode, 0.0, 0.5)
    ref = min(cells, key=lambda i: (abs(d[i]), i))
    act = set(cells)
    return _box(_padded(field, [d[i] - d[ref] if i in act else None for i in range(field.n)]), SMOOTH_ROWS[mode])


def row_segments(field, mode, alley_m, row_m, bearing_deg=None):
    """Row centrelines: level sets of the row field at whole multiples of alley + row (RD1)."""
    g = row_field(field, mode, bearing_deg)
    period = alley_m + row_m
    lo, hi = min(map(min, g)), max(map(max, g))
    segs = []
    for k in range(math.floor(lo / period), math.ceil(hi / period) + 1):
        segs += level_segments(field, g, k * period)
    return segs


def _rows_spec(design):
    """(mode, alley_m, row_m, bearing) for the alley rows of a design, or None when it has none to draw as lines."""
    m = design.metrics
    mode = m.get('inner_mode') if design.mode == 'perimeter_hedge' else design.mode
    if not m.get('alley_m') or not m.get('row_m'):
        return None
    if mode in SMOOTH_ROWS:
        return mode, m['alley_m'], m['row_m'], None
    if m.get('bearing_deg') is not None:                           # straight rows and wind-aligned belts
        return 'straight', m['alley_m'], m['row_m'], m['bearing_deg']
    return None


def _scale_length(width_m):
    for n in (500, 200, 100, 50, 20, 10, 5):
        if n <= width_m / 3:
            return n
    return 5


def _tint_rect(run, c_end, r, cm):
    c0, rgb = run
    return (f'<rect x="{_n((c0 - 1) * cm - 0.3)}" y="{_n((r - 1) * cm - 0.3)}" width="{_n((c_end - c0) * cm + 0.6)}" '
            f'height="{_n(cm + 0.6)}" fill="#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"/>')


def design_map(field, design, title):
    """The chosen design as one SVG (RD1 to RD6)."""
    cm = field.cell_m
    W, H = field.cols * cm, field.rows * cm
    foot = max(18.0, H * 0.085)                                   # room under the map for the scale bar and title
    fs = foot * 0.36
    cells = field.active_cells()
    zs = [field.z[i] for i in cells]
    lo, hi = min(zs), max(zs)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_n(W)} {_n(H + 2 * foot)}" width="100%" role="img" '
           f'aria-label="{html.escape(title)}"><title>{html.escape(title)}</title>',
           f'<defs><clipPath id="cad-field"><path d="{_outline_d(field)}" clip-rule="evenodd"/></clipPath>'
           f'<filter id="cad-soft" x="-5%" y="-5%" width="110%" height="110%"><feGaussianBlur stdDeviation="{_n(cm * 0.9)}"/></filter></defs>',
           '<g clip-path="url(#cad-field)">']
    # ground: elevation tint with a north-west light, softened so cells do not show
    zg = _box(_padded(field, [field.z[i] if field.z[i] is not None else None for i in range(field.n)]), 1)
    tint = [f'<g filter="url(#cad-soft)"><rect x="0" y="0" width="{_n(W)}" height="{_n(H)}" '
            f'fill="rgb({SOIL_LOW[0]},{SOIL_LOW[1]},{SOIL_LOW[2]})"/>']
    act = [[field.z[r * field.cols + c] is not None for c in range(field.cols)] for r in range(field.rows)]
    for r in range(1, field.rows + 1):
        run = None                                            # (first column, colour): equal neighbours share one rect
        for c in range(1, field.cols + 2):
            if c == field.cols + 1 or not (act[r - 1][c - 1] or any(
                    act[rr][cc] for rr in range(max(0, r - 2), min(field.rows, r + 1))
                    for cc in range(max(0, c - 2), min(field.cols, c + 1)))):
                if run:
                    tint.append(_tint_rect(run, c, r, cm))
                    run = None
                continue
            t = (zg[r][c] - lo) / (hi - lo) if hi > lo else 0.5
            t = min(1.0, max(0.0, t))
            dzdx = (zg[r][c + 1] - zg[r][c - 1]) / (2 * cm)
            dzdy = (zg[r + 1][c] - zg[r - 1][c]) / (2 * cm)       # +y is south
            shade = max(0.82, min(1.08, 1.0 + 4.0 * (dzdx + dzdy) / math.sqrt(2)))   # slopes facing north-west are lit
            rgb = tuple(min(252, 4 * round(max(0, (a + (b - a) * t) * shade) / 4)) for a, b in zip(SOIL_LOW, SOIL_HIGH))
            if run and run[1] != rgb:
                tint.append(_tint_rect(run, c, r, cm))
                run = None
            run = run or (c, rgb)
    out.append(''.join(tint) + '</g>')
    # RD3: 2 m contours, every fifth one heavier
    zsm = _box(zg, 1)
    step = CONTOUR_INTERVAL_M
    thin, index = [], []
    for k in range(math.floor(lo / step), math.ceil(hi / step) + 1):
        (index if k % 5 == 0 else thin).extend(level_segments(field, zsm, k * step))
    lw = max(0.4, cm * 0.12)
    for segs, w, op in ((thin, lw, 0.7), (index, lw * 1.9, 0.85)):
        if segs:
            out.append(f'<path d="{_path(segs)}" fill="none" stroke="{CONTOUR}" stroke-width="{_n(w)}" opacity="{op}" '
                       'stroke-linecap="round"/>')
    # RD6: prairie strips and any rows that are not lines are drawn as their cells
    spec = _rows_spec(design)
    hedge = design.hedge or ()
    blocks = []
    for i in cells:
        r, c = divmod(i, field.cols)
        if design.strip and design.strip[i]:
            blocks.append((STRIP, r, c))
        elif design.row[i] and spec is None and not (hedge and hedge[i]):
            blocks.append((TREE, r, c))
    for colour in (STRIP, TREE):
        d = ''.join(f'M{_n(c * cm)} {_n(r * cm)}h{_n(cm)}v{_n(cm)}h-{_n(cm)}Z' for col, r, c in blocks if col == colour)
        if d:
            out.append(f'<path d="{d}" fill="{colour}"/>')
    # RD1: rows as level-set lines at true width
    if spec:
        mode, alley_m, row_m, bearing = spec
        d = _path(row_segments(field, mode, alley_m, row_m, bearing))
        out.append(f'<path d="{d}" fill="none" stroke="{TREE_EDGE}" stroke-width="{_n(row_m + cm * 0.16)}" stroke-linecap="round"/>'
                   f'<path d="{d}" fill="none" stroke="{TREE}" stroke-width="{_n(row_m)}" stroke-linecap="round" class="rows"/>')
    # RD1: the hedge is the outline stroked twice its width and clipped to the field, so it is exactly that wide
    if design.hedge:
        w = design.metrics['hedge_width_m']
        out.append(f'<path d="{_outline_d(field, outer_only=True)}" fill="none" stroke="{TREE}" stroke-width="{_n(2 * w)}" '
                   'stroke-linejoin="round" class="hedge"/>')
    out.append('</g>')
    out.append(f'<path d="{_outline_d(field)}" fill="none" stroke="{OUTLINE}" stroke-width="{_n(max(0.6, cm * 0.2))}" fill-rule="evenodd"/>')
    # RD4: scale bar, north arrow, title
    bar = _scale_length(W)
    x0, y0 = W * 0.03, H + foot * 0.75
    tick = foot * 0.16
    sw = max(0.5, foot * 0.05)
    out.append(f'<g stroke="currentColor" stroke-width="{_n(sw)}" fill="none" class="scale">'
               f'<path d="M{_n(x0)} {_n(y0)}h{_n(bar)}M{_n(x0)} {_n(y0)}v-{_n(tick)}M{_n(x0 + bar / 2)} {_n(y0)}v-{_n(tick)}'
               f'M{_n(x0 + bar)} {_n(y0)}v-{_n(tick)}"/></g>'
               f'<text x="{_n(x0 + bar + fs * 0.5)}" y="{_n(y0)}" font-size="{_n(fs)}" fill="currentColor">'
               f'{bar} m ({round(bar * 3.28084 / 10) * 10} ft)</text>')
    ax, ay = W * 0.95, H + foot * 0.95
    out.append(f'<g class="north"><path d="M{_n(ax)} {_n(ay)}v-{_n(foot * 0.62)}m-{_n(foot * 0.14)} {_n(foot * 0.2)}'
               f'l{_n(foot * 0.14)} -{_n(foot * 0.2)}l{_n(foot * 0.14)} {_n(foot * 0.2)}" fill="none" stroke="currentColor" '
               f'stroke-width="{_n(sw)}"/><text x="{_n(ax - fs * 1.1)}" y="{_n(ay)}" font-size="{_n(fs)}" '
               f'font-weight="bold" fill="currentColor">N</text></g>')
    out.append(f'<text x="{_n(W * 0.03)}" y="{_n(H + foot * 1.7)}" font-size="{_n(fs)}" fill="currentColor">{html.escape(title)}</text></svg>')
    return ''.join(out)
