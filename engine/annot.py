# -*- coding: utf-8 -*-
"""
Recognise DRAWING ANNOTATIONS in exact vector geometry (vector PDFs):

  * dimensions  - a dimension line with tick marks and a number that equals the measured
                  distance  ->  one Revit dimension string (references = the tick positions)
  * hatches     - groups of evenly spaced parallel lines ->  one filled region with a
                  drafting hatch pattern

Everything works on paper-mm polylines {'p': [(x, y), ...], 'w': weight, 'd': dashed} and
returns the cleaned polylines, so the pieces that were converted are NOT drawn twice.
"""
import math
import re

import geom

NUM = re.compile(r'^\d{1,6}(\.\d+)?$')


def _segments(polylines):
    out = []
    for pi, pl in enumerate(polylines):
        p = pl['p']
        for i in range(len(p) - 1):
            out.append((p[i][0], p[i][1], p[i + 1][0], p[i + 1][1], pi))
    return out


def _median(v):
    v = sorted(v)
    n = len(v)
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


# ---------------------------------------------------------------------------
# dimensions
# ---------------------------------------------------------------------------

_STD_SCALES = (1, 2, 5, 10, 20, 25, 50, 75, 100, 125, 150, 200, 250, 500, 1000)


def _pick_scale(ratios):
    """The drawing scale most numbers agree on (value / measured paper length).
    Ties are broken towards a standard drawing scale, so one wrong number cannot hijack it."""
    best = None
    for r in ratios:
        sup = [x for x in ratios if abs(x / r - 1.0) <= 0.03]
        near_std = min(abs(r / s - 1.0) for s in _STD_SCALES)
        key = (len(sup), -near_std)
        if best is None or key > best[0]:
            best = (key, _median(sup))
    return best[1]


def find_dimensions(polylines, texts):
    """Returns (chains, polylines_without_dimension_graphics, texts_without_numbers, stats).

    chain = {'axis': 'h'|'v', 'c': coordinate of the dimension line (y for 'h', x for 'v'),
             'ts': [positions of the references along the line, ascending],
             'values': [numbers as written], 'texts': [text records for the fallback],
             'gfx': [[x1,y1,x2,y2,w,d], ...] original dimension graphics (fallback)}"""
    segs = _segments(polylines)
    simple = [len(pl['p']) == 2 for pl in polylines]
    cands = []

    for axis in ('h', 'v'):
        swap = axis == 'v'
        lines, ticks, perps = [], [], []
        for k, s in enumerate(segs):
            if not simple[s[4]]:
                continue
            a, b, c, d = (s[0], s[1], s[2], s[3]) if not swap else (s[1], s[0], s[3], s[2])
            L = math.hypot(c - a, d - b)
            if L < 0.3:
                continue
            ang = math.degrees(math.atan2(d - b, c - a)) % 180.0
            if (ang <= 0.6 or ang >= 179.4) and L >= 1.0:
                lines.append((k, min(a, c), max(a, c), (b + d) / 2.0))
            elif 89.4 <= ang <= 90.6:
                perps.append((k, (a + c) / 2.0, min(b, d), max(b, d), L))
            elif 0.8 <= L <= 7.0 and (25.0 <= ang <= 65.0 or 115.0 <= ang <= 155.0):
                ticks.append((k, a, b, c, d))               # a tick may be one stroke or two halves

        for ti, t in enumerate(texts):
            if not NUM.match(t['t']) or bool(t.get('vert')) != swap:
                continue
            cx, cy = (t['cx'], t['cy']) if not swap else (t['cy'], t['cx'])
            near = sorted([l for l in lines if abs(l[3] - cy) <= 4.5 and l[1] - 0.5 <= cx <= l[2] + 0.5],
                          key=lambda l: l[3])
            options = []                                        # EVERY dimension line near the text
            i = 0
            while i < len(near):                                # group by coordinate
                j = i
                while j < len(near) and abs(near[j][3] - near[i][3]) <= 0.25:
                    j += 1
                grp = sorted(near[i:j], key=lambda l: l[1])
                i = j
                lo, hi, mem = grp[0][1], grp[0][2], [grp[0][0]]
                spans = []
                for l in grp[1:]:                               # union of touching pieces
                    if l[1] <= hi + 0.35:
                        hi = max(hi, l[2])
                        mem.append(l[0])
                    else:
                        spans.append((lo, hi, mem))
                        lo, hi, mem = l[1], l[2], [l[0]]
                spans.append((lo, hi, mem))
                p0 = sum(l[3] for l in grp) / len(grp)
                for lo, hi, mem in spans:
                    if lo - 0.3 <= cx <= hi + 0.3 and hi - lo >= 3.0:
                        options.append((p0, lo, hi, mem))
            for (p0, lo, hi, mem) in options:
                tk = []
                for (k, ta, tb, tc, td) in ticks:
                    if abs(tb - p0) <= 0.35:                    # a half-tick ends ON the line
                        tx = ta
                    elif abs(td - p0) <= 0.35:
                        tx = tc
                    elif abs((tb + td) / 2.0 - p0) <= 0.35:     # a full tick crosses the line
                        tx = (ta + tc) / 2.0
                    else:
                        continue
                    if lo - 1.5 <= tx <= hi + 1.5:
                        tk.append((tx, k))
                tk.sort()
                left = [x for x in tk if x[0] <= cx - 0.2]
                right = [x for x in tk if x[0] >= cx + 0.2]
                if not left or not right:
                    continue
                tl, tr = left[-1][0], right[0][0]
                if tr - tl < 0.5:
                    continue
                cands.append({'ti': ti, 'axis': axis, 'p': p0, 'lo': lo, 'hi': hi, 'mem': mem,
                              'tl': tl, 'tr': tr, 'ticks': tk, 'value': float(texts[ti]['t']),
                              'perps': perps, 'dist': abs(p0 - cy)})

    stats = {'dim_candidates': len(cands)}
    if not cands:
        return [], polylines, texts, stats
    ratios = [c['value'] / (c['tr'] - c['tl']) for c in cands]
    r0 = _pick_scale(ratios)
    best_for = {}                                   # per number: the line whose spacing fits the scale best
    for c, r in zip(cands, ratios):
        dev = abs(r / r0 - 1.0)
        if dev <= 0.02 + 0.6 / max(c['value'], 1.0):
            cur = best_for.get(c['ti'])
            if cur is None or (dev, c['dist']) < (cur[0], cur[1]['dist']):
                best_for[c['ti']] = (dev, c)
    good = [v[1] for v in best_for.values()]
    stats['dim_scale'] = round(r0, 3)
    s_std = min(_STD_SCALES, key=lambda v: abs(r0 / v - 1.0))
    s_use = s_std if abs(r0 / s_std - 1.0) <= 0.01 else r0
    if not good:
        return [], polylines, texts, stats

    groups = {}
    for c in good:
        groups.setdefault((c['axis'], round(c['p'], 1)), []).append(c)

    flagged, used_text, chains = set(), set(), []
    for (axis, _p), cs in groups.items():
        swap = axis == 'v'
        ts = sorted(set([round(c['tl'], 3) for c in cs] + [round(c['tr'], 3) for c in cs]))
        merged = []
        for t in ts:                                            # one reference per tick position
            if merged and t - merged[-1] < 0.25:
                continue
            merged.append(t)
        p0 = sum(c['p'] for c in cs) / len(cs)
        gks = set()
        for c in cs:
            gks.update(c['mem'])
            for (tx, k) in c['ticks']:
                if any(abs(tx - t) <= 0.3 for t in merged):
                    gks.add(k)
        lo, hi = min(c['lo'] for c in cs), max(c['hi'] for c in cs)
        for (k, px, b0, b1, L) in cs[0]['perps']:               # extension lines at the references
            if L <= 60.0 and any(abs(px - t) <= 0.4 for t in merged) and b0 - 0.6 <= p0 <= b1 + 0.6:
                gks.add(k)
        gfx = []
        for k in sorted(gks):
            s = segs[k]
            pl = polylines[s[4]]
            gfx.append([s[0], s[1], s[2], s[3], pl.get('w', 0), pl.get('d', 0)])
            flagged.add(s[4])
        ttxt = []
        for c in cs:
            used_text.add(c['ti'])
            t = texts[c['ti']]
            ttxt.append({'x': t['x'], 'y': t['y'], 't': t['t'], 'h': t['h'],
                         'font': t.get('font', ''), 'bold': bool(t.get('bold'))})
        # place the references so every span equals its NUMBER at the sheet's scale: the PDF
        # geometry is rounded (e.g. 394 vs 395), the written numbers are the design values
        pos = list(merged)
        links = sorted((min(range(len(merged)), key=lambda i: abs(merged[i] - c['tl'])),
                        min(range(len(merged)), key=lambda i: abs(merged[i] - c['tr'])),
                        c['value'] / s_use) for c in cs)
        anchored = set([links[0][0]])
        for _ in range(len(links) + 1):
            for il, ir, span in links:
                if il in anchored and ir not in anchored:
                    pos[ir] = pos[il] + span
                    anchored.add(ir)
                elif ir in anchored and il not in anchored:
                    pos[il] = pos[ir] - span
                    anchored.add(il)
        chains.append({'axis': axis, 'c': p0, 'ts': pos, 'values': [c['value'] for c in cs],
                       'texts': ttxt, 'gfx': gfx})

    new_pl = [pl for i, pl in enumerate(polylines) if i not in flagged]
    new_tx = [t for i, t in enumerate(texts) if i not in used_text]
    stats.update({'dim_chains': len(chains), 'dim_values': len(good)})
    return chains, new_pl, new_tx, stats


# ---------------------------------------------------------------------------
# hatches
# ---------------------------------------------------------------------------

def _snap_polygon(poly, tol_deg=3.0):
    """Make nearly vertical / horizontal polygon edges exact."""
    n = len(poly)
    if n < 3:
        return poly
    P = [list(p) for p in poly]
    kinds = []
    for i in range(n):
        a, b = P[i], P[(i + 1) % n]
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0
        if abs(ang - 90.0) <= tol_deg:
            kinds.append('v')
        elif ang <= tol_deg or ang >= 180.0 - tol_deg:
            kinds.append('h')
        else:
            kinds.append(None)
    xs, ys = {}, {}
    for i, k in enumerate(kinds):
        a, b = i, (i + 1) % n
        if k == 'v':
            m = (P[a][0] + P[b][0]) / 2.0
            xs.setdefault(a, m)
            xs.setdefault(b, m)
        elif k == 'h':
            m = (P[a][1] + P[b][1]) / 2.0
            ys.setdefault(a, m)
            ys.setdefault(b, m)
    for i in range(n):
        if i in xs:
            P[i][0] = xs[i]
        if i in ys:
            P[i][1] = ys[i]
    out = []
    for p in P:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 1e-6:
            out.append((p[0], p[1]))
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= 1e-6:
        out.pop()
    return out


def _cluster_regions(members, spacing):
    """Outline of a hatch cluster -> list of (outer_polygon, [hole polygons]) in paper mm."""
    import numpy as np
    import cv2
    xs = [v for s in members for v in (s[0], s[2])]
    ys = [v for s in members for v in (s[1], s[3])]
    pad = spacing * 2.0
    x0, y0 = min(xs) - pad, min(ys) - pad
    W, H = max(xs) + pad - x0, max(ys) + pad - y0
    px = max(0.03, min(spacing / 10.0, max(W, H) / 3500.0))
    iw, ih = int(W / px) + 2, int(H / px) + 2
    mask = np.zeros((ih, iw), np.uint8)
    t = max(3, int(round(spacing * 1.4 / px)))
    for (a, b, c, d) in members:
        cv2.line(mask, (int(round((a - x0) / px)), int(round((b - y0) / px))),
                 (int(round((c - x0) / px)), int(round((d - y0) / px))), 255, t)
    er = max(1, int(round(t * 0.5 * 0.85)))
    mask = cv2.erode(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * er + 1, 2 * er + 1)))
    found = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    contours, hier = found[-2], found[-1]
    if hier is None:
        return []
    eps = max(0.35 / px, 1.5)                 # ~0.35 mm: smooth ragged hatch ends, keep wall corners
    polys = {}
    for i, cnt in enumerate(contours):
        if cv2.contourArea(cnt) * px * px < spacing * spacing * 2.0:
            continue
        ap = cv2.approxPolyDP(cnt, eps, True).reshape(-1, 2)
        if len(ap) < 3:
            continue
        polys[i] = _snap_polygon([(x0 + float(c) * px, y0 + float(r) * px) for c, r in ap])
    out = []
    for i, poly in polys.items():
        if hier[0][i][3] != -1 or len(poly) < 3:               # holes are attached to their outer
            continue
        holes = [polys[j] for j in polys if hier[0][j][3] == i and len(polys[j]) >= 3]
        out.append((poly, holes))
    return out


def find_hatches(polylines, min_count=6):
    """Returns (regions, polylines_without_hatch_lines, stats).
    region = {'p': outer, 'holes': [...], 'hatch': {'angle': deg (0..180, Y up), 'spacing': mm}}"""
    segs = _segments(polylines)
    cand = []
    for k, s in enumerate(segs):
        if len(polylines[s[4]]['p']) != 2:
            continue
        L = math.hypot(s[2] - s[0], s[3] - s[1])
        if 0.3 <= L <= 40.0:
            ang = math.degrees(math.atan2(s[3] - s[1], s[2] - s[0])) % 180.0
            cand.append((k, ang, (s[0] + s[2]) / 2.0, (s[1] + s[3]) / 2.0, L))
    stats = {'hatch_candidates': len(cand)}
    if len(cand) < min_count:
        return [], polylines, stats

    parent = list(range(len(cand)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    cell = 6.0
    grid = {}
    for i, c in enumerate(cand):
        grid.setdefault((int(c[2] // cell), int(c[3] // cell)), []).append(i)
    for i, (k, ang, mx, my, L) in enumerate(cand):
        s = segs[k]
        ux, uy = math.cos(math.radians(ang)), math.sin(math.radians(ang))
        for gx in (int(mx // cell) - 1, int(mx // cell), int(mx // cell) + 1):
            for gy in (int(my // cell) - 1, int(my // cell), int(my // cell) + 1):
                for j in grid.get((gx, gy), ()):
                    if j <= i:
                        continue
                    k2, ang2, mx2, my2, L2 = cand[j]
                    da = abs(ang - ang2)
                    if min(da, 180.0 - da) > 2.0:
                        continue
                    dx, dy = mx2 - mx, my2 - my
                    if abs(-dx * uy + dy * ux) > 4.5:                  # across the lines
                        continue
                    if abs(dx * ux + dy * uy) > 0.5 * (L + L2) + 1.0:  # along the lines
                        continue
                    parent[find(i)] = find(j)

    clusters = {}
    for i in range(len(cand)):
        clusters.setdefault(find(i), []).append(i)

    regions, flagged = [], set()
    for idxs in clusters.values():
        if len(idxs) < min_count:
            continue
        angs = [cand[i][1] for i in idxs]
        a0 = _median(angs)
        idxs = [i for i in idxs if min(abs(cand[i][1] - a0), 180.0 - abs(cand[i][1] - a0)) <= 3.0]
        if len(idxs) < min_count:
            continue
        axis_aligned = min(a0, 180.0 - a0) <= 3.0 or abs(a0 - 90.0) <= 3.0
        if axis_aligned and (len(idxs) < 30 or _median([cand[i][4] for i in idxs]) > 12.0):
            continue          # parallel leaders / grid lines are not hatching: only DENSE short ones count
        n_x, n_y = -math.sin(math.radians(a0)), math.cos(math.radians(a0))
        rho = sorted(cand[i][2] * n_x + cand[i][3] * n_y for i in idxs)
        diffs = [rho[i + 1] - rho[i] for i in range(len(rho) - 1) if rho[i + 1] - rho[i] > 0.05]
        if len(diffs) < min_count // 2:
            continue
        sp = _median(diffs)
        if not (0.1 <= sp <= 4.5):
            continue
        dense = len(idxs) >= 12                      # many pieces of ONE (slanted) angle = a hatch fill
        if not dense and sum(1 for d in diffs if 0.7 * sp <= d <= 1.3 * sp) < 0.6 * len(diffs):
            continue
        sd = sorted(diffs)
        sp = max(sp, sd[int(0.85 * (len(sd) - 1))])  # close the larger gaps between lines too
        members = [(segs[cand[i][0]][0], segs[cand[i][0]][1], segs[cand[i][0]][2], segs[cand[i][0]][3])
                   for i in idxs]
        outl = _cluster_regions(members, sp)
        if not outl:
            continue
        for poly, holes in outl:
            regions.append({'p': poly, 'holes': holes,
                            'hatch': {'angle': round(a0, 1), 'spacing': round(sp, 3)}})
        for i in idxs:
            flagged.add(segs[cand[i][0]][4])
    new_pl = [pl for i, pl in enumerate(polylines) if i not in flagged]
    stats.update({'hatch_regions': len(regions), 'hatch_lines_removed': len(flagged)})
    return regions, new_pl, stats
