# -*- coding: utf-8 -*-
import clr
import math
import System
import System.Diagnostics
from System.Collections.Generic import List
from pyrevit import revit, DB, forms
import pybim_theme
from pybim_compat import element_id_value
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent
import traceback
import os
import csv

# Load the external UI definition (kept alongside this script as ui.xaml)
xaml_file = os.path.join(os.path.dirname(__file__), "ui.xaml")


def build_clash_rows(clashes):
    """Flattens ClashItem objects into plain dict rows for reporting."""
    rows = []
    for c in clashes:
        mep_cat = c.mep.Category.Name if c.mep.Category else "Unknown"
        obs_cat = c.struct.Category.Name if c.struct.Category else "Unknown"
        link_instance = getattr(c, 'link_instance', None)
        source = link_instance.Name.split(':')[0].strip() if link_instance else "This Model"
        rows.append({
            "mep_category": mep_cat,
            "mep_id": str(c.mep.Id),
            "clash_category": obs_cat,
            "clash_id": str(c.struct.Id),
            "source": source,
            "description": c.Name,
        })
    return rows


def export_clashes_csv(rows, path):
    """Writes a CSV report that opens directly in Excel."""
    with open(path, "wb") as f:
        writer = csv.writer(f)
        writer.writerow(["MEP Category", "MEP Element Id", "Clashing Category", "Clashing Element Id", "Source", "Description"])
        for r in rows:
            writer.writerow([r["mep_category"], r["mep_id"], r["clash_category"], r["clash_id"], r["source"], r["description"]])


def export_clashes_html(rows, path, title="Active View Clash Report"):
    """Writes a styled HTML report. Also used as the source for the PDF option
    (via the browser's native Print > Save as PDF), since IronPython has no
    built-in PDF writer."""
    parts = []
    parts.append("<html><head><meta charset='utf-8'><title>{}</title>".format(title))
    parts.append(
        "<style>"
        "body{font-family:'Segoe UI',Arial,sans-serif;background:#EEF2F7;margin:24px;color:#2D3748;}"
        "h1{color:#2563EB;font-size:20px;} .meta{color:#94A3B8;font-size:12px;margin-bottom:18px;}"
        "table{border-collapse:collapse;width:100%;background:#fff;border-radius:8px;overflow:hidden;"
        "box-shadow:0 2px 8px rgba(148,163,184,0.25);}"
        "th,td{padding:10px 14px;text-align:left;border-bottom:1px solid #E2E8F0;font-size:13px;}"
        "th{background:#F1F5F9;color:#4A5568;} tr:nth-child(even){background:#F8FAFC;}"
        "footer{margin-top:20px;font-size:11px;color:#94A3B8;}"
        "</style></head><body>"
    )
    parts.append("<h1>{}</h1>".format(title))
    parts.append("<div class='meta'>Generated: {}</div>".format(System.DateTime.Now.ToString("yyyy-MM-dd HH:mm")))
    parts.append(
        "<table><tr><th>MEP Category</th><th>MEP Id</th><th>Clashing Category</th>"
        "<th>Clashing Id</th><th>Source</th><th>Description</th></tr>"
    )
    for r in rows:
        parts.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                r["mep_category"], r["mep_id"], r["clash_category"], r["clash_id"], r["source"], r["description"]
            )
        )
    parts.append("</table><footer>pyBIM &middot; Smart Rerouter &middot; created by Arshad Paloli</footer></body></html>")

    content = "".join(parts)
    with open(path, "w") as f:
        f.write(content)


def print_html_report(path):
    """Loads the HTML report in a hidden IE WebBrowser control and triggers
    the native Windows print dialog once it finishes rendering, so the user
    can pick 'Microsoft Print to PDF' as the printer and save straight to
    .pdf. This is IronPython's only realistic route to a print dialog since
    there's no bundled PDF writer."""
    clr.AddReference("System.Windows.Forms")
    from System.Windows.Forms import Form, WebBrowser, DockStyle, FormWindowState, FormBorderStyle

    host_form = Form()
    host_form.ShowInTaskbar = False
    host_form.FormBorderStyle = FormBorderStyle.FixedToolWindow
    host_form.WindowState = FormWindowState.Minimized
    host_form.Width = 1
    host_form.Height = 1

    browser = WebBrowser()
    browser.Dock = DockStyle.Fill
    host_form.Controls.Add(browser)

    def _on_document_completed(sender, args):
        try:
            browser.ShowPrintDialog()
        except:
            pass
        host_form.Close()

    browser.DocumentCompleted += _on_document_completed
    browser.Navigate(path)
    host_form.ShowDialog()


class RerouteFailurePreprocessor(DB.IFailuresPreprocessor):
    """Intercepts Revit's native error popups during the transaction."""
    def __init__(self):
        self.failed = False
        
    def PreprocessFailures(self, failuresAccessor):
        failures = failuresAccessor.GetFailureMessages()
        if failures.Count == 0:
            return DB.FailureProcessingResult.Continue
            
        resolution_attempted = False
        
        for failure in failures:
            severity = failure.GetSeverity()
            
            if severity == DB.FailureSeverity.Warning:
                failuresAccessor.DeleteWarning(failure)
                
            elif severity == DB.FailureSeverity.Error:
                if failuresAccessor.HasResolutions(failure):
                    failuresAccessor.ResolveFailure(failure)
                    resolution_attempted = True
                else:
                    self.failed = True
                    return DB.FailureProcessingResult.ProceedWithRollBack
                    
        if resolution_attempted:
            return DB.FailureProcessingResult.ProceedWithResolution
            
        return DB.FailureProcessingResult.Continue


class ClashItem(object):
    def __init__(self, mep_el, obstacle_el, link_instance=None):
        self.mep = mep_el
        self.struct = obstacle_el
        self.link_instance = link_instance  # RevitLinkInstance if obstacle_el lives in a linked model, else None

        mep_cat = mep_el.Category.Name if mep_el.Category else "Unknown"
        obs_cat = obstacle_el.Category.Name if obstacle_el.Category else "Unknown"

        if link_instance:
            link_name = link_instance.Name.split(':')[0].strip()
            self.Name = "{} [{}] vs {} - {} [{}]".format(mep_cat, mep_el.Id, link_name, obs_cat, obstacle_el.Id)
        else:
            self.Name = "{} [{}] vs {} [{}]".format(mep_cat, mep_el.Id, obs_cat, obstacle_el.Id)

class FittingItem(object):
    def __init__(self, symbol, is_pref=False):
        self.symbol = symbol
        if symbol is None:
            self.Name = "Auto (Use Default Routing Preference)"
            return
            
        fam_name = "Unknown Family"
        sym_name = "Unknown Type"
        
        try:
            fam_param = symbol.get_Parameter(DB.BuiltInParameter.ALL_MODEL_FAMILY_NAME)
            if fam_param and fam_param.AsString(): fam_name = fam_param.AsString()
            elif hasattr(symbol, "Family") and symbol.Family: fam_name = symbol.Family.Name
        except: pass
            
        try:
            type_param = symbol.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
            sym_param = symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
            
            if type_param and type_param.AsString(): sym_name = type_param.AsString()
            elif sym_param and sym_param.AsString(): sym_name = sym_param.AsString()
            elif hasattr(symbol, "Name") and symbol.Name: sym_name = symbol.Name
            else: sym_name = DB.Element.Name.GetValue(symbol)
        except: pass
            
        prefix = "[Pref] " if is_pref else ""
        self.Name = "{}{} - {}".format(prefix, fam_name, sym_name)

def get_element_elbows(doc, mep_el):
    fittings = [FittingItem(None)]
    
    mep_type = doc.GetElement(mep_el.GetTypeId())
    if hasattr(mep_type, "RoutingPreferenceManager"):
        rpm = mep_type.RoutingPreferenceManager
        rule_count = rpm.GetNumberOfRules(DB.RoutingPreferenceRuleGroupType.Elbows)
        for i in range(rule_count):
            rule = rpm.GetRule(DB.RoutingPreferenceRuleGroupType.Elbows, i)
            symbol = doc.GetElement(rule.MEPPartId)
            if symbol: fittings.append(FittingItem(symbol, is_pref=True))
    
    cats = List[DB.BuiltInCategory]()
    if isinstance(mep_el, DB.Plumbing.Pipe): cats.Add(DB.BuiltInCategory.OST_PipeFitting)
    elif isinstance(mep_el, DB.Mechanical.Duct): cats.Add(DB.BuiltInCategory.OST_DuctFitting)
        
    if cats.Count > 0:
        filter = DB.ElementMulticategoryFilter(cats)
        symbols = DB.FilteredElementCollector(doc).WherePasses(filter).WhereElementIsElementType().ToElements()
        for sym in symbols:
            try:
                if hasattr(sym, "Family") and sym.Family:
                    part_type = sym.Family.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
                    if part_type and part_type.AsInteger() == int(DB.PartType.Elbow):
                        if not any(f.symbol and f.symbol.Id == sym.Id for f in fittings):
                            fittings.append(FittingItem(sym))
            except: pass
                
    return fittings

def get_offset_vector(curve, direction):
    line_dir = curve.Direction
    z_axis = DB.XYZ.BasisZ
    if direction == "Top": return z_axis
    elif direction == "Bottom": return -z_axis
    elif direction == "Left": return z_axis.CrossProduct(line_dir).Normalize()
    elif direction == "Right": return line_dir.CrossProduct(z_axis).Normalize()
    return z_axis

def get_closest_connector(mep_element, point):
    closest_conn = None
    min_dist = float('inf')
    if hasattr(mep_element, "ConnectorManager") and mep_element.ConnectorManager:
        for conn in mep_element.ConnectorManager.Connectors:
            dist = conn.Origin.DistanceTo(point)
            if dist < min_dist:
                min_dist = dist
                closest_conn = conn
    return closest_conn

def create_elbow(doc, el1, el2, intersection_pt, fitting_symbol=None):
    conn1 = get_closest_connector(el1, intersection_pt)
    conn2 = get_closest_connector(el2, intersection_pt)
    if conn1 and conn2:
        fitting = doc.Create.NewElbowFitting(conn1, conn2)
        if fitting and fitting_symbol:
            if not fitting_symbol.IsActive:
                fitting_symbol.Activate()
                doc.Regenerate()
            fitting.ChangeTypeId(fitting_symbol.Id)
        return fitting
    return None

def duplicate_mep(doc, original_el, new_curve):
    copied_ids = DB.ElementTransformUtils.CopyElement(doc, original_el.Id, DB.XYZ.Zero)
    for cid in copied_ids:
        copied_el = doc.GetElement(cid)
        copied_el.Location.Curve = new_curve
        return copied_el
    return None

def attempt_reroute(doc, clash_item, fitting_symbol, clearance, reroute_clearance, direction):
    mep_el = clash_item.mep
    clash = clash_item.struct
    mep_curve = mep_el.Location.Curve
    
    t = DB.Transaction(doc, "Reroute Selected MEP Clash")
    t.Start()
    
    options = t.GetFailureHandlingOptions()
    preprocessor = RerouteFailurePreprocessor()
    options.SetFailuresPreprocessor(preprocessor)
    options.SetClearAfterRollback(True) 
    t.SetFailureHandlingOptions(options)
    
    try:
        struct_bb = clash.get_BoundingBox(None)
        if not struct_bb:
            t.RollBack()
            return False

        # If the obstacle lives in a linked model, its bounding box comes
        # back in the LINK's local coordinate system, not the host doc's -
        # every corner needs transforming into host space before it can be
        # compared against mep_curve (which is already in host coordinates).
        link_instance = getattr(clash_item, 'link_instance', None)
        link_transform = link_instance.GetTotalTransform() if link_instance else None

        def _to_host(pt):
            return link_transform.OfPoint(pt) if link_transform else pt

        pt_clash_center = _to_host((struct_bb.Min + struct_bb.Max) / 2.0)
        proj_result = mep_curve.Project(pt_clash_center)
        if not proj_result:
            t.RollBack()
            return False
        proj_center = proj_result.XYZPoint
        
        corners = [
            _to_host(DB.XYZ(struct_bb.Min.X, struct_bb.Min.Y, struct_bb.Min.Z)),
            _to_host(DB.XYZ(struct_bb.Max.X, struct_bb.Min.Y, struct_bb.Min.Z)),
            _to_host(DB.XYZ(struct_bb.Min.X, struct_bb.Max.Y, struct_bb.Min.Z)),
            _to_host(DB.XYZ(struct_bb.Max.X, struct_bb.Max.Y, struct_bb.Min.Z)),
            _to_host(DB.XYZ(struct_bb.Min.X, struct_bb.Min.Y, struct_bb.Max.Z)),
            _to_host(DB.XYZ(struct_bb.Max.X, struct_bb.Min.Y, struct_bb.Max.Z)),
            _to_host(DB.XYZ(struct_bb.Min.X, struct_bb.Max.Y, struct_bb.Max.Z)),
            _to_host(DB.XYZ(struct_bb.Max.X, struct_bb.Max.Y, struct_bb.Max.Z))
        ]
        
        max_dist_along_pipe = 0.0
        max_dist_offset = 0.0
        offset_vec = get_offset_vector(mep_curve, direction)
        
        for pt in corners:
            proj = mep_curve.Project(pt)
            if proj:
                dist_along = proj.XYZPoint.DistanceTo(proj_center)
                if dist_along > max_dist_along_pipe: max_dist_along_pipe = dist_along
                
                vec_to_pt = pt - proj.XYZPoint
                dist_offset = abs(vec_to_pt.DotProduct(offset_vec))
                if dist_offset > max_dist_offset: max_dist_offset = dist_offset

        mep_radius = 0.0
        if isinstance(mep_el, DB.Plumbing.Pipe):
            param = mep_el.get_Parameter(DB.BuiltInParameter.RBS_PIPE_OUTSIDE_DIAMETER)
            if param: mep_radius = param.AsDouble() / 2.0
        elif isinstance(mep_el, DB.Mechanical.Duct):
            try:
                w = mep_el.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM).AsDouble()
                h = mep_el.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM).AsDouble()
                mep_radius = max(w, h) / 2.0
            except: pass

        break_dist = max_dist_along_pipe + mep_radius + clearance
        offset_dist = max_dist_offset + mep_radius + reroute_clearance
        
        pt_start_break = proj_center - (mep_curve.Direction * break_dist)
        pt_end_break = proj_center + (mep_curve.Direction * break_dist)
        
        pt_offset_1 = pt_start_break + (offset_vec * offset_dist)
        pt_offset_2 = pt_end_break + (offset_vec * offset_dist)
        
        line_seg_1 = DB.Line.CreateBound(mep_curve.GetEndPoint(0), pt_start_break)
        line_offset_1 = DB.Line.CreateBound(pt_start_break, pt_offset_1)
        line_main_bypass = DB.Line.CreateBound(pt_offset_1, pt_offset_2)
        line_offset_2 = DB.Line.CreateBound(pt_offset_2, pt_end_break)
        line_seg_2 = DB.Line.CreateBound(pt_end_break, mep_curve.GetEndPoint(1))
        
        mep_el.Location.Curve = line_seg_1
        
        mep_offset_1 = duplicate_mep(doc, mep_el, line_offset_1)
        mep_bypass = duplicate_mep(doc, mep_el, line_main_bypass)
        mep_offset_2 = duplicate_mep(doc, mep_el, line_offset_2)
        mep_seg_2 = duplicate_mep(doc, mep_el, line_seg_2)
        
        doc.Regenerate() 
        
        e1 = create_elbow(doc, mep_el, mep_offset_1, pt_start_break, fitting_symbol)
        e2 = create_elbow(doc, mep_offset_1, mep_bypass, pt_offset_1, fitting_symbol)
        e3 = create_elbow(doc, mep_bypass, mep_offset_2, pt_offset_2, fitting_symbol)
        e4 = create_elbow(doc, mep_offset_2, mep_seg_2, pt_end_break, fitting_symbol)
        
        if not (e1 and e2 and e3 and e4):
            t.RollBack()
            return False
            
        t.Commit()
        
        if preprocessor.failed or t.GetStatus() != DB.TransactionStatus.Committed:
            return False
            
        return True
        
    except Exception as e:
        if t.GetStatus() == DB.TransactionStatus.Started:
            t.RollBack()
        return False


# ============================================================================
# External Event Handlers
#
# The window is shown modelessly (window.Show(), not ShowDialog()) so the
# user can keep zooming/panning/orbiting the Revit view while it's open.
# That means the command's Execute() has already returned by the time any
# button/selection event fires - so none of that code can touch the Revit
# API directly anymore. Every API read/write below is routed through
# ExternalEvent.Raise() instead, which is the only safe way to reach the
# API once we're outside the command's own execution context. Same pattern
# used in the Pre-Export IFC Data Audit tool.
# ============================================================================

def build_color_override(doc, color):
    """Solid-fill + line-color override for the given DB.Color, used to
    highlight clash elements in the active view."""
    overrides = DB.OverrideGraphicSettings()
    overrides.SetProjectionLineColor(color)

    collector = DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement)
    solid_pattern = next((fp for fp in collector if fp.GetFillPattern().IsSolidFill), None)
    if solid_pattern:
        try:
            overrides.SetSurfaceForegroundPatternId(solid_pattern.Id)
            overrides.SetSurfaceForegroundPatternColor(color)
        except:
            overrides.SetProjectionFillPatternId(solid_pattern.Id)
            overrides.SetProjectionFillColor(color)

    return overrides


def apply_view_override(view, element_id, link_instance_id, overrides):
    """Applies (or, with a blank OverrideGraphicSettings, clears) a graphic
    override for an element that may live in the host document or inside a
    linked model. Overriding linked elements needs the View.SetElementOverrides
    (LinkElementId, ...) overload (Revit 2022+); on older API versions this
    silently no-ops for linked elements rather than throwing, since the
    element itself is still zoomed to and selectable in the list."""
    try:
        if link_instance_id:
            view.SetElementOverrides(DB.LinkElementId(link_instance_id, element_id), overrides)
        else:
            view.SetElementOverrides(element_id, overrides)
    except:
        pass


class ClashHighlightHandler(IExternalEventHandler):
    """Highlights the currently selected clash's MEP element (red) and its
    clashing/obstacle element (green) - the obstacle may live in the host
    document or inside a linked model - and populates the elbow-fitting
    dropdown for the MEP element."""
    def __init__(self, window):
        self.window = window

    def Execute(self, uiapp):
        window = self.window
        try:
            selected_clash = window.clash_list.SelectedItem
            if not selected_clash:
                return

            doc = selected_clash.mep.Document
            window.doc = doc

            window.fitting_combo.ItemsSource = get_element_elbows(doc, selected_clash.mep)
            window.fitting_combo.SelectedIndex = 0

            t = DB.Transaction(doc, "Highlight Clash")
            t.Start()

            # Clear whatever was highlighted for the previous selection
            clear_overrides = DB.OverrideGraphicSettings()
            if getattr(window, 'highlighted_mep_id', None):
                apply_view_override(doc.ActiveView, window.highlighted_mep_id, None, clear_overrides)
            if getattr(window, 'highlighted_obstacle_id', None):
                apply_view_override(doc.ActiveView, window.highlighted_obstacle_id,
                                     getattr(window, 'highlighted_obstacle_link_id', None), clear_overrides)

            mep_el = selected_clash.mep
            obstacle_el = getattr(selected_clash, 'struct', None)
            link_instance = getattr(selected_clash, 'link_instance', None)
            link_instance_id = link_instance.Id if link_instance else None

            window.highlighted_mep_id = mep_el.Id
            window.highlighted_obstacle_id = obstacle_el.Id if obstacle_el else None
            window.highlighted_obstacle_link_id = link_instance_id

            red_color = DB.Color(230, 30, 30)
            green_color = DB.Color(46, 160, 67)

            apply_view_override(doc.ActiveView, mep_el.Id, None, build_color_override(doc, red_color))
            if obstacle_el:
                # Fill pattern must come from the host doc - the override is
                # applied via the host view regardless of which document the
                # target element actually lives in.
                apply_view_override(doc.ActiveView, obstacle_el.Id, link_instance_id,
                                     build_color_override(doc, green_color))

            t.Commit()

            # Linked elements can't be passed to ShowElements (host-doc-only
            # ElementIds) - zooming to the host MEP element still lands the
            # user right at the clash since it's spatially coincident.
            element_list = System.Collections.Generic.List[DB.ElementId]()
            element_list.Add(mep_el.Id)
            if obstacle_el and not link_instance:
                element_list.Add(obstacle_el.Id)
            revit.uidoc.ShowElements(element_list)
            revit.uidoc.RefreshActiveView()

        except Exception:
            print(traceback.format_exc())

    def GetName(self):
        return "Clash Highlight Handler"


class RerouteExecuteHandler(IExternalEventHandler):
    """Runs the actual reroute transaction for the selected clash."""
    def __init__(self, window):
        self.window = window

    def Execute(self, uiapp):
        window = self.window
        selected_clash = window.clash_list.SelectedItem
        if not selected_clash:
            forms.alert("Please select a clash from the list.")
            return

        selected_fitting_item = window.fitting_combo.SelectedItem
        fitting_symbol = selected_fitting_item.symbol if selected_fitting_item else None

        try:
            clearance = float(window.clearance_input.Text) / 304.8
            reroute_clearance = float(window.reroute_clearance_input.Text) / 304.8
            direction = window.direction_combo.Text
        except ValueError:
            forms.alert("Clearance values must be numeric.")
            return

        doc = selected_clash.mep.Document

        if getattr(window, 'highlighted_mep_id', None) or getattr(window, 'highlighted_obstacle_id', None):
            try:
                t = DB.Transaction(doc, "Clear Highlight")
                t.Start()
                clear_overrides = DB.OverrideGraphicSettings()
                if getattr(window, 'highlighted_mep_id', None):
                    apply_view_override(doc.ActiveView, window.highlighted_mep_id, None, clear_overrides)
                if getattr(window, 'highlighted_obstacle_id', None):
                    apply_view_override(doc.ActiveView, window.highlighted_obstacle_id,
                                         getattr(window, 'highlighted_obstacle_link_id', None), clear_overrides)
                t.Commit()
                window.highlighted_mep_id = None
                window.highlighted_obstacle_id = None
                window.highlighted_obstacle_link_id = None
                revit.uidoc.RefreshActiveView()
            except:
                pass

        success = attempt_reroute(doc, selected_clash, fitting_symbol, clearance, reroute_clearance, direction)

        if success:
            window.is_executed = True
            window.Close()
        else:
            forms.alert("Clearances are not sufficient or exceed available pipe length. Please revise the values.",
                        title="Insufficient Space", warn_icon=True)

    def GetName(self):
        return "Reroute Execute Handler"


class ClearHighlightHandler(IExternalEventHandler):
    """Clears any pending highlight override when the window closes without
    a reroute having been executed."""
    def __init__(self, window):
        self.window = window

    def Execute(self, uiapp):
        window = self.window
        has_highlight = getattr(window, 'highlighted_mep_id', None) or getattr(window, 'highlighted_obstacle_id', None)
        if not window.is_executed and has_highlight and getattr(window, 'doc', None):
            try:
                t = DB.Transaction(window.doc, "Clear Highlight")
                t.Start()
                clear_overrides = DB.OverrideGraphicSettings()
                if getattr(window, 'highlighted_mep_id', None):
                    apply_view_override(window.doc.ActiveView, window.highlighted_mep_id, None, clear_overrides)
                if getattr(window, 'highlighted_obstacle_id', None):
                    apply_view_override(window.doc.ActiveView, window.highlighted_obstacle_id,
                                         getattr(window, 'highlighted_obstacle_link_id', None), clear_overrides)
                t.Commit()
                revit.uidoc.RefreshActiveView()
            except:
                pass

    def GetName(self):
        return "Clear Highlight Handler"


class ClashManagerUI(forms.WPFWindow):
    def __init__(self, xaml_source, clash_data):
        pybim_theme.load(self, xaml_source)
        self._is_syncing = False
        self.all_clashes = clash_data
        self.clash_list.ItemsSource = clash_data
        
        self.is_executed = False
        self.selected_clash = None
        self.doc = None
        self.highlighted_mep_id = None
        self.highlighted_obstacle_id = None
        self.highlighted_obstacle_link_id = None
        
        if clash_data:
            self.clash_list.SelectedIndex = 0

    def OnHeaderDrag(self, sender, args):
        try:
            self.DragMove()
        except:
            pass

    def OnCloseClicked(self, sender, args):
        self.Close()

    def clash_filter_changed(self, sender, args):
        query = self.clash_filter_box.Text.strip().lower() if self.clash_filter_box.Text else ""
        self.clash_filter_hint.Visibility = System.Windows.Visibility.Collapsed if query else System.Windows.Visibility.Visible

        if not query:
            filtered = self.all_clashes
        else:
            filtered = [c for c in self.all_clashes if query in c.Name.lower()]

        self.clash_list.ItemsSource = filtered
        if filtered:
            self.clash_list.SelectedIndex = 0

    def export_clashes(self, sender, args):
        visible_clashes = list(self.clash_list.ItemsSource) if self.clash_list.ItemsSource else []
        if not visible_clashes:
            forms.alert("There are no clashes to export.", warn_icon=True)
            return

        rows = build_clash_rows(visible_clashes)
        fmt_text = self.export_format_combo.Text or ""
        timestamp = System.DateTime.Now.ToString("yyyyMMdd_HHmmss")

        if fmt_text.startswith("CSV"):
            file_ext = "csv"
            default_name = "ClashReport_{}".format(timestamp)
        else:
            # Both HTML and PDF (print-to-PDF) save as .html - IronPython has
            # no native PDF writer, so PDF re-uses the HTML report.
            file_ext = "html"
            default_name = "ClashReport_{}".format(timestamp)

        out_path = forms.save_file(file_ext=file_ext, default_name=default_name)
        if not out_path:
            return  # user cancelled the save dialog

        try:
            if file_ext == "csv":
                export_clashes_csv(rows, out_path)
            elif fmt_text.startswith("PDF"):
                export_clashes_html(rows, out_path, title="Active View Clash Report (Print to PDF)")
            else:
                export_clashes_html(rows, out_path)

            self.export_status_text.Text = "Saved: {}".format(os.path.basename(out_path))

            if fmt_text.startswith("PDF"):
                # Opens the print dialog automatically instead of the report page -
                # pick "Microsoft Print to PDF" as the printer to save as .pdf.
                print_html_report(out_path)
            else:
                System.Diagnostics.Process.Start(out_path)
        except Exception as e:
            forms.alert("Export failed:\n{}".format(str(e)), title="Export Error", warn_icon=True)

    def clearance_changed(self, sender, args):
        if getattr(self, '_is_syncing', True): return
        if getattr(self, 'lock_checkbox', None) and self.lock_checkbox.IsChecked:
            self._is_syncing = True
            self.reroute_clearance_input.Text = self.clearance_input.Text
            self._is_syncing = False

    def reroute_clearance_changed(self, sender, args):
        if getattr(self, '_is_syncing', True): return
        if getattr(self, 'lock_checkbox', None) and self.lock_checkbox.IsChecked:
            self._is_syncing = True
            self.clearance_input.Text = self.reroute_clearance_input.Text
            self._is_syncing = False

    def clash_selection_changed(self, sender, args):
        if getattr(self, 'highlight_event', None):
            self.highlight_event.Raise()

    def window_closed(self, sender, args):
        if getattr(self, 'clear_event', None):
            self.clear_event.Raise()

    def run_reroute(self, sender, args):
        if getattr(self, 'reroute_event', None):
            self.reroute_event.Raise()

def get_solid_from_element(el):
    """Extracts a representative solid (largest by volume) from an
    element's geometry - needed to test intersection against a linked
    model, where ElementIntersectsElementFilter can't be used directly
    since it only works within a single document."""
    try:
        opt = DB.Options()
        opt.ComputeReferences = False
        opt.IncludeNonVisibleObjects = False
        geom = el.get_Geometry(opt)
        if not geom:
            return None

        solids = []

        def _collect(geo_element):
            for g in geo_element:
                if isinstance(g, DB.Solid) and g.Volume > 1e-6:
                    solids.append(g)
                elif isinstance(g, DB.GeometryInstance):
                    _collect(g.GetInstanceGeometry())

        _collect(geom)

        if not solids:
            return None
        return max(solids, key=lambda s: s.Volume)
    except:
        return None


def get_linked_clashes(doc, mep_elements, obstacle_filter, active_view_id):
    """Checks host-document MEP elements against obstacle-category elements
    inside every loaded link visible in the active view. Since
    ElementIntersectsElementFilter/ElementIntersectsSolidFilter only work
    within a single document, each MEP element's solid is transformed into
    the link's local coordinate system before testing against that link's
    own elements."""
    results = []

    try:
        link_instances = DB.FilteredElementCollector(doc, active_view_id)\
                            .OfClass(DB.RevitLinkInstance).ToElements()
    except:
        return results

    for link_instance in link_instances:
        try:
            linked_doc = link_instance.GetLinkDocument()
        except:
            linked_doc = None

        if not linked_doc:
            continue  # link is unloaded/not resolvable

        try:
            inverse_transform = link_instance.GetTotalTransform().Inverse
        except:
            continue

        for mep_el in mep_elements:
            mep_solid = get_solid_from_element(mep_el)
            if not mep_solid:
                continue

            try:
                transformed_solid = DB.SolidUtils.CreateTransformed(mep_solid, inverse_transform)
                intersects_filter = DB.ElementIntersectsSolidFilter(transformed_solid)
            except:
                continue

            try:
                clashes = DB.FilteredElementCollector(linked_doc)\
                            .WherePasses(obstacle_filter)\
                            .WherePasses(intersects_filter)\
                            .WhereElementIsNotElementType().ToElements()
            except:
                continue

            for obstacle_el in clashes:
                results.append(ClashItem(mep_el, obstacle_el, link_instance=link_instance))

    return results


def get_active_view_clashes(doc):
    active_view_id = doc.ActiveView.Id
    mep_cats = List[DB.BuiltInCategory]()
    mep_cats.Add(DB.BuiltInCategory.OST_DuctCurves)
    mep_cats.Add(DB.BuiltInCategory.OST_PipeCurves)
    mep_filter = DB.ElementMulticategoryFilter(mep_cats)
    
    mep_elements = DB.FilteredElementCollector(doc, active_view_id)\
                    .WherePasses(mep_filter).WhereElementIsNotElementType().ToElements()
                    
    obstacle_cats = List[DB.BuiltInCategory]()
    obstacle_cats.Add(DB.BuiltInCategory.OST_StructuralFraming)
    obstacle_cats.Add(DB.BuiltInCategory.OST_StructuralColumns)
    obstacle_cats.Add(DB.BuiltInCategory.OST_DuctCurves)
    obstacle_cats.Add(DB.BuiltInCategory.OST_PipeCurves)
    obstacle_filter = DB.ElementMulticategoryFilter(obstacle_cats)
    
    clash_results = []
    processed_pairs = set() 
    
    for mep_el in mep_elements:
        loc = mep_el.Location
        if not loc or not hasattr(loc, "Curve") or not isinstance(loc.Curve, DB.Line):
            continue
            
        intersect_filter = DB.ElementIntersectsElementFilter(mep_el)
        clashes = DB.FilteredElementCollector(doc, active_view_id)\
                    .WherePasses(obstacle_filter).WherePasses(intersect_filter).ToElements()
                    
        for clash in clashes:
            if clash.Id == mep_el.Id: continue
                
            pair_key = tuple(sorted([element_id_value(mep_el.Id), element_id_value(clash.Id)]))
            if pair_key in processed_pairs: continue
                
            processed_pairs.add(pair_key)
            clash_results.append(ClashItem(mep_el, clash))

    # Cross-link clashes (e.g. a structural model linked into this MEP model)
    clash_results.extend(get_linked_clashes(doc, mep_elements, obstacle_filter, active_view_id))

    return clash_results

def main():
    try:
        doc = revit.doc
        clashes = get_active_view_clashes(doc)
        if not clashes:
            forms.alert("No MEP vs Structural/MEP clashes found in the Active View.", warn_icon=True)
            return

        window = ClashManagerUI(xaml_file, clashes)

        # Wire up the ExternalEvents that let the (now modeless) window
        # safely reach the Revit API. Handlers are kept on the window
        # instance so they aren't garbage-collected once main() returns.
        window.highlight_event = ExternalEvent.Create(ClashHighlightHandler(window))
        window.reroute_event = ExternalEvent.Create(RerouteExecuteHandler(window))
        window.clear_event = ExternalEvent.Create(ClearHighlightHandler(window))

        # The constructor's default selection (SelectedIndex = 0) fired
        # clash_selection_changed before highlight_event existed, so run
        # the initial highlight now that it's wired up.
        window.highlight_event.Raise()

        # Show() (not ShowDialog()) keeps Revit's main window enabled, so
        # the user can still zoom/pan/orbit the active view while this
        # window is open.
        window.Show()

    except Exception as e:
        forms.alert(traceback.format_exc(), title="Script Execution Error")

if __name__ == '__main__':
    main()