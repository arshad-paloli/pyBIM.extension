# -*- coding: utf-8 -*-
"""
Revit-side builder: creates the drafting view and draws the traced geometry
as native Revit elements (detail lines, filled regions, text notes, image).

Everything here must be called INSIDE an open transaction.
All incoming coordinates are millimetres; Revit wants decimal feet.
"""
import re
from System.Collections.Generic import List
from pyrevit import DB

MM_TO_FT = 1.0 / 304.8


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------------------
# views
# ---------------------------------------------------------------------------

def _clean_name(name):
    # Revit forbids  \ : { } [ ] | ; < > ? ` ~  in view names
    name = re.sub(r'[\\:{}\[\]|;<>?`~]', '-', name or '').strip()
    return name or 'Traced Detail'


def unique_view_name(doc, wanted):
    taken = set()
    for v in DB.FilteredElementCollector(doc).OfClass(DB.View):
        try:
            taken.add(v.Name)
        except Exception:
            pass
    base = _clean_name(wanted)
    name, n = base, 1
    while name in taken:
        n += 1
        name = u'%s (%d)' % (base, n)
    return name


def create_drafting_view(doc, name, scale):
    vft = None
    for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
        if t.ViewFamily == DB.ViewFamily.Drafting:
            vft = t
            break
    if vft is None:
        raise Exception('No Drafting View type exists in this project.')
    view = DB.ViewDrafting.Create(doc, vft.Id)
    view.Scale = int(scale)
    view.Name = unique_view_name(doc, name)
    return view


# ---------------------------------------------------------------------------
# line styles / types
# ---------------------------------------------------------------------------

def get_line_styles(doc):
    """{style name: GraphicsStyle} for every subcategory of Lines."""
    styles = {}
    cat = doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Lines)
    for sub in cat.SubCategories:
        try:
            gs = sub.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
            if gs is not None:
                styles[sub.Name] = gs
        except Exception:
            pass
    return styles


def guess_style(styles, *word_sets):
    """First style name containing all words of the first matching word set."""
    for words in word_sets:
        for name in sorted(styles):
            low = name.lower()
            if all(w in low for w in words):
                return name
    return None


def solid_region_type(doc):
    """A FilledRegionType with a solid foreground pattern (prefer 'black')."""
    best = None
    for t in DB.FilteredElementCollector(doc).OfClass(DB.FilledRegionType):
        try:
            fpe = doc.GetElement(t.ForegroundPatternId)
            if fpe is None or not fpe.GetFillPattern().IsSolidFill:
                continue
            name = DB.Element.Name.GetValue(t).lower()
        except Exception:
            continue
        if 'black' in name:
            return t
        if best is None:
            best = t
    return best


# ---------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------

def draw_lines(doc, view, lines, style_by_weight, dash_style=None, progress=None):
    """lines: [[x1,y1,x2,y2,weight,dashed], ...] in mm.
    style_by_weight: {0: GraphicsStyle|None, 1: ..., 2: ...}
    progress(i, total) -> False to cancel."""
    tol = doc.Application.ShortCurveTolerance * 1.01
    total = len(lines)
    created = skipped = failed = 0
    for i, s in enumerate(lines):
        if progress is not None and i % 100 == 0:
            if progress(i, total) is False:
                raise Cancelled()
        p1 = DB.XYZ(s[0] * MM_TO_FT, s[1] * MM_TO_FT, 0.0)
        p2 = DB.XYZ(s[2] * MM_TO_FT, s[3] * MM_TO_FT, 0.0)
        if p1.DistanceTo(p2) <= tol:
            skipped += 1
            continue
        try:
            dc = doc.Create.NewDetailCurve(view, DB.Line.CreateBound(p1, p2))
            gs = dash_style if (s[5] and dash_style is not None) else style_by_weight.get(int(s[4]))
            if gs is not None:
                dc.LineStyle = gs
            created += 1
        except Exception:
            failed += 1
    return created, skipped, failed


def draw_arcs(doc, view, arcs, style_by_weight, dash_style=None):
    """True circular arcs. arcs: [[x1,y1,xm,ym,x2,y2,weight,dashed], ...] in mm
    (start, a point ON the arc, end). If Revit refuses an arc (degenerate / too small)
    it is drawn as two straight lines through the same three points instead.
    Returns (created, skipped, fell_back)."""
    tol = doc.Application.ShortCurveTolerance * 1.01
    created = skipped = fell_back = 0
    for s in arcs:
        p1 = DB.XYZ(s[0] * MM_TO_FT, s[1] * MM_TO_FT, 0.0)
        pm = DB.XYZ(s[2] * MM_TO_FT, s[3] * MM_TO_FT, 0.0)
        p2 = DB.XYZ(s[4] * MM_TO_FT, s[5] * MM_TO_FT, 0.0)
        if p1.DistanceTo(pm) <= tol or pm.DistanceTo(p2) <= tol:
            skipped += 1
            continue
        gs = dash_style if (len(s) > 7 and s[7] and dash_style is not None) else style_by_weight.get(int(s[6]))
        try:
            dc = doc.Create.NewDetailCurve(view, DB.Arc.Create(p1, p2, pm))
            if gs is not None:
                dc.LineStyle = gs
            created += 1
        except Exception:
            try:
                for a_, b_ in ((p1, pm), (pm, p2)):
                    dc = doc.Create.NewDetailCurve(view, DB.Line.CreateBound(a_, b_))
                    if gs is not None:
                        dc.LineStyle = gs
                fell_back += 1
            except Exception:
                skipped += 1
    return created, skipped, fell_back


def _loop(doc, pts_mm, tol):
    """CurveLoop from [(x, y) mm] or None when it is too small."""
    pts = []
    for x, y in pts_mm:
        p = DB.XYZ(x * MM_TO_FT, y * MM_TO_FT, 0.0)
        if not pts or p.DistanceTo(pts[-1]) > tol:
            pts.append(p)
    if len(pts) > 2 and pts[0].DistanceTo(pts[-1]) <= tol:
        pts.pop()
    if len(pts) < 3:
        return None
    curves = List[DB.Curve]()
    for i in range(len(pts)):
        curves.Add(DB.Line.CreateBound(pts[i], pts[(i + 1) % len(pts)]))
    return DB.CurveLoop.Create(curves)


def _pattern_by_words(doc, words):
    """A drafting fill pattern whose name contains all `words` (case-insensitive)."""
    best = None
    for fpe in DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement):
        try:
            fp = fpe.GetFillPattern()
            if fp.IsSolidFill or fp.Target != DB.FillPatternTarget.Drafting:
                continue
            low = fpe.Name.lower()
        except Exception:
            continue
        if all(w in low for w in words):
            return fpe
        if best is None and 'diagonal' in low:
            best = fpe
    return None


def hatch_region_type(doc, angle, base_type, cache):
    """A FilledRegionType with a drafting hatch whose lines run at `angle` degrees
    (0..180, counter-clockwise from the x axis). Created once, reused afterwards."""
    if 20.0 <= angle <= 70.0:
        key, words = 'up', ('diagonal', 'up')
    elif 110.0 <= angle <= 160.0:
        key, words = 'down', ('diagonal', 'down')
    elif angle < 20.0 or angle > 160.0:
        key, words = 'horizontal', ('horizontal',)
    else:
        key, words = 'vertical', ('vertical',)
    if key in cache:
        return cache[key]
    name = 'Detail Tracer hatch - ' + key
    found = None
    for t in DB.FilteredElementCollector(doc).OfClass(DB.FilledRegionType):
        try:
            if DB.Element.Name.GetValue(t) == name:
                found = t
                break
        except Exception:
            pass
    if found is None:
        fpe = _pattern_by_words(doc, words)
        if fpe is None or base_type is None:
            cache[key] = None
            return None
        found = base_type.Duplicate(name)
        found = doc.GetElement(found) if isinstance(found, DB.ElementId) else found
        found.ForegroundPatternId = fpe.Id
        try:
            found.ForegroundPatternColor = DB.Color(0, 0, 0)
        except Exception:
            pass
    cache[key] = found
    return found


def draw_regions(doc, view, regions, region_type, invisible_style=None):
    """Filled regions. Regions with a 'hatch' entry get a drafting hatch type at the matching
    angle; the others use `region_type` (solid). Returns (created, failed)."""
    tol = doc.Application.ShortCurveTolerance * 1.01
    ok = failed = 0
    cache = {}
    base = region_type
    if base is None:
        for t in DB.FilteredElementCollector(doc).OfClass(DB.FilledRegionType):
            base = t
            break
    for r in regions:
        try:
            rtype = region_type
            if r.get('hatch'):
                rtype = hatch_region_type(doc, float(r['hatch'].get('angle', 45.0)), base, cache) or region_type
            if rtype is None:
                failed += 1
                continue
            outer = _loop(doc, r['p'], tol)
            if outer is None:
                failed += 1
                continue
            loops = List[DB.CurveLoop]()
            loops.Add(outer)
            for hp in r.get('holes') or []:
                hl = _loop(doc, hp, tol)
                if hl is not None:
                    loops.Add(hl)
            fr = DB.FilledRegion.Create(doc, rtype.Id, view.Id, loops)
            if invisible_style is not None:
                try:
                    fr.SetLineStyleId(invisible_style.Id)       # the drawn wall lines already show the edge
                except Exception:
                    pass
            ok += 1
        except Exception:
            failed += 1
    return ok, failed


def _dimension_type(doc, base_id, size_ft, font, bold, cache):
    """A DimensionType (copy of the default) whose text has this paper size / font."""
    key = (round(size_ft * 304.8, 2), font, bool(bold))
    if key in cache:
        return cache[key]
    base = doc.GetElement(base_id)
    name = u'Detail Tracer dim %.2f mm %s%s' % (key[0], font or 'default', ' bold' if bold else '')
    found = None
    for t in DB.FilteredElementCollector(doc).OfClass(DB.DimensionType):
        try:
            if DB.Element.Name.GetValue(t) == name:
                found = t
                break
        except Exception:
            pass
    if found is None:
        found = base.Duplicate(name)
        found = doc.GetElement(found) if isinstance(found, DB.ElementId) else found
        found.get_Parameter(DB.BuiltInParameter.TEXT_SIZE).Set(size_ft)
        if font:
            try:
                found.get_Parameter(DB.BuiltInParameter.TEXT_FONT).Set(font)
            except Exception:
                pass
        try:
            found.get_Parameter(DB.BuiltInParameter.TEXT_STYLE_BOLD).Set(1 if bold else 0)
        except Exception:
            pass
    cache[key] = found
    return found


def draw_dimensions(doc, view, chains, ref_style=None, ref_half_mm=1.5, text_ratio=None):
    """One REAL Revit dimension string per chain. Each tick position becomes a tiny
    reference detail line (put in `ref_style`, normally 'Invisible lines') and a dimension
    is made across all of them, so the value Revit shows is the measured distance.
    Returns (created_chains, failed_chains)."""
    ok, failed = 0, []
    dim_types = {}
    for ch in chains:
        ts = ch['ts']
        if len(ts) < 2:
            failed.append(ch)
            continue
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            refs = DB.ReferenceArray()
            e = ref_half_mm
            c = ch['c']
            for t in ts:
                if ch['axis'] == 'h':
                    a, b = (t, c - e), (t, c + e)
                else:
                    a, b = (c - e, t), (c + e, t)
                ln = DB.Line.CreateBound(DB.XYZ(a[0] * MM_TO_FT, a[1] * MM_TO_FT, 0.0),
                                         DB.XYZ(b[0] * MM_TO_FT, b[1] * MM_TO_FT, 0.0))
                dc = doc.Create.NewDetailCurve(view, ln)
                if ref_style is not None:
                    dc.LineStyle = ref_style
                refs.Append(dc.GeometryCurve.Reference)
            if ch['axis'] == 'h':
                p1, p2 = (ts[0], c), (ts[-1], c)
            else:
                p1, p2 = (c, ts[0]), (c, ts[-1])
            dim_line = DB.Line.CreateBound(DB.XYZ(p1[0] * MM_TO_FT, p1[1] * MM_TO_FT, 0.0),
                                           DB.XYZ(p2[0] * MM_TO_FT, p2[1] * MM_TO_FT, 0.0))
            dim = doc.Create.NewDimension(view, dim_line, refs)
            if dim is None:
                raise Exception('no dimension returned')
            if text_ratio and ch.get('texts') and ch['texts'][0].get('h'):
                try:                                    # numbers at the size / font of the original sheet
                    t0 = ch['texts'][0]
                    size_ft = max(0.2, t0['h'] * CAP_HEIGHT * text_ratio) / 304.8
                    base_id = dim.DimensionType.Id
                    dim.DimensionType = _dimension_type(
                        doc, base_id, size_ft, _revit_font(t0.get('font')),
                        bool(t0.get('bold')), dim_types)
                except Exception:
                    pass
            sub.Commit()
            ok += 1
        except Exception:
            try:
                sub.RollBack()
            except Exception:
                pass
            failed.append(ch)
    return ok, failed


CAP_HEIGHT = 0.72          # Revit "text size" is the capital-letter height; a PDF font size is the em


def _revit_font(name):
    """Closest font that normally exists on a Windows + Office PC, or None (keep the type's font)."""
    low = (name or '').lower()
    if 'black' in low:
        return 'Arial Black'
    if 'condens' in low or 'narrow' in low:
        return 'Arial Narrow'
    if 'arial' in low or 'helvet' in low or 'swiss' in low:
        return 'Arial'
    return None


def _text_type(doc, base, size_ft, font, bold, cache):
    """A TextNoteType with exactly this size (paper feet), font and weight. Made once, reused."""
    key = (round(size_ft * 304.8, 2), font, bool(bold))
    if key in cache:
        return cache[key]
    name = u'Detail Tracer %.2f mm %s%s' % (key[0], font or 'default', ' bold' if bold else '')
    found = None
    for t in DB.FilteredElementCollector(doc).OfClass(DB.TextNoteType):
        try:
            if DB.Element.Name.GetValue(t) == name:
                found = t
                break
        except Exception:
            pass
    if found is None:
        found = base.Duplicate(name)
        found = doc.GetElement(found) if isinstance(found, DB.ElementId) else found
        found.get_Parameter(DB.BuiltInParameter.TEXT_SIZE).Set(size_ft)
        if font:
            try:
                found.get_Parameter(DB.BuiltInParameter.TEXT_FONT).Set(font)
            except Exception:
                pass
        try:
            found.get_Parameter(DB.BuiltInParameter.TEXT_STYLE_BOLD).Set(1 if bold else 0)
        except Exception:
            pass
    cache[key] = found
    return found


def draw_texts(doc, view, texts, view_scale, source_scale=1.0):
    """Text notes at the size, font and weight of the original (when the PDF says so).
    `h` is the font size on the original PAPER in mm; the drawing is drawn at source_scale
    inside a view of 1:view_scale, so the paper size here is h * source_scale / view_scale."""
    type_id = doc.GetDefaultElementTypeId(DB.ElementTypeGroup.TextNoteType)
    if type_id is None or type_id == DB.ElementId.InvalidElementId:
        return 0, len(texts)
    base = doc.GetElement(type_id)
    ratio = float(source_scale) / float(view_scale)
    cache = {}
    ok = failed = 0
    for t in texts:
        try:
            tid = type_id
            lift = 0.0
            if t.get('h'):
                size_ft = max(0.2, t['h'] * CAP_HEIGHT * ratio) / 304.8       # paper size of the note
                bold = bool(t.get('bold')) or 'bold' in (t.get('font') or '').lower()
                tid = _text_type(doc, base, size_ft, _revit_font(t.get('font')), bold, cache).Id
                lift = size_ft * float(view_scale)                          # model height of the capitals
            pos = DB.XYZ(t['x'] * MM_TO_FT, t['y'] * MM_TO_FT + lift, 0.0)  # PDF gives the baseline
            DB.TextNote.Create(doc, view.Id, pos, t['t'], tid)
            ok += 1
        except Exception:
            failed += 1
    return ok, failed


def place_underlay(doc, view, image_path, width_mm, height_mm):
    """Drop the source picture into the view at real size (lower-left at 0,0)."""
    opts = DB.ImageTypeOptions(image_path, False, DB.ImageTypeSource.Import)
    img_type = DB.ImageType.Create(doc, opts)
    w_ft = width_mm * MM_TO_FT
    h_ft = height_mm * MM_TO_FT
    # Place by CENTRE at the middle of the target rectangle (0,0)-(w,h), then resize.
    # A resize keeps the centre fixed, so the corners land exactly where the traced
    # lines expect them, with no measuring needed.
    place = DB.ImagePlacementOptions(DB.XYZ(w_ft / 2.0, h_ft / 2.0, 0.0), DB.BoxPlacement.Center)
    inst = DB.ImageInstance.Create(doc, view, img_type.Id, place)
    info = []
    mm = lambda v: round(v * 304.8, 1)
    try:
        doc.Regenerate()
        b0 = inst.get_BoundingBox(view)
        info.append('native: size %s x %s mm, bbox min=(%s,%s) max=(%s,%s), placed centre at (%s,%s)' % (
            mm(inst.Width), mm(inst.Height), mm(b0.Min.X), mm(b0.Min.Y), mm(b0.Max.X), mm(b0.Max.Y),
            mm(w_ft / 2.0), mm(h_ft / 2.0)))
    except Exception as e:
        info.append('native read error: %s' % e)
    try:
        inst.LockProportions = False
    except Exception:
        pass
    inst.Width = w_ft
    inst.Height = h_ft
    try:
        info.append('Revit reports image size %s x %s mm (asked %s x %s)' % (
            mm(inst.Width), mm(inst.Height), mm(w_ft), mm(h_ft)))
    except Exception:
        pass
    # The exact position is verified and corrected by fix_underlay() in a LATER
    # transaction, once Revit has committed (and really placed) the resized picture.
    return inst, info


def fix_underlay(doc, view, inst_id, width_mm, height_mm):
    """Run in a LATER transaction (after the picture was created and committed):
    re-measure where Revit really settled the picture and move it onto the target
    rectangle (0,0)-(w,h). Returns debug lines."""
    info = []
    mm = lambda v: round(v * 304.8, 1)
    w_ft, h_ft = width_mm * MM_TO_FT, height_mm * MM_TO_FT
    inst = doc.GetElement(inst_id)
    if inst is None:
        return ['fix: image not found']
    for n in range(3):
        try:
            doc.Regenerate()
            bb = inst.get_BoundingBox(view)
        except Exception as e:
            info.append('fix: bbox error %s' % e)
            break
        if bb is None:
            info.append('fix: bbox is None')
            break
        info.append('after commit pass %d: min=(%s,%s) max=(%s,%s) mm, wanted (0,0)-(%s,%s)' % (
            n, mm(bb.Min.X), mm(bb.Min.Y), mm(bb.Max.X), mm(bb.Max.Y), mm(w_ft), mm(h_ft)))
        dx, dy = -bb.Min.X, -bb.Min.Y
        if abs(dx) < 1e-4 and abs(dy) < 1e-4:
            break
        try:
            DB.ElementTransformUtils.MoveElement(doc, inst.Id, DB.XYZ(dx, dy, 0.0))
        except Exception as e:
            info.append('fix: move error %s' % e)
            break
    return info
