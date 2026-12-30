# -*- coding: utf-8 -*-
"""
trace_engine.py - CPython engine for the Detail Tracer pyRevit extension.

Turns a PDF page / image / sketch into clean line work and writes it as JSON
that the pyRevit side draws as Revit detail lines.

    trace_engine.py selfcheck --out result.json
    trace_engine.py pick  --input F [--page N] [--dpi D] --out result.json
    trace_engine.py trace --input F [--page N] [--dpi D] [--source-scale S] ... --out result.json

All geometry in the output JSON is in MILLIMETRES, Y-up, origin at the lower
left of the source page/image, already multiplied by --source-scale
(drawn size = paper size x source scale).

Dependencies (installed by setup_engine.bat):
    numpy, opencv-contrib-python, pymupdf
"""
import argparse
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geom  # noqa: E402
import annot  # noqa: E402

PT_TO_MM = 25.4 / 72.0


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def _write_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f)


def _import_fitz():
    try:
        import pymupdf as fitz            # PyMuPDF >= 1.24.3
    except ImportError:
        import fitz                       # older PyMuPDF
    return fitz


def _is_pdf(path):
    return os.path.splitext(path)[1].lower() == '.pdf'


def _to_gray(img):
    import numpy as np
    import cv2
    if img.dtype != np.uint8:                         # 16-bit etc.
        img = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    if img.ndim == 2:
        return img
    if img.shape[2] == 4:                             # drop alpha, composite on white
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        rgb = img[:, :, :3].astype(np.float32) * alpha + 255.0 * (1.0 - alpha)
        img = rgb.astype(np.uint8)
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def load_gray(path, page, dpi):
    """Return a uint8 grayscale image. PDFs are rendered at `dpi`."""
    import numpy as np
    import cv2
    if _is_pdf(path):
        fitz = _import_fitz()
        doc = fitz.open(path)
        pg = doc[page - 1]
        k = dpi / 72.0
        pix = pg.get_pixmap(matrix=fitz.Matrix(k, k), colorspace=fitz.csGRAY, alpha=False)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    data = np.fromfile(path, dtype=np.uint8)          # unicode-safe on Windows
    img = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise RuntimeError('Cannot read image: %s' % path)
    return _to_gray(img)


def save_png(gray, path):
    import cv2
    ok, buf = cv2.imencode('.png', gray)
    if ok:
        buf.tofile(path)


# ---------------------------------------------------------------------------
# commands: selfcheck / pick
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# picture preparation: photo clean-up and area (crop)
# ---------------------------------------------------------------------------

def parse_crop(text):
    """'x0,y0,x1,y1' (fractions of the picture, origin top-left) -> tuple or None."""
    if not text:
        return None
    try:
        x0, y0, x1, y1 = [float(v) for v in str(text).split(',')]
    except Exception:
        return None
    x0, x1 = sorted((min(max(x0, 0.0), 1.0), min(max(x1, 0.0), 1.0)))
    y0, y1 = sorted((min(max(y0, 0.0), 1.0), min(max(y1, 0.0), 1.0)))
    if x1 - x0 < 0.01 or y1 - y0 < 0.01:
        return None
    return (x0, y0, x1, y1)


def apply_crop_gray(gray, crop):
    """Cut the selected area out of a picture."""
    if not crop:
        return gray
    h, w = gray.shape
    x0, x1 = int(round(crop[0] * w)), int(round(crop[2] * w))
    y0, y1 = int(round(crop[1] * h)), int(round(crop[3] * h))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return gray
    return gray[y0:y1, x0:x1].copy()


def _order_quad(pts):
    import numpy as np
    pts = np.array(pts, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], np.float32)


def _page_aspect(q, w, h):
    """Width / height of the real rectangle seen as the ordered quad q (tl, tr, br, bl) in a w x h photo.

    The quad alone cannot give the proportions of the sheet: they depend on the camera.
    * When both pairs of edges visibly converge, the focal length follows from the quad itself
      (Zhang & He 2007: square pixels, optical centre in the middle of the photo).
    * Otherwise a typical phone-camera focal length (0.8 x the long side) is assumed.
    With the focal length f, the sheet's homography H = K [r1 r2 t] gives  w / h = |K^-1 h1| / |K^-1 h2|."""
    import numpy as np
    import cv2
    try:
        cx, cy = w / 2.0, h / 2.0
        long_side = float(max(w, h))
        f = None
        m1 = np.array([q[0][0] - cx, q[0][1] - cy, 1.0])      # top-left
        m2 = np.array([q[1][0] - cx, q[1][1] - cy, 1.0])      # top-right
        m3 = np.array([q[3][0] - cx, q[3][1] - cy, 1.0])      # bottom-left
        m4 = np.array([q[2][0] - cx, q[2][1] - cy, 1.0])      # bottom-right
        k2 = np.dot(np.cross(m1, m4), m3) / np.dot(np.cross(m2, m4), m3)
        k3 = np.dot(np.cross(m1, m4), m2) / np.dot(np.cross(m3, m4), m2)
        if abs(k2 - 1.0) > 0.03 and abs(k3 - 1.0) > 0.03:     # perspective in both directions
            n2, n3 = k2 * m2 - m1, k3 * m3 - m1
            f2 = -((n2[0] * n3[0] + n2[1] * n3[1]) / (n2[2] * n3[2]))
            if np.isfinite(f2) and f2 > 0 and 0.3 * long_side <= np.sqrt(f2) <= 4.0 * long_side:
                f = float(np.sqrt(f2))
        if f is None:
            f = 0.8 * long_side
        sq = np.float32([[0, 0], [1, 0], [1, 1], [0, 1]])
        H = cv2.getPerspectiveTransform(sq, np.float32(q))
        Kinv = np.array([[1.0 / f, 0, -cx / f], [0, 1.0 / f, -cy / f], [0, 0, 1.0]])
        r = float(np.linalg.norm(Kinv.dot(H[:, 0])) / np.linalg.norm(Kinv.dot(H[:, 1])))
        return r if 0.2 <= r <= 5.0 else None
    except Exception:
        return None


def _tilt_deg(q):
    """tilt of the top edge of an ordered quad (tl, tr, br, bl), degrees"""
    import numpy as np
    return abs(float(np.degrees(np.arctan2(q[1][1] - q[0][1], q[1][0] - q[0][0]))))


def clean_photo(gray, info=None):
    """Make a photographed / scanned drawing look like a flat, evenly lit scan:
    1. find the sheet of paper and flatten its perspective,
    2. straighten a small remaining tilt (from the dominant line directions),
    3. even out shadows and uneven lighting.
    Every step is skipped when it is not clearly needed. `info` (dict) collects what was done."""
    import numpy as np
    import cv2
    info = info if info is not None else {}
    h, w = gray.shape

    # ---- 1. perspective: the paper is the big bright region ----------------------------
    sc = min(1.0, 1000.0 / max(h, w))
    small = cv2.resize(gray, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA) if sc < 1.0 else gray
    sh, sw = small.shape
    blur = cv2.GaussianBlur(small, (9, 9), 0)
    _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    k = max(9, int(min(sh, sw) * 0.04)) | 1
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))   # drawing lines are not holes
    cnts = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[-2]
    warped = False
    if cnts:
        c = max(cnts, key=cv2.contourArea)
        area = cv2.contourArea(c) / float(sh * sw)
        if 0.25 <= area <= 0.985:
            hull = cv2.convexHull(c)
            peri = cv2.arcLength(hull, True)
            quad = None
            for eps in (0.02, 0.03, 0.045, 0.06, 0.08):
                ap = cv2.approxPolyDP(hull, eps * peri, True)
                if len(ap) == 4:
                    quad = ap
                    break
            if quad is not None and cv2.contourArea(quad) >= 0.9 * cv2.contourArea(hull):
                q = _order_quad(quad) / sc
                top, bot = np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3])
                lef, rig = np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1])
                wd, ht = max(top, bot), max(lef, rig)
                asp = _page_aspect(q, w, h)
                if asp is not None:                                    # true proportions of the sheet
                    ht = wd / asp
                    info['aspect'] = round(asp, 3)
                skew = max(abs(top / max(bot, 1e-6) - 1.0), abs(lef / max(rig, 1e-6) - 1.0))
                if wd > 100 and ht > 100:                              # crop to the paper even when it is straight
                    dst = np.array([[0, 0], [wd - 1, 0], [wd - 1, ht - 1], [0, ht - 1]], np.float32)
                    M = cv2.getPerspectiveTransform(q, dst)
                    gray = cv2.warpPerspective(gray, M, (int(round(wd)), int(round(ht))),
                                               flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
                    m = int(0.012 * min(gray.shape))                         # drop the paper edge
                    if m > 0:
                        gray = gray[m:-m, m:-m]
                    warped = True
    info['perspective'] = warped

    # ---- 2. small tilt -----------------------------------------------------------------
    h, w = gray.shape
    sc2 = min(1.0, 1200.0 / max(h, w))
    sm2 = cv2.resize(gray, None, fx=sc2, fy=sc2, interpolation=cv2.INTER_AREA) if sc2 < 1.0 else gray
    edges = cv2.Canny(cv2.GaussianBlur(sm2, (3, 3), 0), 60, 160)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 720.0, threshold=60,
                            minLineLength=int(0.12 * min(sm2.shape)), maxLineGap=6)
    angle = 0.0
    if lines is not None:
        devs, wts = [], []
        for x1, y1, x2, y2 in lines.reshape(-1, 4):
            ang = np.degrees(np.arctan2(y2 - y1, x2 - x1))
            d = ((ang + 45.0) % 90.0) - 45.0                  # distance to the nearest of 0 / 90 deg
            if abs(d) <= 8.0:
                devs.append(d)
                wts.append(np.hypot(x2 - x1, y2 - y1))
        if len(devs) >= 8:
            order = np.argsort(devs)
            cw = np.cumsum(np.array(wts)[order])
            angle = float(np.array(devs)[order][int(np.searchsorted(cw, cw[-1] / 2.0))])   # weighted median
    info['tilt_deg'] = round(angle, 2)
    if abs(angle) >= 0.25:
        M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
        gray = cv2.warpAffine(gray, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    # ---- 3. even lighting ---------------------------------------------------------------
    h, w = gray.shape
    sc3 = min(1.0, 800.0 / max(h, w))
    sm3 = cv2.resize(gray, None, fx=sc3, fy=sc3, interpolation=cv2.INTER_AREA) if sc3 < 1.0 else gray
    kk = max(11, int(min(sm3.shape) / 12)) | 1
    bg = cv2.morphologyEx(sm3, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kk, kk)))
    bg = cv2.GaussianBlur(bg, (kk | 1, kk | 1), 0)
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR) if sc3 < 1.0 else bg
    gray = cv2.divide(gray, np.maximum(bg, 1), scale=255.0)
    return gray


def _clip_segment(a, b, box):
    """Liang-Barsky: the part of segment a-b inside box (x0, y0, x1, y1), or None."""
    x0, y0, x1, y1 = box
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return None
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return None
            t0 = max(t0, r)
        else:
            if r < t0:
                return None
            t1 = min(t1, r)
    if t1 - t0 < 1e-9:
        return None
    return ((a[0] + t0 * dx, a[1] + t0 * dy), (a[0] + t1 * dx, a[1] + t1 * dy))


def crop_vector(polylines, regions, texts, w_mm, h_mm, crop):
    """Keep only the selected area of a vector drawing (paper mm, Y up) and move it to the origin."""
    x0f, y0f, x1f, y1f = crop
    X0, X1 = x0f * w_mm, x1f * w_mm
    Y0, Y1 = (1.0 - y1f) * h_mm, (1.0 - y0f) * h_mm
    box = (X0, Y0, X1, Y1)

    def inside(p):
        return X0 <= p[0] <= X1 and Y0 <= p[1] <= Y1

    def shift(p):
        return (p[0] - X0, p[1] - Y0)

    def mk(pl, run):
        return {'p': [shift(p) for p in run], 'w': pl.get('w', 0), 'd': pl.get('d', 0), 'closed': False}

    out = []
    for pl in polylines:
        pts = pl['p']
        if all(inside(p) for p in pts):
            q = dict(pl)
            q['p'] = [shift(p) for p in pts]
            out.append(q)
            continue
        run = []
        for i in range(len(pts) - 1):
            seg = _clip_segment(pts[i], pts[i + 1], box)
            if seg is None:
                if len(run) > 1:
                    out.append(mk(pl, run))
                run = []
                continue
            if run and geom.dist(run[-1], seg[0]) < 1e-6:
                run.append(seg[1])
            else:
                if len(run) > 1:
                    out.append(mk(pl, run))
                run = [seg[0], seg[1]]
        if len(run) > 1:
            out.append(mk(pl, run))
    reg = [dict(r, p=[shift(p) for p in r['p']]) for r in regions if all(inside(p) for p in r['p'])]
    txt = []
    for t in texts:
        if inside((t.get('cx', t['x']), t.get('cy', t['y']))):
            u = dict(t)
            u['x'], u['y'] = t['x'] - X0, t['y'] - Y0
            if 'cx' in t:
                u['cx'], u['cy'] = t['cx'] - X0, t['cy'] - Y0
            txt.append(u)
    return out, reg, txt, X1 - X0, Y1 - Y0


def cmd_selfcheck(a):
    info = {'python': sys.version.split()[0], 'executable': sys.executable}
    for mod in ('numpy', 'cv2', 'pymupdf', 'fitz'):
        try:
            m = __import__(mod)
            info[mod] = getattr(m, '__version__', 'ok')
        except Exception as e:                        # noqa
            info[mod] = None
    try:
        import cv2
        info['ximgproc'] = hasattr(cv2, 'ximgproc')
    except Exception:
        info['ximgproc'] = False
    info['pdf'] = bool(info.get('pymupdf') or info.get('fitz'))
    info['ok'] = bool(info.get('numpy') and info.get('cv2') and info['ximgproc'])
    _write_json(a.out, info)
    print(json.dumps(info))
    return 0


def build_snap_points(path, page_no, dpi, gray):
    """Snap targets in IMAGE pixels, Nx2 float array (or None).
    PDF: the real vertices / rectangle corners of the vector drawing (exact).
    Pictures (and PDFs without vectors): detected corners and line ends."""
    import numpy as np
    import cv2
    pts = []
    if _is_pdf(path):
        try:
            fitz = _import_fitz()
            pg = fitz.open(path)[page_no - 1]
            k = dpi / 72.0
            rot = pg.rotation_matrix
            n = 0
            for d in pg.get_drawings():
                for it in d.get('items', []):
                    op = it[0]
                    if op == 'l':
                        cand = [it[1], it[2]]
                    elif op == 're':
                        r = it[1]
                        cand = [fitz.Point(r.x0, r.y0), fitz.Point(r.x1, r.y0),
                                fitz.Point(r.x1, r.y1), fitz.Point(r.x0, r.y1)]
                    elif op == 'qu':
                        q = it[1]
                        cand = [q.ul, q.ur, q.lr, q.ll]
                    elif op == 'c':
                        cand = [it[1], it[4]]
                    else:
                        continue
                    for p in cand:
                        p = p * rot
                        pts.append((p.x * k, p.y * k))
                n += 1
                if n > 400000:
                    break
        except Exception:
            pts = []
    if len(pts) < 20:                                   # picture: corners / ends of the ink
        try:
            g = cv2.GaussianBlur(255 - gray, (3, 3), 0)
            c = cv2.goodFeaturesToTrack(g, 30000, 0.05, 3)
            if c is not None:
                pts = [tuple(p) for p in c.reshape(-1, 2).tolist()] + pts
        except Exception:
            pass
    return np.array(pts, dtype=np.float64) if pts else None


def cmd_pick(a):
    """Show the page, let the user click two points, report the pixel distance.
    Mouse wheel = zoom at cursor, right/middle-drag or arrow keys = pan,
    + / - = zoom, F = fit, S = snap on/off, left click = place a point.
    With snap on, the cursor jumps to the nearest line end / corner within ~14 screen px."""
    import cv2
    import numpy as np
    gray = load_gray(a.input, a.page, a.dpi)
    photo = bool(getattr(a, 'photo', False))
    if photo:
        gray = clean_photo(gray)                       # show (and measure) the cleaned picture
    area = bool(getattr(a, 'area', False))
    h, w = gray.shape
    snap_pts = None if area else build_snap_points('' if photo else a.input, a.page, a.dpi, gray)
    fit = min(1400.0 / w, 820.0 / h)
    VW, VH = max(200, int(w * fit)), max(200, int(h * fit))      # viewport = fitted page
    st = {'z': fit, 'ox': 0.0, 'oy': 0.0, 'mx': 0, 'my': 0, 'pan': None, 'snap': snap_pts is not None,
          'rect': None, 'drag': None}
    cr0 = parse_crop(getattr(a, 'crop', ''))
    if area and cr0:
        st['rect'] = (cr0[0] * w, cr0[1] * h, cr0[2] * w, cr0[3] * h)
    pts = []                                                     # in IMAGE pixels (float)
    title = ('Detail Tracer - drag a rectangle round the area to trace' if area
             else 'Detail Tracer - pick two points of a KNOWN distance')
    small = cv2.cvtColor(cv2.resize(gray, (VW, VH), interpolation=cv2.INTER_AREA), cv2.COLOR_GRAY2BGR)
    full = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

    def clamp():
        vw, vh = VW / st['z'], VH / st['z']
        st['ox'] = min(max(0.0, st['ox']), max(0.0, w - vw))
        st['oy'] = min(max(0.0, st['oy']), max(0.0, h - vh))

    def zoom_at(sx, sy, factor):
        z0 = st['z']
        z1 = min(24.0, max(fit, z0 * factor))
        ix, iy = st['ox'] + sx / z0, st['oy'] + sy / z0          # image point under the cursor
        st['z'] = z1
        st['ox'], st['oy'] = ix - sx / z1, iy - sy / z1
        clamp()

    def to_img(sx, sy):
        return (st['ox'] + sx / st['z'], st['oy'] + sy / st['z'])

    def to_scr(ix, iy):
        return (int(round((ix - st['ox']) * st['z'])), int(round((iy - st['oy']) * st['z'])))

    def snapped(sx, sy):
        """Nearest snap point within 14 screen px of the cursor (image px), else None."""
        if not st['snap'] or snap_pts is None:
            return None
        ix, iy = to_img(sx, sy)
        r = 14.0 / st['z']
        m = (np.abs(snap_pts[:, 0] - ix) <= r) & (np.abs(snap_pts[:, 1] - iy) <= r)
        if not m.any():
            return None
        c = snap_pts[m]
        d = (c[:, 0] - ix) ** 2 + (c[:, 1] - iy) ** 2
        j = int(np.argmin(d))
        return (float(c[j, 0]), float(c[j, 1])) if d[j] <= r * r else None

    def on_mouse(event, x, y, flags, param):
        st['mx'], st['my'] = x, y
        if event == cv2.EVENT_MOUSEWHEEL:
            try:
                d = cv2.getMouseWheelDelta(flags)
            except Exception:
                d = flags >> 16 if (flags >> 16) < 32768 else (flags >> 16) - 65536
            zoom_at(x, y, 1.25 if d > 0 else 0.8)
        elif event in (cv2.EVENT_RBUTTONDOWN, cv2.EVENT_MBUTTONDOWN):
            st['pan'] = (x, y, st['ox'], st['oy'])
        elif event in (cv2.EVENT_RBUTTONUP, cv2.EVENT_MBUTTONUP):
            st['pan'] = None
        elif event == cv2.EVENT_MOUSEMOVE and st['pan'] is not None:
            px, py, ox0, oy0 = st['pan']
            st['ox'] = ox0 - (x - px) / st['z']
            st['oy'] = oy0 - (y - py) / st['z']
            clamp()
        elif area and event == cv2.EVENT_LBUTTONDOWN:
            st['drag'] = to_img(x, y)
            st['rect'] = None
        elif area and event == cv2.EVENT_MOUSEMOVE and st['drag'] is not None and (flags & cv2.EVENT_FLAG_LBUTTON):
            ix, iy = to_img(x, y)
            sx0, sy0 = st['drag']
            st['rect'] = (max(0.0, min(sx0, ix)), max(0.0, min(sy0, iy)),
                          min(float(w), max(sx0, ix)), min(float(h), max(sy0, iy)))
        elif area and event == cv2.EVENT_LBUTTONUP and st['drag'] is not None:
            ix, iy = to_img(x, y)
            sx0, sy0 = st['drag']
            st['drag'] = None
            r = (max(0.0, min(sx0, ix)), max(0.0, min(sy0, iy)),
                 min(float(w), max(sx0, ix)), min(float(h), max(sy0, iy)))
            st['rect'] = r if (r[2] - r[0] >= 8 and r[3] - r[1] >= 8) else None
        elif not area and event == cv2.EVENT_LBUTTONDOWN and len(pts) < 2:
            pts.append(snapped(x, y) or to_img(x, y))

    cv2.namedWindow(title, cv2.WINDOW_AUTOSIZE)
    try:
        cv2.setWindowProperty(title, cv2.WND_PROP_TOPMOST, 1)
    except Exception:
        pass
    cv2.setMouseCallback(title, on_mouse)

    result = {'cancelled': True}
    while True:
        if st['z'] <= fit * 1.0001:
            frame = small.copy()
        else:
            M = np.float32([[st['z'], 0, -st['ox'] * st['z']], [0, st['z'], -st['oy'] * st['z']]])
            interp = cv2.INTER_NEAREST if st['z'] >= 4 else cv2.INTER_LINEAR
            frame = cv2.warpAffine(full, M, (VW, VH), flags=interp, borderValue=(255, 255, 255))
        if area and st['rect']:
            r = st['rect']
            xa, ya = to_scr(r[0], r[1])
            xb, yb = to_scr(r[2], r[3])
            xa2, ya2 = max(0, xa), max(0, ya)
            xb2, yb2 = min(frame.shape[1], xb), min(frame.shape[0], yb)
            dimmed = (frame * 0.4).astype(np.uint8)            # everything outside the area is darkened
            if xb2 > xa2 and yb2 > ya2:
                dimmed[ya2:yb2, xa2:xb2] = frame[ya2:yb2, xa2:xb2]
            frame = dimmed
            cv2.rectangle(frame, (xa, ya), (xb, yb), (0, 0, 255), 2)
            cv2.putText(frame, '%d x %d px' % (r[2] - r[0], r[3] - r[1]), (max(0, xa) + 6, max(40, ya + 20)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1, cv2.LINE_AA)
        for p in pts:
            c = to_scr(*p)
            cv2.circle(frame, c, 6, (0, 0, 255), 1)
            cv2.line(frame, (c[0] - 10, c[1]), (c[0] + 10, c[1]), (0, 0, 255), 1)
            cv2.line(frame, (c[0], c[1] - 10), (c[0], c[1] + 10), (0, 0, 255), 1)
        if len(pts) == 2:
            cv2.line(frame, to_scr(*pts[0]), to_scr(*pts[1]), (0, 0, 255), 1)
        elif st['mx'] or st['my']:                                # fine crosshair at the cursor
            sp = snapped(st['mx'], st['my'])
            if sp is not None:                                    # green square = the click will snap here
                c = to_scr(*sp)
                cv2.rectangle(frame, (c[0] - 7, c[1] - 7), (c[0] + 7, c[1] + 7), (0, 170, 0), 2)
                cv2.line(frame, (c[0] - 14, c[1]), (c[0] + 14, c[1]), (0, 170, 0), 1)
                cv2.line(frame, (c[0], c[1] - 14), (c[0], c[1] + 14), (0, 170, 0), 1)
            else:
                cv2.line(frame, (st['mx'] - 14, st['my']), (st['mx'] + 14, st['my']), (255, 120, 0), 1)
                cv2.line(frame, (st['mx'], st['my'] - 14), (st['mx'], st['my'] + 14), (255, 120, 0), 1)
        if area:
            msg = ('Drag a rectangle' if not st['rect'] else 'ENTER = use this area') + '   R = whole picture'
        else:
            msg = ('Click point %d of 2' % (len(pts) + 1)) if len(pts) < 2 else 'ENTER = accept   R = redo'
        cv2.rectangle(frame, (0, 0), (frame.shape[1], 24), (255, 255, 255), -1)
        cv2.putText(frame, '%s | wheel zoom, right-drag pan, S snap %s, F fit, ESC cancel [%d%%]'
                    % (msg, ('ON' if st['snap'] else 'off') if snap_pts is not None else 'n/a',
                       int(st['z'] / fit * 100)), (8, 17),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1, cv2.LINE_AA)
        cv2.imshow(title, frame)
        key = cv2.waitKeyEx(30)
        step = 80.0 / st['z']
        if key == 27:
            break
        if key in (ord('r'), ord('R'), 8):
            del pts[:]
            st['rect'] = None
        elif key in (ord('s'), ord('S')) and snap_pts is not None:
            st['snap'] = not st['snap']
        elif key in (ord('+'), ord('=')):
            zoom_at(VW / 2.0, VH / 2.0, 1.25)
        elif key in (ord('-'), ord('_')):
            zoom_at(VW / 2.0, VH / 2.0, 0.8)
        elif key in (ord('f'), ord('F'), ord('0')):
            st['z'], st['ox'], st['oy'] = fit, 0.0, 0.0
        elif key == 2424832:                                      # arrow keys (Windows codes)
            st['ox'] -= step
            clamp()
        elif key == 2555904:
            st['ox'] += step
            clamp()
        elif key == 2490368:
            st['oy'] -= step
            clamp()
        elif key == 2621440:
            st['oy'] += step
            clamp()
        elif area and key in (13, 32):
            r = st['rect']
            crop = None
            if r and not (r[0] <= 0.01 * w and r[1] <= 0.01 * h and r[2] >= 0.99 * w and r[3] >= 0.99 * h):
                crop = [round(r[0] / w, 6), round(r[1] / h, 6), round(r[2] / w, 6), round(r[3] / h, 6)]
            result = {'cancelled': False, 'crop': crop}
            break
        elif not area and key in (13, 32) and len(pts) == 2:
            d = math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1])
            result = {'cancelled': False, 'px_distance': d, 'dpi': a.dpi}
            break
        try:
            if cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) < 1:
                break
        except Exception:
            break
    cv2.destroyAllWindows()
    _write_json(a.out, result)
    return 0


# ---------------------------------------------------------------------------
# vector PDF extraction
# ---------------------------------------------------------------------------

def _cubic_arc(p1, p2, p3, p4, tol=0.012):
    """A PDF curve that is really a circular arc (circles, rounded corners, fillets)
    -> (start, point on the arc, end); None for any other curve (splines, ellipses)."""
    pts = geom.flatten_cubic(p1, p2, p3, p4, tol=0.002)
    if len(pts) < 6:
        return None
    if not (geom.dist(pts[0], p1) < 1e-6):
        pts = [p1] + list(pts)
    c = geom.fit_circle(pts)
    if c is None:
        return None
    cx, cy, r = c
    if r < 0.15 or r > 5000.0:
        return None
    if max(abs(math.hypot(x - cx, y - cy) - r) for x, y in pts) > tol:
        return None
    if geom.dist(p1, p4) < 0.05:
        return None
    return (p1, pts[len(pts) // 2], p4)


def arcs_from_polylines(polylines, tol=0.03):
    """CAD programs often export a curve as a run of very short straight segments (0.05 - 0.3 mm).
    Revit refuses lines that short, so rounded corners simply vanish. Find those runs, fit
    circles to them and return (remaining polylines, arcs [x1,y1,xm,ym,x2,y2,w,d])."""
    out, arcs = [], []
    for pl in polylines:
        pts = pl['p']
        if len(pts) < 5:
            out.append(pl)
            continue
        pieces = geom.segment_arcs(pts, tol, rmin=0.3, min_pts=4, step=1)
        if all(pc[0] == 'line' for pc in pieces):
            out.append(pl)
            continue
        for pc in pieces:
            if pc[0] == 'arc' and max(geom.dist(pts[k], pts[k + 1]) for k in range(pc[1], pc[2]))                     > 0.7 * pc[3][2]:
                # long straight sides (a rectangle, a triangle ...) always fit SOME circle: not a curve
                out.append({'p': list(pts[pc[1]:pc[2] + 1]), 'w': pl['w'], 'd': pl['d'], 'closed': False})
            elif pc[0] == 'arc':
                p0, p1 = pts[pc[1]], pts[pc[2]]
                for (s0, sm, s1) in geom.split_big_arc(p0, p1, pc[3]):
                    arcs.append([s0[0], s0[1], sm[0], sm[1], s1[0], s1[1], pl['w'], pl['d']])
            elif pc[2] > pc[1]:
                out.append({'p': list(pts[pc[1]:pc[2] + 1]), 'w': pl['w'], 'd': pl['d'], 'closed': False})
    return out, arcs


def extract_vector(page, a):
    """Read the real vector paths out of a PDF page (exact, no tracing)."""
    rot = page.rotation
    fitz = _import_fitz() if rot else None
    rm = fitz.Matrix(page.rotation_matrix) if rot else None
    rrect = page.rect                                  # rotated size
    if rot:
        page.set_rotation(0)

    def T(p):
        x, y = float(p[0]), float(p[1])
        if rm is not None:
            pt = fitz.Point(x, y) * rm
            x, y = pt.x, pt.y
        return (x * PT_TO_MM, (rrect.height - y) * PT_TO_MM)       # paper mm, Y up

    polylines, regions = [], []
    vec_arcs = []                                      # true arcs: [x1,y1,xm,ym,x2,y2,w,d] paper mm
    want_arcs = bool(getattr(a, '_vec_arcs', True)) and bool(getattr(a, 'arcs', True))
    extract_vector.arcs = vec_arcs
    n_draw = 0
    for d in page.get_drawings():
        n_draw += 1
        typ = d.get('type', 's')
        width_mm = float(d.get('width') or 0.0) * PT_TO_MM
        wcls = geom.classify_weight(width_mm)
        dashes = (d.get('dashes') or '').replace(' ', '')
        dashed = 0 if dashes in ('', '[]0', '[]0.0') else 1

        stroke = typ in ('s', 'fs')
        if stroke and d.get('color') is not None and geom.luminance(d['color']) > 0.92:
            stroke = False                              # white stroke = invisible
        fill = d.get('fill') if typ in ('f', 'fs') else None
        fill_kind = None
        if fill is not None:
            lum = geom.luminance(fill)
            if lum > 0.92:
                fill_kind = None                        # white background shape
            elif lum < 0.40 and a.regions:
                fill_kind = 'region'
            else:
                fill_kind = 'outline'

        # ---- items -> sub paths (lists of points, flattened) --------------
        subs, cur = [], []

        def flush():
            if len(cur) > 1:
                subs.append(list(cur))
            del cur[:]

        for it in d['items']:
            op = it[0]
            if op == 'l':
                p1, p2 = T(it[1]), T(it[2])
                if not (cur and geom.dist(cur[-1], p1) < 1e-4):
                    flush()
                    cur.append(p1)
                cur.append(p2)
            elif op == 'c':
                p1, p2, p3, p4 = T(it[1]), T(it[2]), T(it[3]), T(it[4])
                if want_arcs and stroke and fill_kind != 'region':
                    am = _cubic_arc(p1, p2, p3, p4)
                    if am is not None:
                        flush()
                        vec_arcs.append([am[0][0], am[0][1], am[1][0], am[1][1], am[2][0], am[2][1],
                                         wcls, dashed])
                        continue
                if not (cur and geom.dist(cur[-1], p1) < 1e-4):
                    flush()
                    cur.append(p1)
                cur.extend(geom.flatten_cubic(p1, p2, p3, p4, tol=0.03))
            elif op == 're':
                r = it[1]
                flush()
                cur.extend([T((r.x0, r.y0)), T((r.x1, r.y0)), T((r.x1, r.y1)),
                            T((r.x0, r.y1)), T((r.x0, r.y0))])
                flush()
            elif op == 'qu':
                q = it[1]
                flush()
                cur.extend([T(q.ul), T(q.ur), T(q.lr), T(q.ll), T(q.ul)])
                flush()
        flush()

        for i, pts in enumerate(subs):
            closed = geom.dist(pts[0], pts[-1]) < 1e-4 or \
                (d.get('closePath') and i == len(subs) - 1)
            if fill_kind == 'region' and len(pts) >= 3:
                poly = pts[:-1] if geom.dist(pts[0], pts[-1]) < 1e-4 else pts
                if len(poly) >= 3:
                    regions.append({'p': poly})
            if stroke:
                polylines.append({'p': list(pts), 'w': wcls, 'd': dashed, 'closed': bool(closed)})
            elif fill_kind == 'outline':
                polylines.append({'p': list(pts), 'w': 0, 'd': 0, 'closed': True})

    # ---- text -------------------------------------------------------------
    texts = []
    if a.text or getattr(a, 'dims', False):
        try:
            for blk in page.get_text('dict').get('blocks', []):
                for ln in blk.get('lines', []):
                    spans = [s for s in ln.get('spans', []) if s.get('text', '').strip()]
                    if not spans:
                        continue
                    txt = ''.join(s['text'] for s in spans).strip()
                    ox, oy = spans[0]['origin']
                    x, y = T((ox, oy))
                    bb = ln.get('bbox') or (ox, oy, ox, oy)
                    cx, cy = T(((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0))
                    dr = ln.get('dir') or (1.0, 0.0)
                    texts.append({'x': x, 'y': y, 't': txt,
                                  'h': float(spans[0].get('size', 8)) * PT_TO_MM,
                                  'cx': cx, 'cy': cy, 'vert': abs(dr[1]) > abs(dr[0]),
                                  'font': str(spans[0].get('font', '')),
                                  'bold': bool(int(spans[0].get('flags', 0)) & 16)})
        except Exception:
            pass

    w_mm, h_mm = rrect.width * PT_TO_MM, rrect.height * PT_TO_MM
    return polylines, regions, texts, w_mm, h_mm, n_draw


# ---------------------------------------------------------------------------
# raster tracing
# ---------------------------------------------------------------------------

def trace_raster(gray, a):
    """Skeletonise + vectorise a raster drawing. Returns polylines in paper mm."""
    import numpy as np
    import cv2
    if not hasattr(cv2, 'ximgproc'):
        raise RuntimeError('OpenCV contrib missing (cv2.ximgproc). '
                           'Re-run "Setup Engine" to install opencv-contrib-python.')

    h0, w0 = gray.shape
    long_side = max(h0, w0)
    k = 1.0
    if long_side > a.max_dim:                         # huge scan -> shrink
        k = a.max_dim / float(long_side)
        gray = cv2.resize(gray, (int(w0 * k), int(h0 * k)), interpolation=cv2.INTER_AREA)
    elif long_side < 2400:                            # small picture -> enlarge (up to 4x)
        k = min(4.0, 2400.0 / long_side)
        gray = cv2.resize(gray, (int(w0 * k), int(h0 * k)), interpolation=cv2.INTER_CUBIC)
    h, w = gray.shape
    eff_dpi = a.dpi * k
    mm_per_px = 25.4 / eff_dpi

    ksz = 5 if k >= 3 else 3
    blur = cv2.GaussianBlur(gray, (ksz, ksz), 0)
    if a.threshold == 'adaptive':
        block = max(15, int(eff_dpi / 200.0 * 31)) | 1
        bw = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                   cv2.THRESH_BINARY_INV, block, 12)
    else:
        # Otsu, then be a bit MORE inclusive so thin / anti-aliased lines survive
        t, _ = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        t_eff = min(250.0, t + (255.0 - t) * 0.25)
        _, bw = cv2.threshold(blur, t_eff, 255, cv2.THRESH_BINARY_INV)

    # ink should be the minority colour - flip if the page came out mostly "ink"
    flipped = False
    if a.invert == 'yes' or (a.invert == 'auto' and float(np.count_nonzero(bw)) / bw.size > 0.5):
        bw = cv2.bitwise_not(bw)
        flipped = True

    # FAINT thin lines (light-grey leaders, construction lines, anti-aliased hairlines):
    # their ink is lighter than the global threshold, but each one is clearly darker than the
    # paper right next to it. A black-hat (closing - image) picks exactly that up, while wide
    # light areas (stipple, shadows, gradients) are bridged by the closing and drop out.
    n_faint = 0
    if getattr(a, 'faint', True) and not flipped and float(np.median(blur)) > 127:
        kk = max(7, int(round(9 * max(1.0, k)))) | 1
        bg = cv2.morphologyEx(blur, cv2.MORPH_CLOSE,
                              cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kk, kk)))
        faint = (cv2.subtract(bg, blur) >= 22).astype(np.uint8) * 255
        # the grey halo that anti-aliasing leaves round lettering and bold strokes is NOT a
        # line: blank out a margin around the dark ink first, so only stand-alone faint
        # lines remain
        rg = int(np.ceil(1.5 * k)) + 1
        guard = cv2.dilate(bw, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rg + 1, 2 * rg + 1)))
        faint[guard > 0] = 0
        nf, labf, stf, _ = cv2.connectedComponentsWithStats(faint, connectivity=8)
        # ... and it counts only when it is a LINE: long for its thickness (not a blob / speck)
        long_px = max(10.0, 12.0 * k)
        big = np.maximum(stf[:, cv2.CC_STAT_WIDTH], stf[:, cv2.CC_STAT_HEIGHT]).astype(float)
        area = np.maximum(1, stf[:, cv2.CC_STAT_AREA]).astype(float)
        okf = np.zeros(nf, dtype=bool)
        okf[1:] = (big[1:] >= long_px) & (area[1:] / big[1:] <= 6.0 * max(1.0, k))
        n_faint = int(okf.sum())
        bw = np.where(okf[labf], 255, bw).astype(np.uint8)

    # remove specks
    min_area = max(4, int((0.25 / mm_per_px) ** 2))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(bw, connectivity=8)
    keep = np.zeros(n, dtype=bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_area
    if a.ignore_text:
        # lettering = small stand-alone blobs: drop anything whose bounding box is
        # smaller than a character (<= a.text_mm tall, and <= 2.5% of the picture)
        text_px = min(0.025 * max(h, w), a.text_mm / mm_per_px)
        biggest = np.maximum(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT])
        smallest = np.maximum(1, np.minimum(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]))
        # dashes of a dashed line are small but long and thin - letters are not: keep those
        dashlike = (biggest / smallest.astype(float)) >= 3.0
        keep[1:] &= (biggest[1:] >= text_px) | dashlike[1:]
    bw = (keep[labels].astype(np.uint8)) * 255

    # AI-read lettering: wipe the ink inside every text box (slightly enlarged) so the
    # words - and any scribbles around them - never reach the line tracing
    for (bx0, by0, bx1, by1) in (getattr(a, 'ai_boxes', None) or []):
        padx, pady = 0.004 * w, 0.004 * h
        x0, x1 = int(max(0, bx0 * w - padx)), int(min(w, bx1 * w + padx))
        y0, y1 = int(max(0, by0 * h - pady)), int(min(h, by1 * h + pady))
        bw[y0:y1, x0:x1] = 0

    # fill speckle holes inside bold strokes / textured fills (they make the skeleton explode)
    hole_px = max(16, int((0.6 / mm_per_px) ** 2))
    inv = cv2.bitwise_not(bw)
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    fill = st2[:, cv2.CC_STAT_AREA] < hole_px
    fill[0] = False if inv[0, 0] == 0 else fill[0]
    bw[fill[lab2] & (inv > 0)] = 255

    thin =cv2.ximgproc.thinning(bw, thinningType=cv2.ximgproc.THINNING_GUOHALL)
    dt = cv2.distanceTransform(bw, cv2.DIST_L2, 3)
    # keep what the tracer saw, so the auto-tuner can score results against it
    trace_raster.ctx = {'bw': bw, 'thin': thin, 'mm_per_px': mm_per_px, 'h': h, 'w': w}

    if a.debug_dir:                                   # troubleshooting: what did the tracer see?
        os.makedirs(a.debug_dir, exist_ok=True)
        save_png(bw, os.path.join(a.debug_dir, 'bw.png'))
        dbg = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        dbg[thin > 0] = (0, 0, 255)
        cv2.imencode('.png', dbg)[1].tofile(os.path.join(a.debug_dir, 'skeleton.png'))

    ys, xs = np.nonzero(thin)
    pixels = set(zip(ys.tolist(), xs.tolist()))
    paths = geom.trace_skeleton(pixels)

    eps_px = a.simplify_mm / mm_per_px
    polylines = []
    arcs = []                                  # true circular arcs: [x1,y1,xm,ym,x2,y2,w,d] paper mm, Y up
    use_arcs = bool(getattr(a, 'arcs', True))
    arc_tol = max(1.2, min(eps_px, float(os.environ.get('DT_ARC_K', '0.7')) * k))   # px: how far a pixel may stray from its circle
                                               # (tied to SOURCE pixels, like the other tolerances)
    min_chord_px = 5.0 * k                     # an arc shorter than ~5 SOURCE pixels is noise

    def stroke_px(path):
        """stroke thickness along the path (median of the distance transform)"""
        samples = []
        for (r, c) in path[::3]:
            ri = min(h - 1, max(0, int(round(r))))
            ci = min(w - 1, max(0, int(round(c))))
            samples.append(float(dt[ri, ci]))
        samples.sort()
        return 2.0 * samples[len(samples) // 2] if samples else 0.0

    def emit_polyline(path, closed):
        thick_px = stroke_px(path)
        # bold strokes wobble more: smooth them proportionally to their thickness
        # long runs may deviate more: tolerance grows with the path length, so a wobbly
        # JPEG edge becomes ONE straight line while real corners (big deviations) survive
        plen = geom.path_length(path)
        simp = geom.rdp(path, max(eps_px, 0.30 * thick_px,
                                  min(float(getattr(a, 'straight', 1.2)) / 100.0 * plen, 8.0 * eps_px)))
        if len(simp) < 2:
            return
        wcls = geom.classify_weight(thick_px * mm_per_px) if a.weights else 0
        pts = [(c * mm_per_px, (h - r) * mm_per_px) for (r, c) in simp]     # px -> paper mm, Y up
        polylines.append({'p': pts, 'w': wcls, 'd': 0, 'closed': closed})

    def emit_arc(path, i, j, circle):
        # geom works in (x=col, y=row); the circle was fitted there
        p0 = (path[i][1], path[i][0])
        p1 = (path[j][1], path[j][0])
        if geom.dist(p0, p1) < min_chord_px and abs(circle[3]) < 5.5:   # tiny, not a loop
            return False
        thick_px = stroke_px(path[i:j + 1])
        wcls = geom.classify_weight(thick_px * mm_per_px) if a.weights else 0
        for (s0, sm, s1) in geom.split_big_arc(p0, p1, circle):
            q = [(x * mm_per_px, (h - y) * mm_per_px) for (x, y) in (s0, sm, s1)]
            arcs.append([q[0][0], q[0][1], q[1][0], q[1][1], q[2][0], q[2][1], wcls, 0])
        return True

    for path in paths:
        closed = geom.dist(path[0], path[-1]) < 1e-6 and len(path) > 3
        pieces = None
        if use_arcs and len(path) >= 20:
            xy = [(c, r) for (r, c) in path]
            pieces = geom.segment_arcs(xy, arc_tol)
            if all(p[0] == 'line' for p in pieces):
                pieces = None                  # nothing curved here: old behaviour, untouched
        if pieces is None:
            emit_polyline(path, closed)
            continue
        for p in pieces:
            if p[0] == 'arc':
                if emit_arc(path, p[1], p[2], p[3]):
                    continue
                emit_polyline(path[p[1]:p[2] + 1], False)      # too small to be an arc
            elif p[2] > p[1]:
                emit_polyline(path[p[1]:p[2] + 1], False)
    trace_raster.ctx['arcs'] = arcs
    return polylines, w * mm_per_px, h * mm_per_px


# ---------------------------------------------------------------------------
# trace command
# ---------------------------------------------------------------------------

def ask_ai_for_text(gray, stats, provider=None):
    """Send the picture to the configured AI (Claude / ChatGPT / Gemini) and get the
    lettering back. Never fails the trace: problems are reported in stats['ai']."""
    import cv2
    try:
        import ai_assist
        h, w = gray.shape
        s = min(1.0, 1800.0 / max(h, w))
        small = cv2.resize(gray, (max(1, int(w * s)), max(1, int(h * s))),
                           interpolation=cv2.INTER_AREA) if s < 1.0 else gray
        ok, buf = cv2.imencode('.png', small)
        items, info = ai_assist.read_text(buf.tobytes(), provider=provider)
        stats['ai'] = info
        return items
    except Exception as e:                       # AIError or anything unexpected
        stats['ai'] = 'AI step skipped: %s' % e
        return []


def sketchify(segs, grid_paper):
    """Hand-sketch clean-up on finished segments [x1,y1,x2,y2,w,d] (paper mm):
    * one line weight, no dashes (a pen sketch has no meaningful weights),
    * line ends snapped to a grid (equal sizes, parallel lines evenly spaced, closed corners),
    * zero-length bits dropped, duplicates removed."""
    out = []
    g = float(grid_paper)
    # sketch lines drift and overshoot far more than a scan: level, align and join them with
    # tolerances of a few millimetres (about half a grid cell) before snapping to the grid
    ct = max(1.5, 0.6 * g)
    segs, _nv, _nh = geom.force_orthogonal(segs, tol_deg=8.0, cluster_tol=ct, join_tol=max(3.0, 1.5 * g))
    for x1, y1, x2, y2, w, d in segs:
        if g > 0:
            x1, y1, x2, y2 = [round(v / g) * g for v in (x1, y1, x2, y2)]
        if abs(x1 - x2) < 1e-9 and abs(y1 - y2) < 1e-9:
            continue
        out.append([x1, y1, x2, y2, 0, 0])
    return geom.dedupe(out, tol=0.01, min_len=0.05)


def postprocess_raster(polylines, a, stats):
    """Clean the raw traced polylines into final straight segments (paper mm).
    Pure function of (polylines, a): safe to call again with other settings."""
    import copy
    polylines = copy.deepcopy(polylines)
    # tolerances are tied to SOURCE pixels (about 2 px), never coarser than the
    # user value - otherwise close double lines (steel flanges, wall layers)
    # collapse into one line on small / low resolution pictures
    snap = min(a.snap_mm, 2.0 * 25.4 / a.dpi)
    polylines = geom.prune_short(polylines, a.min_length_mm * 0.4)       # crumbs first
    geom.drop_texture(polylines, cell=2.0, short_len=0.8, max_count=14)
    geom.snap_endpoints(polylines, snap)
    geom.ortho_snap(polylines, a.ortho_deg)
    segs = geom.dedupe(geom.explode(polylines), tol=0.01, min_len=0.05)
    stats['segments_before_merge'] = len(segs)
    # straight-line consolidation: merge pieces of the same straight line, bridging
    # small gaps and junctions; looser the higher "straighten" is, two passes
    k = max(0.0, float(getattr(a, 'straight', 1.2))) / 1.2            # 1.0 = default strength
    ang = min(10.0, max(3.0, a.ortho_deg + 1.0) * (1.0 + k))
    offt = snap * (1.0 + 1.5 * min(k, 2.0))
    gap = a.gap_mm * (1.0 + 0.5 * min(k, 2.0))
    for _pass in range(2):
        segs = geom.merge_collinear(segs, ang_tol_deg=ang, off_tol=offt, gap_tol=gap,
                                    detect_dash=a.dashes)
        pls = [{'p': [(s[0], s[1]), (s[2], s[3])], 'w': s[4], 'd': s[5]} for s in segs]
        geom.snap_endpoints(pls, snap)
        segs = geom.dedupe(geom.explode(pls), tol=0.01, min_len=0.05)
    # stray bits (lettering fragments, specks) that touch nothing
    segs = geom.remove_isolated(segs, max_len=1.0, touch_tol=snap * 2.0)
    pls = [{'p': [(s[0], s[1]), (s[2], s[3])], 'w': s[4], 'd': s[5]} for s in segs]
    geom.snap_endpoints(pls, snap)                                    # re-join corners
    # minimum length in SOURCE pixels (a paper-mm value means nothing on a small picture)
    min_px = getattr(a, 'min_px', -1.0)
    keep_len = (min_px * 25.4 / a.dpi) if min_px >= 0 else min(a.min_length_mm, 3.0 * 25.4 / a.dpi)
    segs = geom.explode(pls)
    if getattr(a, 'exact_ortho', True) and a.ortho_deg > 0:
        # guarantee: nearly-vertical lines are EXACTLY vertical, nearly-horizontal EXACTLY horizontal
        segs, nv, nh = geom.force_orthogonal(segs, tol_deg=a.ortho_deg + 1.0,
                                             cluster_tol=snap * 0.5, join_tol=snap * 1.2)
        stats['vertical'], stats['horizontal'] = nv, nh
    return geom.dedupe(segs, tol=0.01, min_len=keep_len)


PRESET_RECALL = {'detailed': 0.97, 'balanced': 0.93, 'clean': 0.88}


def autotune(polylines, a):
    """Try a grid of clean-up settings, score each against the ink the tracer saw
    (precision: do the lines lie on ink? recall: is the ink covered by lines?) and
    pick, per preset, the setting with the FEWEST lines that still keeps enough
    detail. Returns {'detailed'|'balanced'|'clean': {...}} or None."""
    import copy
    import itertools
    import cv2
    import numpy as np
    ctx = getattr(trace_raster, 'ctx', None)
    if not ctx:
        return None
    bw, thin = ctx['bw'], ctx['thin']
    mpp, h, w = ctx['mm_per_px'], ctx['h'], ctx['w']
    r = 3
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    bw_d = cv2.dilate(bw, kern)
    thin_n = max(1, int(np.count_nonzero(thin)))
    rows = []
    for st, gap, mp in itertools.product((0.0, 0.4, 0.8, 1.2, 1.8, 2.5), (1.0, 1.5, 2.5, 4.0), (2, 3, 5, 8)):
        b = copy.copy(a)
        b.straight, b.gap_mm, b.min_px = st, gap, float(mp)
        b.exact_ortho = False                      # not needed for scoring; keeps the grid fast
        segs = postprocess_raster(polylines, b, {})
        if not segs:
            continue
        c = np.zeros((h, w), np.uint8)
        for s in segs:
            cv2.line(c, (int(s[0] / mpp), int(h - s[1] / mpp)), (int(s[2] / mpp), int(h - s[3] / mpp)), 255, 1)
        cn = max(1, int(np.count_nonzero(c)))
        prec = np.count_nonzero(c & bw_d) / float(cn)
        rec = np.count_nonzero(thin & cv2.dilate(c, kern)) / float(thin_n)
        rows.append({'straight': st, 'gap_mm': gap, 'min_px': float(mp), 'n': len(segs),
                     'prec': prec, 'rec': rec})
    if not rows:
        return None
    best_rec = max(x['rec'] for x in rows)
    best_prec = max(x['prec'] for x in rows)
    out = {}
    for name, frac in PRESET_RECALL.items():
        ok = [x for x in rows if x['rec'] >= frac * best_rec and x['prec'] >= best_prec - 0.04]
        if not ok:
            ok = [max(rows, key=lambda x: x['rec'] + x['prec'])]
        out[name] = min(ok, key=lambda x: (x['n'], -x['rec']))
    return out


def apply_preset(a, p):
    import copy
    b = copy.copy(a)
    b.straight, b.gap_mm, b.min_px = p['straight'], p['gap_mm'], p['min_px']
    return b


def run_preview(gray, polylines, a, w_mm, h_mm, tuned=None):
    """Interactive window: the traced lines over the source picture, with sliders.
    Wheel = zoom, right-drag/arrows = pan, V = picture shown/faded/hidden,
    ENTER = build in Revit, ESC = cancel. Returns the (adjusted) args or None."""
    import copy
    import cv2
    import numpy as np
    h, w = gray.shape
    fit = min(1400.0 / w, 800.0 / h)
    VW, VH = max(300, int(w * fit)), max(200, int(h * fit))
    px_per_mm = a.dpi / 25.4
    st = {'z': fit, 'ox': 0.0, 'oy': 0.0, 'pan': None, 'mx': 0, 'my': 0, 'vis': 1}
    title = 'Detail Tracer - preview   (ENTER = build, ESC = cancel)'
    full = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    faded = cv2.addWeighted(full, 0.35, np.full_like(full, 255), 0.65, 0)

    def clamp():
        st['ox'] = min(max(0.0, st['ox']), max(0.0, w - VW / st['z']))
        st['oy'] = min(max(0.0, st['oy']), max(0.0, h - VH / st['z']))

    def zoom_at(sx, sy, f):
        z0 = st['z']
        z1 = min(24.0, max(fit, z0 * f))
        ix, iy = st['ox'] + sx / z0, st['oy'] + sy / z0
        st['z'] = z1
        st['ox'], st['oy'] = ix - sx / z1, iy - sy / z1
        clamp()

    def on_mouse(event, x, y, flags, param):
        st['mx'], st['my'] = x, y
        if event == cv2.EVENT_MOUSEWHEEL:
            try:
                d = cv2.getMouseWheelDelta(flags)
            except Exception:
                d = flags >> 16 if (flags >> 16) < 32768 else (flags >> 16) - 65536
            zoom_at(x, y, 1.25 if d > 0 else 0.8)
        elif event in (cv2.EVENT_RBUTTONDOWN, cv2.EVENT_MBUTTONDOWN):
            st['pan'] = (x, y, st['ox'], st['oy'])
        elif event in (cv2.EVENT_RBUTTONUP, cv2.EVENT_MBUTTONUP):
            st['pan'] = None
        elif event == cv2.EVENT_MOUSEMOVE and st['pan'] is not None:
            px, py, ox0, oy0 = st['pan']
            st['ox'], st['oy'] = ox0 - (x - px) / st['z'], oy0 - (y - py) / st['z']
            clamp()

    cv2.namedWindow(title, cv2.WINDOW_AUTOSIZE)
    try:
        cv2.setWindowProperty(title, cv2.WND_PROP_TOPMOST, 1)
    except Exception:
        pass
    cv2.setMouseCallback(title, on_mouse)
    noop = lambda v: None
    cv2.createTrackbar('Straighten  (x0.1 %)', title, int(round(float(getattr(a, 'straight', 1.2)) * 10)), 60, noop)
    cv2.createTrackbar('Bridge gaps (x0.1 mm)', title, int(round(a.gap_mm * 10)), 80, noop)
    mp0 = getattr(a, 'min_px', -1.0)
    cv2.createTrackbar('Ignore shorter (px)', title, int(round(mp0)) if mp0 >= 0 else 3, 25, noop)
    cv2.createTrackbar('Straighten angle (deg)', title, int(round(a.ortho_deg)), 10, noop)

    cache = {'key': None, 'segs': [], 'args': a}
    colors = {0: (255, 90, 0), 1: (0, 150, 255), 2: (0, 0, 230)}
    result = None
    while True:
        key_vals = tuple(cv2.getTrackbarPos(n, title) for n in (
            'Straighten  (x0.1 %)', 'Bridge gaps (x0.1 mm)', 'Ignore shorter (px)', 'Straighten angle (deg)'))
        if key_vals != cache['key']:
            b = copy.copy(a)
            b.straight = key_vals[0] / 10.0
            b.gap_mm = max(0.1, key_vals[1] / 10.0)
            b.min_px = float(key_vals[2])
            b.ortho_deg = float(key_vals[3])
            cache.update(key=key_vals, args=b, segs=postprocess_raster(polylines, b, {}))
        segs = cache['segs']

        z = st['z']
        if st['vis'] == 2:
            frame = np.full((VH, VW, 3), 255, np.uint8)
        else:
            src = faded if st['vis'] == 1 else full
            if z <= fit * 1.0001:
                frame = cv2.resize(src, (VW, VH), interpolation=cv2.INTER_AREA)
            else:
                M = np.float32([[z, 0, -st['ox'] * z], [0, z, -st['oy'] * z]])
                frame = cv2.warpAffine(src, M, (VW, VH), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))
        thick = 1 if z < 3 * fit else 2
        for s in segs:
            x1 = (s[0] * px_per_mm - st['ox']) * z
            y1 = ((h - s[1] * px_per_mm) - st['oy']) * z
            x2 = (s[2] * px_per_mm - st['ox']) * z
            y2 = ((h - s[3] * px_per_mm) - st['oy']) * z
            col = (0, 170, 0) if s[5] else colors.get(int(s[4]), colors[0])
            cv2.line(frame, (int(x1), int(y1)), (int(x2), int(y2)), col, thick, cv2.LINE_AA)
        cv2.rectangle(frame, (0, 0), (VW, 22), (255, 255, 255), -1)
        cv2.putText(frame, '%d lines | 1 detailed  2 balanced  3 clean | wheel zoom, right-drag pan, '
                    'V picture, ENTER build, ESC cancel' % len(segs), (8, 16),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1, cv2.LINE_AA)
        cv2.imshow(title, frame)
        k = cv2.waitKeyEx(30)
        step = 80.0 / st['z']
        if k == 27:
            break
        elif k in (13, 32):
            result = cache['args']
            break
        elif k in (ord('v'), ord('V')):
            st['vis'] = (st['vis'] + 1) % 3
        elif tuned and k in (ord('1'), ord('2'), ord('3')):
            name = {ord('1'): 'detailed', ord('2'): 'balanced', ord('3'): 'clean'}[k]
            p = tuned[name]
            cv2.setTrackbarPos('Straighten  (x0.1 %)', title, int(round(p['straight'] * 10)))
            cv2.setTrackbarPos('Bridge gaps (x0.1 mm)', title, int(round(p['gap_mm'] * 10)))
            cv2.setTrackbarPos('Ignore shorter (px)', title, int(round(p['min_px'])))
            st['preset'] = name
        elif k in (ord('+'), ord('=')):
            zoom_at(VW / 2.0, VH / 2.0, 1.25)
        elif k in (ord('-'), ord('_')):
            zoom_at(VW / 2.0, VH / 2.0, 0.8)
        elif k in (ord('f'), ord('F'), ord('0')):
            st['z'], st['ox'], st['oy'] = fit, 0.0, 0.0
        elif k == 2424832:
            st['ox'] -= step
            clamp()
        elif k == 2555904:
            st['ox'] += step
            clamp()
        elif k == 2490368:
            st['oy'] -= step
            clamp()
        elif k == 2621440:
            st['oy'] += step
            clamp()
        try:
            if cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) < 1:
                break
        except Exception:
            break
    cv2.destroyAllWindows()
    return result


def cmd_trace(a):
    a_out = a.out
    mode = a.mode
    stats = {}
    regions, texts, chains = [], [], []
    crop = parse_crop(getattr(a, 'crop', ''))

    vector_ok = False
    page = None
    if _is_pdf(a.input):
        fitz = _import_fitz()
        doc = fitz.open(a.input)
        if a.page < 1 or a.page > len(doc):
            raise RuntimeError('PDF has %d page(s); page %d requested.' % (len(doc), a.page))
        page = doc[a.page - 1]
        stats['pdf_pages'] = len(doc)
        if mode in ('auto', 'vector'):
            n_draw = len(page.get_drawings())
            stats['pdf_drawings'] = n_draw
            vector_ok = n_draw >= 20 or (mode == 'vector' and n_draw > 0)
    if mode == 'vector' and not vector_ok:
        raise RuntimeError('This page has no usable vector content. Use mode "raster" or "auto".')

    if vector_ok:
        used = 'vector'
        a._vec_arcs = not crop                       # cropped sheets keep the old flattened curves
        polylines, regions, texts, w_mm, h_mm, _ = extract_vector(page, a)
        if crop:                                     # only the selected area of the sheet
            polylines, regions, texts, w_mm, h_mm = crop_vector(polylines, regions, texts, w_mm, h_mm, crop)
            stats['crop'] = list(crop)
        if getattr(a, 'arcs', True):                 # curves exported as many tiny lines -> real arcs
            polylines, car = arcs_from_polylines(polylines)
            extract_vector.arcs.extend(car)
            stats['arcs_from_lines'] = len(car)
        # recognise annotations and take them OUT of the plain line list (never drawn twice)
        if getattr(a, 'dims', False):
            chains, polylines, texts, dst = annot.find_dimensions(polylines, texts)
            stats.update(dst)
        if getattr(a, 'hatch', False):
            hreg, polylines, hst = annot.find_hatches(polylines)
            regions = list(regions) + hreg
            stats.update(hst)
        if not a.text:
            texts = []                               # they were read only to find the dimension numbers
    else:
        used = 'raster'
        gray = load_gray(a.input, a.page, a.dpi)
        if getattr(a, 'photo', False):
            pinfo = {}
            gray = clean_photo(gray, pinfo)
            stats['photo'] = pinfo
        if crop:
            gray = apply_crop_gray(gray, crop)
            stats['crop'] = list(crop)
        ai_items = []
        if getattr(a, 'ai', False):
            ai_items = ask_ai_for_text(gray, stats, a.ai_provider or None)
            a.ai_boxes = [it['box'] for it in ai_items]
        if getattr(a, 'sketch', False):
            a.arcs = False                           # wobble in a pen line is not a curve
        polylines, w_mm, h_mm = trace_raster(gray, a)
        if ai_items and a.text:
            for it in ai_items:
                x0, y0, x1, y1 = it['box']
                texts.append({'x': x0 * w_mm, 'y': (1.0 - y1) * h_mm, 't': it['t'], 'h': (y1 - y0) * h_mm})
        if a.underlay:
            save_png(gray, a.underlay)

    if vector_ok and a.underlay:
        save_png(apply_crop_gray(load_gray(a.input, a.page, a.dpi), crop), a.underlay)

    stats['polylines_raw'] = len(polylines)

    # ---- clean-up in PAPER mm ------------------------------------------------
    if used == 'vector':
        # vector PDF geometry is already exact: never "straighten" real slopes
        polylines = geom.prune_short(polylines, a.min_length_mm)
        geom.snap_endpoints(polylines, min(a.snap_mm, 0.05))
        segs = geom.dedupe(geom.explode(polylines), tol=0.01, min_len=a.min_length_mm * 0.25)
    else:
        tuned = None
        if getattr(a, 'sketch', False):
            # a hand sketch: lines are wobbly on purpose, so straighten much harder
            a.ortho_deg = max(a.ortho_deg, 6.0)
            a.straight = max(float(getattr(a, 'straight', 1.2)), 2.5)
            a.gap_mm = max(a.gap_mm, 2.5)
            a.weights = False
            a.dashes = False
        if getattr(a, 'auto', 'balanced') != 'off':
            tuned = autotune(polylines, a)
            if tuned:
                a = apply_preset(a, tuned[a.auto])
                stats['auto'] = {k: {'straight': v['straight'], 'gap_mm': v['gap_mm'],
                                     'min_px': v['min_px'], 'lines': v['n']} for k, v in tuned.items()}
        if getattr(a, 'preview', False):
            a = run_preview(gray, polylines, a, w_mm, h_mm, tuned)
            if a is None:
                _write_json(a_out, {'cancelled': True})
                print('CANCELLED')
                return 0
        segs = postprocess_raster(polylines, a, stats)

    if getattr(a, 'sketch', False) and used == 'raster':
        g_paper = float(getattr(a, 'grid_mm', 0.0)) / max(1e-9, a.source_scale)
        segs = sketchify(segs, g_paper)
        stats['sketch'] = True

    # ---- apply source scale (paper -> drawn size) ---------------------------
    S = a.source_scale
    lines = [[round(s[0] * S, 3), round(s[1] * S, 3), round(s[2] * S, 3), round(s[3] * S, 3), s[4], s[5]]
             for s in segs]
    # true arcs (raster tracing): start, a point on the arc, end - in drawn mm
    arcs = []
    src_arcs = (getattr(trace_raster, 'ctx', None) or {}).get('arcs', []) if used == 'raster'         else getattr(extract_vector, 'arcs', [])
    for r_ in src_arcs:
        arcs.append([round(v * S, 3) for v in r_[:6]] + [int(r_[6]), int(r_[7])])
    def _poly(pts):
        return [[round(x * S, 3), round(y * S, 3)] for x, y in pts]

    out_regions = []
    for r in regions:
        o = {'p': _poly(r['p'])}
        if r.get('holes'):
            o['holes'] = [_poly(hp) for hp in r['holes']]
        if r.get('hatch'):
            o['hatch'] = r['hatch']
        out_regions.append(o)
    out_dims = []
    for c in chains:
        out_dims.append({
            'axis': c['axis'], 'c': round(c['c'] * S, 3),
            'ts': [round(t * S, 3) for t in c['ts']], 'values': c['values'],
            'texts': [{'x': round(t['x'] * S, 3), 'y': round(t['y'] * S, 3), 't': t['t'], 'h': round(t['h'], 3),
                       'font': t.get('font', ''), 'bold': bool(t.get('bold'))}
                      for t in c['texts']],
            'gfx': [[round(g[0] * S, 3), round(g[1] * S, 3), round(g[2] * S, 3), round(g[3] * S, 3), g[4], g[5]]
                    for g in c['gfx']]})
    if out_dims and stats.get('dim_scale'):
        stats['dim_note'] = ''
        if abs(S / stats['dim_scale'] - 1.0) > 0.03:
            stats['dim_note'] = ('The dimension numbers on this sheet match a drawing scale of 1:%g, but '
                                 'the source scale used was 1:%g, so Revit will measure %g mm where the '
                                 'sheet says 1 unit. Set "Source is drawn at scale" to %g.'
                                 % (stats['dim_scale'], S, S / stats['dim_scale'], round(stats['dim_scale'], 2)))
    out_texts = [{'x': round(t['x'] * S, 3), 'y': round(t['y'] * S, 3), 't': t['t'], 'h': round(t['h'], 3),
                  'font': t.get('font', ''), 'bold': bool(t.get('bold'))}
                 for t in texts]

    stats.update({'lines': len(lines), 'arcs': len(arcs), 'regions': len(out_regions), 'texts': len(out_texts)})
    _write_json(a.out, {
        'version': 1,
        'mode_used': used,
        'source_scale': S,
        'width_mm': round(w_mm * S, 3),
        'height_mm': round(h_mm * S, 3),
        'lines': lines,
        'arcs': arcs,
        'regions': out_regions,
        'dimensions': out_dims,
        'texts': out_texts,
        'underlay': a.underlay if (a.underlay and os.path.exists(a.underlay)) else '',
        'stats': stats,
    })
    print('OK %s lines=%d arcs=%d regions=%d texts=%d' % (used, len(lines), len(arcs), len(out_regions), len(out_texts)))
    return 0


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(description='Detail Tracer engine')
    sub = p.add_subparsers(dest='cmd', required=True)

    def common(sp):
        sp.add_argument('--out', required=True)

    sp = sub.add_parser('selfcheck')
    common(sp)

    sp = sub.add_parser('pick')
    common(sp)
    sp.add_argument('--input', required=True)
    sp.add_argument('--page', type=int, default=1)
    sp.add_argument('--dpi', type=float, default=150.0)
    sp.add_argument('--area', action='store_true', help='drag a rectangle instead of picking two points')
    sp.add_argument('--photo', action='store_true', help='show the picture after photo clean-up')
    sp.add_argument('--crop', default='', help='x0,y0,x1,y1 fractions: the area already chosen')

    sp = sub.add_parser('trace')
    common(sp)
    sp.add_argument('--input', required=True)
    sp.add_argument('--page', type=int, default=1)
    sp.add_argument('--dpi', type=float, default=200.0, help='resolution of raster input / render')
    sp.add_argument('--source-scale', type=float, default=1.0,
                    help='source was drawn at 1:N  -> geometry is multiplied by N')
    sp.add_argument('--mode', choices=['auto', 'vector', 'raster'], default='auto')
    sp.add_argument('--simplify-mm', type=float, default=0.20)
    sp.add_argument('--min-length-mm', type=float, default=1.0)
    sp.add_argument('--snap-mm', type=float, default=0.5)
    sp.add_argument('--ortho-deg', type=float, default=2.0)
    sp.add_argument('--sketch', action='store_true',
                    help='hand sketch: wider straightening, one line weight, square corners, grid')
    sp.add_argument('--grid-mm', type=float, default=0.0,
                    help='sketch: snap line ends to this grid (drawn mm, 0 = off)')
    sp.add_argument('--photo', action='store_true',
                    help='picture: flatten perspective, straighten tilt, even out shadows first')
    sp.add_argument('--crop', default='', help='x0,y0,x1,y1 fractions of the picture: trace only this area')
    sp.add_argument('--ai', action='store_true',
                    help='raster: let an AI vision model read the lettering (needs an API key)')
    sp.add_argument('--ai-provider', default='', choices=['', 'anthropic', 'openai', 'gemini'],
                    help='which AI to use with --ai (default: the one saved in ai.json)')
    sp.add_argument('--auto', choices=['off', 'detailed', 'balanced', 'clean'], default='balanced',
                    help='raster: pick straighten / gap / min-length automatically')
    sp.add_argument('--preview', action='store_true',
                    help='raster only: open an interactive preview with sliders before finishing')
    sp.add_argument('--min-px', type=float, default=-1.0,
                    help='minimum final line length in SOURCE pixels (overrides the mm cap)')
    sp.add_argument('--straight', type=float, default=1.2,
                    help='percent of a path length it may wobble and still become ONE straight line')
    sp.add_argument('--threshold', choices=['otsu', 'adaptive'], default='otsu')
    sp.add_argument('--invert', choices=['auto', 'yes', 'no'], default='auto')
    sp.add_argument('--max-dim', type=int, default=5000)
    sp.add_argument('--gap-mm', type=float, default=1.5,
                    help='raster: bridge gaps up to this long between collinear pieces')
    sp.add_argument('--text-mm', type=float, default=3.0,
                    help='raster: blobs smaller than a character of this height are ignored')
    sp.add_argument('--debug-dir', default='', help='save bw.png / skeleton.png here')
    sp.add_argument('--ignore-text', action='store_true')
    sp.add_argument('--dashes', action='store_true')
    sp.add_argument('--no-faint', dest='faint', action='store_false',
                    help='raster: do not look for faint light-grey thin lines')
    sp.add_argument('--no-arcs', dest='arcs', action='store_false',
                    help='raster: keep curves as short straight segments instead of true arcs')
    sp.add_argument('--text', action='store_true')
    sp.add_argument('--regions', action='store_true')
    sp.add_argument('--hatch', action='store_true',
                    help='vector PDF: turn groups of hatch lines into filled regions')
    sp.add_argument('--dims', action='store_true',
                    help='vector PDF: turn dimension lines + numbers into Revit dimensions')
    sp.add_argument('--weights', action='store_true')
    sp.add_argument('--underlay', default='')
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == 'selfcheck':
            return cmd_selfcheck(a)
        if a.cmd == 'pick':
            return cmd_pick(a)
        return cmd_trace(a)
    except Exception as e:                              # noqa
        import traceback
        traceback.print_exc()
        try:
            _write_json(a.out, {'error': str(e)})
        except Exception:
            pass
        return 1


if __name__ == '__main__':
    sys.exit(main())
