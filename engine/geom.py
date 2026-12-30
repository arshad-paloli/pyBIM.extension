# -*- coding: utf-8 -*-
"""
geom.py - pure-python geometry helpers for the Detail Tracer engine.

No numpy / OpenCV / PyMuPDF imports here on purpose, so this module can be
unit-tested anywhere (see test_geom.py).

Conventions
-----------
* A "polyline" is a dict: {"p": [(x, y), ...], "w": 0|1|2, "d": 0|1, "closed": bool}
    w = line-weight class (0 thin, 1 medium, 2 wide)
    d = 1 when the source line was dashed
* A "segment" is a list: [x1, y1, x2, y2, w, d]
"""
import math

# ---------------------------------------------------------------------------
# basic helpers
# ---------------------------------------------------------------------------

def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def path_length(pts):
    total = 0.0
    for i in range(len(pts) - 1):
        total += dist(pts[i], pts[i + 1])
    return total


def classify_weight(width_mm, thin_max=0.35, medium_max=0.60):
    """Map a PAPER stroke width in mm to a weight class 0/1/2."""
    if width_mm < thin_max:
        return 0
    if width_mm < medium_max:
        return 1
    return 2


def luminance(rgb):
    """Relative luminance of an (r, g, b) tuple in 0..1. Gray (single value) ok."""
    if rgb is None:
        return 0.0
    if isinstance(rgb, (int, float)):
        return float(rgb)
    if len(rgb) == 1:
        return float(rgb[0])
    if len(rgb) >= 3:
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    return 0.0


# ---------------------------------------------------------------------------
# Ramer-Douglas-Peucker (iterative, so no recursion limit on long paths)
# ---------------------------------------------------------------------------

def rdp(pts, eps):
    n = len(pts)
    if n < 3 or eps <= 0:
        return list(pts)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        ax, ay = pts[i]
        bx, by = pts[j]
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        dmax, idx = -1.0, -1
        for k in range(i + 1, j):
            px, py = pts[k]
            if l2 == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / l2
                t = max(0.0, min(1.0, t))
                d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d > dmax:
                dmax, idx = d, k
        if dmax > eps:
            keep[idx] = True
            stack.append((i, idx))
            stack.append((idx, j))
    return [p for p, k in zip(pts, keep) if k]


# ---------------------------------------------------------------------------
# Bezier flattening
# ---------------------------------------------------------------------------

def flatten_cubic(p0, p1, p2, p3, tol=0.05):
    """Return points along a cubic Bezier, EXCLUDING p0, INCLUDING p3.
    tol = max allowed deviation (same units as the points)."""
    d1 = math.hypot(p0[0] - 2 * p1[0] + p2[0], p0[1] - 2 * p1[1] + p2[1])
    d2 = math.hypot(p1[0] - 2 * p2[0] + p3[0], p1[1] - 2 * p2[1] + p3[1])
    dd = max(d1, d2)
    n = int(math.ceil(math.sqrt(0.75 * dd / tol))) if dd > 0 else 1
    n = max(1, min(n, 64))
    out = []
    for i in range(1, n + 1):
        t = i / float(n)
        mt = 1.0 - t
        a = mt * mt * mt
        b = 3 * mt * mt * t
        c = 3 * mt * t * t
        d = t * t * t
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
                    a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return out


# ---------------------------------------------------------------------------
# Skeleton -> polylines
# ---------------------------------------------------------------------------

_RING = [(-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1)]


def _cheb(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def _neighbours(pix, p):
    r, c = p
    return [(r + dr, c + dc) for dr, dc in _RING if (r + dr, c + dc) in pix]


def _remove_redundant(pix):
    """Delete corner pixels whose two neighbours already touch each other.
    Connectivity is preserved; it just removes the 'staircase' pixels that
    would otherwise look like fake junctions."""
    for p in sorted(pix):
        if p not in pix:
            continue
        nb = _neighbours(pix, p)
        if len(nb) == 2 and _cheb(nb[0], nb[1]) == 1:
            pix.discard(p)


def _classify(pix):
    """pixel -> 'iso' | 'end' | 'junc' | 'path' (by neighbour crossing number)."""
    kind = {}
    for p in pix:
        r, c = p
        ring = [((r + dr, c + dc) in pix) for dr, dc in _RING]
        cnt = sum(ring)
        if cnt == 0:
            kind[p] = 'iso'
            continue
        cn = 0
        for i in range(8):
            if (not ring[i]) and ring[(i + 1) & 7]:
                cn += 1
        if cnt == 1:
            kind[p] = 'end'
        elif cn >= 3 or cnt >= 5:
            kind[p] = 'junc'
        else:
            kind[p] = 'path'
    return kind


def trace_skeleton(pixels):
    """Convert a 1-pixel-wide skeleton (iterable of (row, col)) into a list of
    paths. Each path is a list of (row, col) floats; closed loops repeat the
    first point at the end. Junction pixel clusters collapse to one centroid so
    that lines meeting at a junction share an exact end point."""
    pix = set(pixels)
    _remove_redundant(pix)
    kind = _classify(pix)

    # --- group junction pixels into clusters, remember their centroids -------
    cluster = {}
    centroids = []
    for p in sorted(pix):
        if kind[p] != 'junc' or p in cluster:
            continue
        cid = len(centroids)
        cluster[p] = cid
        stack, members = [p], []
        while stack:
            q = stack.pop()
            members.append(q)
            for nb in _neighbours(pix, q):
                if kind[nb] == 'junc' and nb not in cluster:
                    cluster[nb] = cid
                    stack.append(nb)
        centroids.append((sum(m[0] for m in members) / float(len(members)),
                          sum(m[1] for m in members) / float(len(members))))

    visited = set()
    paths = []

    def walk(origin, first):
        origin_cid = cluster.get(origin)
        pts = [centroids[origin_cid] if origin_cid is not None else origin]
        prev, cur = origin, first
        while True:
            if cur in cluster:                       # arrived at a junction
                pts.append(centroids[cluster[cur]])
                return pts
            visited.add(cur)
            pts.append(cur)
            if kind[cur] == 'end':
                return pts
            cands = []
            for q in _neighbours(pix, cur):
                if q == prev or q in visited:
                    continue
                if q in cluster and cluster[q] == origin_cid and len(pts) <= 2:
                    continue                         # same junction, not a real loop
                cands.append(q)
            if not cands:
                return pts
            # a junction next to us always wins, otherwise keep going straight
            cands.sort(key=lambda q: (0 if q in cluster else 1,
                                      1 if _cheb(q, prev) <= 1 else 0,
                                      1 if (q[0] != cur[0] and q[1] != cur[1]) else 0))
            prev, cur = cur, cands[0]

    # 1) start from end points, then from junctions
    for wanted in ('end', 'junc'):
        for p in sorted(pix):
            if kind[p] != wanted:
                continue
            if wanted == 'end' and p in visited:
                continue
            for nb in _neighbours(pix, p):
                if nb in visited:
                    continue
                if wanted == 'junc' and nb in cluster and cluster[nb] == cluster[p]:
                    continue
                if wanted == 'end' and nb == p:
                    continue
                path = walk(p, nb)
                if wanted == 'end':
                    visited.add(p)
                if len(path) >= 2:
                    paths.append(path)

    # 2) whatever is left are closed loops with no junctions
    for p in sorted(pix):
        if p in visited or kind[p] != 'path':
            continue
        nbs = [q for q in _neighbours(pix, p) if q not in visited]
        if not nbs:
            visited.add(p)
            continue
        visited.add(p)
        path = [p]
        prev, cur = p, nbs[0]
        while True:
            if cur == p:
                path.append(p)
                break
            visited.add(cur)
            path.append(cur)
            cands = [q for q in _neighbours(pix, cur)
                     if q != prev and (q not in visited or (q == p and len(path) > 2))]
            if not cands:
                break
            cands.sort(key=lambda q: (1 if _cheb(q, prev) <= 1 else 0,
                                      1 if (q[0] != cur[0] and q[1] != cur[1]) else 0))
            prev, cur = cur, cands[0]
        if len(path) >= 3:
            paths.append(path)
    return paths


# ---------------------------------------------------------------------------
# clean-up of polylines
# ---------------------------------------------------------------------------

def prune_short(polylines, min_len):
    return [pl for pl in polylines if path_length(pl['p']) >= min_len]


def snap_endpoints(polylines, tol):
    """Merge polyline end points that lie within `tol` of each other."""
    if tol <= 0:
        return
    cells = {}
    clusters = []        # each: [sumx, sumy, n, [(polyline, 0|-1), ...]]
    for pl in polylines:
        pts = pl['p']
        if len(pts) < 2:
            continue
        for which in (0, -1):
            x, y = pts[which]
            ix, iy = int(math.floor(x / tol)), int(math.floor(y / tol))
            found = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for cid in cells.get((ix + dx, iy + dy), ()):
                        cl = clusters[cid]
                        if math.hypot(cl[0] / cl[2] - x, cl[1] / cl[2] - y) <= tol:
                            found = cid
                            break
                    if found is not None:
                        break
                if found is not None:
                    break
            if found is None:
                found = len(clusters)
                clusters.append([0.0, 0.0, 0, []])
                cells.setdefault((ix, iy), []).append(found)
            cl = clusters[found]
            cl[0] += x
            cl[1] += y
            cl[2] += 1
            cl[3].append((pl, which))
    for cl in clusters:
        if cl[2] > 1:
            c = (cl[0] / cl[2], cl[1] / cl[2])
            for pl, which in cl[3]:
                pl['p'][which] = c


def ortho_snap(polylines, deg):
    """Make almost-horizontal / almost-vertical segments exactly so."""
    if deg <= 0:
        return
    tol = math.radians(deg)
    for pl in polylines:
        pts = pl['p']
        for i in range(len(pts) - 1):
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            if math.hypot(bx - ax, by - ay) == 0:
                continue
            ang = math.atan2(by - ay, bx - ax) % math.pi          # 0..pi
            if ang < tol or ang > math.pi - tol:                  # horizontal
                pts[i + 1] = (bx, ay)
            elif abs(ang - math.pi / 2) < tol:                    # vertical
                pts[i + 1] = (ax, by)
        if pl.get('closed') and len(pts) > 2:
            pts[-1] = pts[0]


def force_orthogonal(segs, tol_deg, cluster_tol, join_tol):
    """FINAL pass: every segment within tol_deg of vertical becomes EXACTLY vertical (both
    ends share one x), every near-horizontal one EXACTLY horizontal. Parallel ones closer
    than cluster_tol share a single coordinate, and ends that touch a vertical / horizontal
    line (within join_tol) are moved onto it so corners and T-joints stay closed.
    segs: [x1,y1,x2,y2,w,d].  Returns (new_segs, n_vertical, n_horizontal)."""
    import bisect
    tol = math.radians(max(tol_deg, 0.0))
    V, H = [], []
    for i, s in enumerate(segs):
        dx, dy = s[2] - s[0], s[3] - s[1]
        L = math.hypot(dx, dy)
        if L <= 0:
            continue
        ang = math.atan2(dy, dx) % math.pi
        if abs(ang - math.pi / 2) <= tol:
            V.append((i, (s[0] + s[2]) / 2.0, L))
        elif ang <= tol or ang >= math.pi - tol:
            H.append((i, (s[1] + s[3]) / 2.0, L))

    def cluster(items):
        """index -> shared coordinate (length-weighted mean of lines closer than cluster_tol)"""
        res, grp, gw, gs = {}, [], 0.0, 0.0
        for i, v, L in sorted(items, key=lambda t: t[1]):
            if grp and v - gs / gw > cluster_tol:
                for k in grp:
                    res[k] = gs / gw
                grp, gw, gs = [], 0.0, 0.0
            grp.append(i)
            gw += L
            gs += v * L
        for k in grp:
            res[k] = gs / gw
        return res

    xv, yh = cluster(V), cluster(H)
    out = [list(s) for s in segs]
    for i, x in xv.items():
        out[i][0] = out[i][2] = x
    for i, y in yh.items():
        out[i][1] = out[i][3] = y

    vlist = sorted((o[0], min(o[1], o[3]), max(o[1], o[3])) for k, o in enumerate(out) if k in xv)
    hlist = sorted((o[1], min(o[0], o[2]), max(o[0], o[2])) for k, o in enumerate(out) if k in yh)
    vkeys, hkeys = [t[0] for t in vlist], [t[0] for t in hlist]

    def near(lst, keys, c, along):
        a = bisect.bisect_left(keys, c - join_tol)
        b = bisect.bisect_right(keys, c + join_tol)
        best = None
        for k in range(a, b):
            v, l0, l1 = lst[k]
            if l0 - join_tol <= along <= l1 + join_tol:
                d = abs(v - c)
                if best is None or d < best[0]:
                    best = (d, v)
        return None if best is None else best[1]

    for i, o in enumerate(out):
        for e in (0, 2):
            px, py = o[e], o[e + 1]
            if i not in xv:                      # x may move onto a vertical line
                nx = near(vlist, vkeys, px, py)
                if nx is not None:
                    o[e] = nx
            if i not in yh:                      # y may move onto a horizontal line
                ny = near(hlist, hkeys, py, px)
                if ny is not None:
                    o[e + 1] = ny
    return out, len(xv), len(yh)


def explode(polylines):
    segs = []
    for pl in polylines:
        pts = pl['p']
        w, d = pl.get('w', 0), pl.get('d', 0)
        for i in range(len(pts) - 1):
            segs.append([pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], w, d])
        if pl.get('closed') and len(pts) > 2 and dist(pts[0], pts[-1]) > 1e-9:
            segs.append([pts[-1][0], pts[-1][1], pts[0][0], pts[0][1], w, d])
    return segs


def dedupe(segs, tol=0.01, min_len=0.0):
    """Drop zero-length and duplicate (either direction) segments.
    When duplicates differ in weight the heavier one wins."""
    seen, out = {}, []
    for s in segs:
        if math.hypot(s[2] - s[0], s[3] - s[1]) < max(min_len, 1e-9):
            continue
        a = (int(round(s[0] / tol)), int(round(s[1] / tol)))
        b = (int(round(s[2] / tol)), int(round(s[3] / tol)))
        key = (a, b) if a <= b else (b, a)
        if key in seen:
            o = out[seen[key]]
            o[4] = max(o[4], s[4])
            continue
        seen[key] = len(out)
        out.append(list(s))
    return out


# ---------------------------------------------------------------------------
# bridge gaps between collinear segments  (+ dashed-line detection)
# ---------------------------------------------------------------------------

def merge_collinear(segs, ang_tol_deg=3.0, off_tol=0.5, gap_tol=1.5,
                    detect_dash=False, dash_min_gap=0.4):
    """Join segments that lie on the same line (within ang_tol_deg and off_tol)
    and are separated by gaps <= gap_tol, into single long segments.

    When detect_dash is on and a merged line was clearly made of several
    dashes (>=3 pieces, >=2 real gaps, gaps >= 15% of the length) it is flagged
    as dashed (d = 1) instead of being drawn as one continuous line."""
    if not segs:
        return []
    ang_tol = math.radians(ang_tol_deg)
    pivot = math.radians(-17.0)          # arbitrary cut so H / V lines never straddle the wrap
    items = []
    for s in segs:
        L = math.hypot(s[2] - s[0], s[3] - s[1])
        if L <= 0:
            continue
        th = math.atan2(s[3] - s[1], s[2] - s[0]) % math.pi
        if th >= pivot + math.pi:
            th -= math.pi
        items.append((th, s, L))
    items.sort(key=lambda t: t[0])

    out = []
    i = 0
    n = len(items)
    while i < n:
        j = i
        while j < n and items[j][0] - items[i][0] <= ang_tol:
            j += 1
        cluster = items[i:j]
        i = j
        tot = sum(c[2] for c in cluster)
        th_m = sum(c[0] * c[2] for c in cluster) / tot
        ux, uy = math.cos(th_m), math.sin(th_m)          # along the line
        nx, ny = -uy, ux                                  # across the line
        rows = []
        for th, s, L in cluster:
            t1 = s[0] * ux + s[1] * uy
            t2 = s[2] * ux + s[3] * uy
            rho = ((s[0] + s[2]) * 0.5) * nx + ((s[1] + s[3]) * 0.5) * ny
            rows.append((rho, min(t1, t2), max(t1, t2), L, s))
        rows.sort(key=lambda r: r[0])
        a = 0
        while a < len(rows):
            b = a
            while b < len(rows) and rows[b][0] - rows[a][0] <= off_tol:
                b += 1
            group = sorted(rows[a:b], key=lambda r: r[1])
            a = b
            # sweep along the line and chain pieces whose gap is small enough
            chain = [group[0]]
            for r in group[1:] + [None]:
                if r is not None and r[1] - max(c[2] for c in chain) <= gap_tol:
                    chain.append(r)
                    continue
                out.append(_finish_chain(chain, ux, uy, nx, ny, detect_dash, dash_min_gap))
                if r is not None:
                    chain = [r]
    return out


def _finish_chain(chain, ux, uy, nx, ny, detect_dash, dash_min_gap):
    if len(chain) == 1:
        s = chain[0][4]
        return [s[0], s[1], s[2], s[3], s[4], s[5]]
    tmin = min(c[1] for c in chain)
    tmax = max(c[2] for c in chain)
    wsum = sum(c[3] for c in chain)
    rho = sum(c[0] * c[3] for c in chain) / wsum
    weight = max(c[4][4] for c in chain)
    dashed = 1 if any(c[4][5] for c in chain) else 0
    if detect_dash and not dashed and len(chain) >= 3:
        spans = sorted((c[1], c[2]) for c in chain)
        gaps, pieces = [], []
        reach, start = spans[0][1], spans[0][0]
        for lo, hi in spans[1:]:
            if lo - reach >= dash_min_gap:
                gaps.append(lo - reach)
                pieces.append(reach - start)
                start = lo
            reach = max(reach, hi)
        pieces.append(reach - start)
        # a real dashed line is REGULAR: similar dashes, similar gaps. A solid line that
        # merely had a few gaps bridged (junctions, notches) is not regular.
        if len(gaps) >= 2 and sum(gaps) >= 0.15 * (tmax - tmin):
            def _cv(v):
                m = sum(v) / float(len(v))
                return (math.sqrt(sum((x - m) ** 2 for x in v) / len(v)) / m) if m > 1e-9 else 9.0
            mg = sum(gaps) / float(len(gaps))
            mp = sum(pieces) / float(len(pieces))
            if _cv(gaps) <= 0.6 and _cv(pieces) <= 0.7 and 0.15 <= mg / max(mp, 1e-9) <= 3.0:
                dashed = 1
    return [tmin * ux + rho * nx, tmin * uy + rho * ny,
            tmax * ux + rho * nx, tmax * uy + rho * ny, weight, dashed]


def drop_texture(polylines, cell=4.0, short_len=2.5, max_count=10):
    """Remove dense clusters of short polylines (insulation grids, stipple,
    hatch noise). A grid cell holding more than `max_count` short polylines is
    texture; its short polylines are dropped (long ones always survive).
    Works in place on the list and returns it."""
    counts = {}
    keyed = []
    for pl in polylines:
        pts = pl['p']
        L = path_length(pts)
        mx = sum(p[0] for p in pts) / len(pts)
        my = sum(p[1] for p in pts) / len(pts)
        key = (int(math.floor(mx / cell)), int(math.floor(my / cell)))
        keyed.append((pl, key, L))
        if L < short_len:
            counts[key] = counts.get(key, 0) + 1
    polylines[:] = [pl for pl, key, L in keyed
                    if L >= short_len or counts.get(key, 0) <= max_count]
    return polylines


def remove_isolated(segs, max_len, touch_tol):
    """Drop short segments that touch nothing else (stray lettering / JPEG specks).
    A segment survives if it is longer than max_len or if either end lies within
    touch_tol of another segment's end or body. segs: [x1,y1,x2,y2,w,d]."""
    cell = max(touch_tol * 2.0, 1e-6)
    grid = {}
    for i, s in enumerate(segs):
        for (x, y) in ((s[0], s[1]), (s[2], s[3])):
            grid.setdefault((int(math.floor(x / cell)), int(math.floor(y / cell))), []).append(i)

    def near_other(i, x, y):
        cx, cy = int(math.floor(x / cell)), int(math.floor(y / cell))
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for j in grid.get((gx, gy), ()):
                    if j == i:
                        continue
                    t = segs[j]
                    for (px, py) in ((t[0], t[1]), (t[2], t[3])):
                        if math.hypot(px - x, py - y) <= touch_tol:
                            return True
        return False

    def on_body(i, x, y):          # end resting on the middle of a longer line (T junction)
        for j, t in enumerate(segs):
            if j == i:
                continue
            dx, dy = t[2] - t[0], t[3] - t[1]
            L2 = dx * dx + dy * dy
            if L2 < 1e-12:
                continue
            u = ((x - t[0]) * dx + (y - t[1]) * dy) / L2
            if u < 0.0 or u > 1.0:
                continue
            if math.hypot(t[0] + u * dx - x, t[1] + u * dy - y) <= touch_tol and math.sqrt(L2) > max_len:
                return True
        return False

    out = []
    for i, s in enumerate(segs):
        L = math.hypot(s[2] - s[0], s[3] - s[1])
        if L > max_len:
            out.append(s)
            continue
        ends = ((s[0], s[1]), (s[2], s[3]))
        if any(near_other(i, x, y) for x, y in ends) or any(on_body(i, x, y) for x, y in ends):
            out.append(s)
    return out


# ---------------------------------------------------------------------------
# circular-arc recognition (raster tracing)
# ---------------------------------------------------------------------------
# A skeleton path is a dense chain of pixels. Straight runs are handled by rdp();
# curved runs are recognised here and returned as TRUE arcs so Revit gets real
# curves instead of faceted zig-zags.

def fit_circle(pts):
    """Least-squares (Kasa) circle through [(x, y), ...].
    Returns (cx, cy, r) or None when the points are (nearly) collinear."""
    n = len(pts)
    if n < 3:
        return None
    mx = sum(p[0] for p in pts) / float(n)
    my = sum(p[1] for p in pts) / float(n)
    sxx = syy = sxy = sxz = syz = sz = 0.0
    for x, y in pts:
        u, v = x - mx, y - my
        z = u * u + v * v
        sxx += u * u
        syy += v * v
        sxy += u * v
        sxz += u * z
        syz += v * z
        sz += z
    det = sxx * syy - sxy * sxy
    if abs(det) < 1e-9 * max(1.0, sxx * syy):
        return None
    d = (-sxz * syy + syz * sxy) / det
    e = (-syz * sxx + sxz * sxy) / det
    f = -sz / n
    cu, cv = -d / 2.0, -e / 2.0
    r2 = cu * cu + cv * cv - f
    if r2 <= 0:
        return None
    return (mx + cu, my + cv, math.sqrt(r2))


def _arc_window(pts, i, j, tol, rmin, rmax):
    """Does pts[i..j] lie on ONE circular arc? -> (cx, cy, r, sweep_rad) or None."""
    sub = pts[i:j + 1]
    c = fit_circle(sub)
    if c is None:
        return None
    cx, cy, r = c
    if r < rmin or r > rmax:
        return None
    for x, y in sub:
        if abs(math.hypot(x - cx, y - cy) - r) > tol:
            return None
    # the path must wind steadily round the centre (no back-and-forth)
    ang = [math.atan2(y - cy, x - cx) for x, y in sub]
    total, pos, neg = 0.0, 0, 0
    for k in range(1, len(ang)):
        d = ang[k] - ang[k - 1]
        while d > math.pi:
            d -= 2 * math.pi
        while d < -math.pi:
            d += 2 * math.pi
        total += d
        if d > 1e-9:
            pos += 1
        elif d < -1e-9:
            neg += 1
    if min(pos, neg) > 0.06 * (pos + neg):
        return None
    return (cx, cy, r, total)



def _is_real_arc(pts, i, j, circle, tol):
    """A curve must bulge clearly more than the tracing noise, otherwise it is a wobbly
    straight line (or a corner) that only happens to fit a small circle."""
    cx, cy, r, sweep = circle
    sag = r * (1.0 - math.cos(min(abs(sweep), math.pi) / 2.0))
    length = r * abs(sweep)
    return sag >= 3.0 * tol and length >= 10.0 * tol

def segment_arcs(pts, tol, min_sweep_deg=22.0, rmin=2.0, rmax=1e7, min_pts=12, step=3):
    """Split ONE dense path into straight-ish runs and circular arcs.

    pts  : [(x, y), ...] ordered, 1 px apart (a skeleton path)
    tol  : max distance (same units as pts) an arc point may be from its circle
    Returns a list of pieces, in path order:
        ('line', i, j)                    pts[i..j] stays a polyline (simplify it with rdp)
        ('arc',  i, j, (cx, cy, r, sweep))  pts[i..j] is one arc (sweep in radians, signed)
    Pieces share their end indices, so they join exactly."""
    n = len(pts)
    pieces = []
    rmin = max(rmin, 6.0 * tol)          # smaller 'arcs' are corners / noise, not curves
    if n < min_pts + 1:
        return [('line', 0, n - 1)]
    min_sweep = math.radians(min_sweep_deg)
    line_start = 0
    i = 0
    while i + min_pts <= n - 1:
        w = _arc_window(pts, i, i + min_pts, tol, rmin, rmax)
        if w is None:
            i += step
            continue
        # grow the arc as far as it stays on the circle: double, then bisect
        lo = i + min_pts                    # known good end
        hi = None
        k = 1
        while True:
            cand = min(n - 1, lo + k * step * 2)
            if cand <= lo:
                break
            if _arc_window(pts, i, cand, tol, rmin, rmax) is not None:
                lo = cand
                k *= 2
                if lo >= n - 1:
                    break
            else:
                hi = cand
                break
        if hi is not None:
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if _arc_window(pts, i, mid, tol, rmin, rmax) is not None:
                    lo = mid
                else:
                    hi = mid
        j = lo
        # and back up the start while it still fits (greedy scan may have skipped a few pixels)
        s = i
        while s - 1 >= line_start and _arc_window(pts, s - 1, j, tol, rmin, rmax) is not None:
            s -= 1
        w = _arc_window(pts, s, j, tol, rmin, rmax)
        if w is not None and abs(w[3]) >= min_sweep and _is_real_arc(pts, s, j, w, tol):
            if s > line_start:
                pieces.append(('line', line_start, s))
            pieces.append(('arc', s, j, w))
            line_start = j
            i = j
        else:
            i += step
    if line_start < n - 1:
        pieces.append(('line', line_start, n - 1))
    return pieces


def arc_three_points(p0, p1, circle):
    """(start, mid, end) for Revit's Arc.Create. p0 / p1 are the path's real end points
    (so the arc joins its neighbours exactly); the mid point is taken ON the fitted
    circle half-way (by angle) between them, following the arc's own direction."""
    cx, cy, r, sweep = circle
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    am = a0 + sweep / 2.0
    mid = (cx + r * math.cos(am), cy + r * math.sin(am))
    return p0, mid, p1


def split_big_arc(p0, p1, circle, max_sweep_deg=300.0):
    """An arc of nearly a full circle cannot be made from 3 points. Cut it in two.
    Returns a list of (start, mid, end)."""
    cx, cy, r, sweep = circle
    if abs(sweep) <= math.radians(max_sweep_deg):
        return [arc_three_points(p0, p1, circle)]
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    amid = a0 + sweep / 2.0
    pm = (cx + r * math.cos(amid), cy + r * math.sin(amid))
    h = sweep / 2.0
    return [arc_three_points(p0, pm, (cx, cy, r, h)), arc_three_points(pm, p1, (cx, cy, r, h))]
