# the window stays open after the script ends, so keep its Python engine alive
__persistentengine__ = True

import sys
import os
import clr
import System  

clr.AddReference('PresentationCore')
clr.AddReference('PresentationFramework')
clr.AddReference('WindowsBase')
clr.AddReference('System.Data')

from System.Windows.Controls import CheckBox
from System.Windows import Thickness
from System.Windows.Media import BrushConverter
from System.Windows.Media.Imaging import BitmapImage
from pybim_compat import load_bitmap, element_id_value
from System.Collections.Generic import List
from System.Data import DataTable
from pyrevit import forms
import pybim_theme

from Autodesk.Revit.DB import (FilteredElementCollector, BuiltInCategory, BuiltInParameter,
                               ElementMulticategoryFilter, ElementIntersectsSolidFilter, 
                               Transaction, ElementId, XYZ, Line, Arc, CurveArray,
                               Options, Solid, GeometryInstance, SolidUtils, RevitLinkInstance,
                               ViewDetailLevel, BooleanOperationsUtils, BooleanOperationsType)
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent

# Initial global fetch for the first window
doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
MAIN_XAML = os.path.join(SCRIPT_DIR, 'ui.xaml')
REPORT_XAML = os.path.join(SCRIPT_DIR, 'report_ui.xaml')
ICON_PATH = os.path.join(SCRIPT_DIR, 'icon.png')

MEP_CAT_MAP = {
    BuiltInCategory.OST_PipeCurves: "Pipes",
    BuiltInCategory.OST_PipeFitting: "Pipe Fittings",
    BuiltInCategory.OST_PipeAccessory: "Pipe Accessories",
    BuiltInCategory.OST_DuctCurves: "Ducts",
    BuiltInCategory.OST_DuctFitting: "Duct Fittings",
    BuiltInCategory.OST_DuctAccessory: "Duct Accessories",
    BuiltInCategory.OST_DuctTerminal: "Air Terminals",
    BuiltInCategory.OST_FlexDuctCurves: "Flex Ducts",
    BuiltInCategory.OST_Conduit: "Conduits",
    BuiltInCategory.OST_ConduitFitting: "Conduit Fittings",
    BuiltInCategory.OST_CableTray: "Cable Trays",
    BuiltInCategory.OST_CableTrayFitting: "Cable Tray Fittings",
    BuiltInCategory.OST_MechanicalEquipment: "Mech Equipment"
}

def get_solid(element):
    """Largest solid of an element. Fine detail: pipes and ducts are only lines otherwise."""
    options = Options()
    options.DetailLevel = ViewDetailLevel.Fine
    solids = []

    def walk(geometry):
        for item in geometry:
            if isinstance(item, Solid) and item.Volume > 0:
                solids.append(item)
            elif isinstance(item, GeometryInstance):
                walk(item.GetInstanceGeometry())

    geometry = element.get_Geometry(options)
    if geometry:
        walk(geometry)
    return max(solids, key=lambda x: x.Volume) if solids else None


def overlap_points(mep, host):
    """Points outlining the part of the MEP element that is inside the wall or floor."""
    mep_solid, host_solid = get_solid(mep), get_solid(host)
    if mep_solid is None or host_solid is None:
        return []
    overlap = BooleanOperationsUtils.ExecuteBooleanOperation(
        mep_solid, host_solid, BooleanOperationsType.Intersect)
    if overlap is None or overlap.Volume <= 1e-9:
        return []
    points = []
    for edge in overlap.Edges:
        points.extend(edge.Tessellate())
    return points


def round_diameter(mep):
    """Outside diameter in feet of a round pipe, duct or conduit, else 0."""
    for bip in (BuiltInParameter.RBS_PIPE_OUTER_DIAMETER,
                BuiltInParameter.RBS_CONDUIT_OUTER_DIAM_PARAM,
                BuiltInParameter.RBS_CURVE_DIAMETER_PARAM):
        param = mep.get_Parameter(bip)
        if param and param.HasValue and param.AsDouble() > 0:
            return param.AsDouble()
    return 0.0


def is_vertical(mep):
    curve = getattr(mep.Location, 'Curve', None)
    if not isinstance(curve, Line):
        return False
    return abs(curve.Direction.Z) > 0.99


def create_opening(doc, mep, host, offset):
    """Cut an opening the size of the MEP element where it passes through the host."""
    points = overlap_points(mep, host)
    if not points:
        raise Exception("no overlap with the host any more")

    category = element_id_value(host.Category.Id)
    zs = [p.Z for p in points]

    if category == int(BuiltInCategory.OST_Walls):
        line = getattr(host.Location, 'Curve', None)
        if not isinstance(line, Line):
            raise Exception("curved walls are not supported")
        start, along = line.GetEndPoint(0), line.Direction
        us = [(p - start).DotProduct(along) for p in points]
        u1, u2 = min(us) - offset, max(us) + offset
        doc.Create.NewOpening(
            host,
            XYZ(start.X + along.X * u1, start.Y + along.Y * u1, min(zs) - offset),
            XYZ(start.X + along.X * u2, start.Y + along.Y * u2, max(zs) + offset))
        return

    xs, ys = [p.X for p in points], [p.Y for p in points]
    z = host.get_BoundingBox(None).Max.Z
    profile = CurveArray()
    diameter = round_diameter(mep)
    if diameter > 0 and is_vertical(mep):
        radius = diameter / 2.0 + offset
        cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
        east, west = XYZ(cx + radius, cy, z), XYZ(cx - radius, cy, z)
        profile.Append(Arc.Create(west, east, XYZ(cx, cy + radius, z)))
        profile.Append(Arc.Create(east, west, XYZ(cx, cy - radius, z)))
    else:
        x1, x2 = min(xs) - offset, max(xs) + offset
        y1, y2 = min(ys) - offset, max(ys) + offset
        corners = [XYZ(x1, y1, z), XYZ(x2, y1, z), XYZ(x2, y2, z), XYZ(x1, y2, z)]
        for i in range(4):
            profile.Append(Line.CreateBound(corners[i], corners[(i + 1) % 4]))
    doc.Create.NewOpening(host, profile, True)


# ---------------------------------------------------------
# Event Handler to allow Transactions from Modeless Windows
# ---------------------------------------------------------
class ActionEventHandler(IExternalEventHandler):
    def __init__(self):
        self.action = None
        
    def Execute(self, app):
        if self.action:
            try:
                # Safely grab the current active document context from the application
                current_uidoc = app.ActiveUIDocument
                current_doc = current_uidoc.Document
                # Pass them into the action function so it never loses scope
                self.action(current_uidoc, current_doc)
            except Exception as e:
                import traceback
                print(traceback.format_exc())
                
    def GetName(self):
        return "ActionEventHandler"

# ---------------------------------------------------------
# Window 2: Report & Fix Window (Modeless)
# ---------------------------------------------------------
class ReportWindow(forms.WPFWindow):
    def __init__(self, xaml_file_path, report_data):
        pybim_theme.load(self, xaml_file_path)
        self.report_data = report_data
        self.table = None
        
        # Setup External Event execution to avoid API context errors
        self.action_handler = ActionEventHandler()
        self.ext_event = ExternalEvent.Create(self.action_handler)
        
        self.populate_grid()
        
        if os.path.exists(ICON_PATH):
            icon_src = load_bitmap(ICON_PATH)
            if icon_src is not None:
                self.WindowIcon.Source = icon_src
            
        self.ReportDataGrid.SelectionChanged += self.OnRowSelected

    def run_in_revit(self, action):
        """Passes functions to Revit's main API thread safely"""
        self.action_handler.action = action
        self.ext_event.Raise()

    def OnHeaderDrag(self, sender, e):
        self.DragMove()

    def populate_grid(self):
        self.table = DataTable()
        t_str = System.Type.GetType("System.String")
        self.table.Columns.Add("ID", t_str)
        self.table.Columns.Add("Category", t_str)
        self.table.Columns.Add("ElemID", t_str)
        self.table.Columns.Add("Level", t_str)
        self.table.Columns.Add("MEPElement", t_str)
        self.table.Columns.Add("HostElement", t_str)
        self.table.Columns.Add("HostOrigin", t_str)
        self.table.Columns.Add("Status", t_str)
        
        t_obj = System.Type.GetType("System.Object")
        self.table.Columns.Add("MEP_ID_OBJ", t_obj)
        self.table.Columns.Add("HOST_ID_OBJ", t_obj)

        for row in self.report_data:
            self.table.Rows.Add(
                str(row['id']), row['category'], row['element_id_str'], row['level'],
                row['mep_name'], row['host_name'], row['origin'], row['status'],
                row['mep_id_obj'], row['host_id_obj']
            )

        self.ReportDataGrid.ItemsSource = self.table.DefaultView

    def OnFilterTextChanged(self, sender, e):
        filter_text = sender.Text.strip().Replace("'", "''")
        if not filter_text:
            self.table.DefaultView.RowFilter = ""
        else:
            self.table.DefaultView.RowFilter = "Category LIKE '%{0}%' OR Level LIKE '%{0}%' OR MEPElement LIKE '%{0}%' OR HostElement LIKE '%{0}%'".format(filter_text)

    def OnRowSelected(self, sender, e):
        try:
            if self.ReportDataGrid.SelectedItem:
                row_view = self.ReportDataGrid.SelectedItem
                mep_id = row_view.Row["MEP_ID_OBJ"]
                
                # Explicitly map module variables into the safe action closure
                def select_action(safe_uidoc, safe_doc, m_id=mep_id):
                    from System.Collections.Generic import List
                    from Autodesk.Revit.DB import ElementId
                    safe_uidoc.Selection.SetElementIds(List[ElementId]([m_id]))
                    safe_uidoc.ShowElements(m_id)
                    
                self.run_in_revit(select_action)
        except Exception:
            pass

    def get_offset_ft(self):
        try:
            return float(self.txtOffset.Text) / 304.8
        except ValueError:
            forms.alert("Please enter a valid numeric value for the Clearance/Offset.", title="Error")
            return None

    def execute_fix(self, row_view, offset_ft, safe_doc):
        try:
            mep = safe_doc.GetElement(row_view.Row["MEP_ID_OBJ"])
            host = safe_doc.GetElement(row_view.Row["HOST_ID_OBJ"])
            create_opening(safe_doc, mep, host, offset_ft)
            row_view.Row["Status"] = "Fixed (Opening Created)"
            return True
        except Exception as ex:
            row_view.Row["Status"] = u"Failed: {}".format(getattr(ex, 'message', ex))
            return False

    def BtnFixSingle_Click(self, sender, e):
        row_view = sender.DataContext
        if not row_view: return
        
        if "Fixed" in row_view.Row["Status"]:
            return 
            
        if row_view.Row["HostOrigin"] != "Local":
            forms.alert("Cannot modify elements located in linked models.", title="Warning")
            return
            
        offset_ft = self.get_offset_ft()
        if offset_ft is None: return
        
        def fix_action(safe_uidoc, safe_doc, r_view=row_view, off=offset_ft):
            from Autodesk.Revit.DB import Transaction
            t = Transaction(safe_doc, "Fix Single Opening")
            t.Start()
            self.execute_fix(r_view, off, safe_doc)
            t.Commit()
            self.ReportDataGrid.Items.Refresh()
            
        self.run_in_revit(fix_action)

    def BtnFixAll_Click(self, sender, e):
        offset_ft = self.get_offset_ft()
        if offset_ft is None: return
        
        def fix_all_action(safe_uidoc, safe_doc, off=offset_ft):
            from Autodesk.Revit.DB import Transaction
            from pyrevit import forms
            t = Transaction(safe_doc, "Fix All Openings")
            t.Start()
            count = total = 0
            for i in range(self.table.DefaultView.Count):
                row_view = self.table.DefaultView[i]
                if "Clash" in row_view.Row["Status"] and row_view.Row["HostOrigin"] == "Local":
                    total += 1
                    if self.execute_fix(row_view, off, safe_doc):
                        count += 1
            t.Commit()
            self.ReportDataGrid.Items.Refresh()
            forms.alert("Created {} of {} openings. Any that failed say why in the Status column.".format(count, total), title="MEP Openings")
            
        self.run_in_revit(fix_all_action)

    def BtnExport_Click(self, sender, e):
        filename = forms.save_file(file_ext='html', default_name='Sleeve_Coordination_Report.html')
        if filename:
            html_content = self.generate_html(self.txtOffset.Text)
            with open(filename, 'w') as f:
                f.write(html_content)
            forms.alert("Report saved successfully as HTML.", title="Success")

    def generate_html(self, offset):
        html = """
        <html>
        <head><style>
            body { font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background: #EEF2F7; padding: 20px; }
            h2 { color: #555555; }
            table { border-collapse: collapse; width: 100%; background: #ffffff; box-shadow: 0 4px 8px rgba(0,0,0,0.1); }
            th, td { padding: 12px; text-align: left; border-bottom: 1px solid #ddd; }
            th { background-color: #7A8B99; color: white; }
            tr:hover { background-color: #f5f5f5; }
            .status-fixed { color: green; font-weight: bold; }
            .status-clash { color: red; font-weight: bold; }
            .status-failed { color: orange; font-weight: bold; }
        </style></head>
        <body>
            <h2>MEP Sleeve & Opening Coordination Report</h2>
            <p><strong>Clearance Offset:</strong> """ + str(offset) + """ mm</p>
            <table>
                <tr><th>No.</th><th>Category</th><th>Element ID</th><th>Level</th><th>MEP Element</th><th>Clash with</th><th>Host Origin</th><th>Status</th></tr>
        """
        for i in range(self.table.DefaultView.Count):
            row = self.table.DefaultView[i]
            s_class = "status-clash"
            if "Fixed" in row['Status']: s_class = "status-fixed"
            elif "Fail" in row['Status']: s_class = "status-failed"
            
            html += "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td>".format(
                row['ID'], row['Category'], row['ElemID'], row['Level'])
            html += "<td>{}</td><td>{}</td><td>{}</td><td class='{}'>{}</td></tr>".format(
                row['MEPElement'], row['HostElement'], row['HostOrigin'], s_class, row['Status'])
            
        html += "</table></body></html>"
        return html

    def BtnClose_Click(self, sender, e):
        self.Close()

# ---------------------------------------------------------
# Window 1: Main Selection Window
# ---------------------------------------------------------
class NeomorphicWindow(forms.WPFWindow):
    def __init__(self, xaml_file_path):
        pybim_theme.load(self, xaml_file_path)
        self.populate_mep_categories()

        if os.path.exists(ICON_PATH):
            icon_src = load_bitmap(ICON_PATH)
            if icon_src is not None:
                self.WindowIcon.Source = icon_src

    def OnHeaderDrag(self, sender, e):
        self.DragMove()
        
    def populate_mep_categories(self):
        bc = BrushConverter()
        for bic, name in MEP_CAT_MAP.items():
            count = FilteredElementCollector(doc, doc.ActiveView.Id).OfCategory(bic).WhereElementIsNotElementType().GetElementCount()
            if count > 0:
                cb = CheckBox()
                cb.Content = "{} ({})".format(name, count)
                cb.Tag = bic
                cb.IsChecked = True
                cb.Foreground = pybim_theme.brush('text')
                cb.Margin = Thickness(0, 4, 0, 4)
                self.spMepList.Children.Add(cb)
                
        if self.spMepList.Children.Count == 0:
            forms.alert("No MEP & HVAC elements found in the current active view.", exitscript=True)
            self.Close()

    def BtnExecute_Click(self, sender, e):
        selected_bics = [cb.Tag for cb in self.spMepList.Children if cb.IsChecked]
        if not selected_bics:
            forms.alert("Please select at least one MEP/HVAC category.")
            return

        self.Hide()
            
        check_walls = self.chkWalls.IsChecked
        check_floors = self.chkFloors.IsChecked
        
        mep_cats = List[BuiltInCategory]()
        for bic in selected_bics:
            mep_cats.Add(bic)
        mep_filter = ElementMulticategoryFilter(mep_cats)
        mep_elems = FilteredElementCollector(doc, doc.ActiveView.Id).WherePasses(mep_filter).WhereElementIsNotElementType().ToElements()
        
        host_cats = []
        if check_walls: host_cats.append(BuiltInCategory.OST_Walls)
        if check_floors: host_cats.append(BuiltInCategory.OST_Floors)
        
        local_hosts = []
        if host_cats:
            cat_list = List[BuiltInCategory](host_cats)
            local_hosts = FilteredElementCollector(doc, doc.ActiveView.Id).WherePasses(ElementMulticategoryFilter(cat_list)).WhereElementIsNotElementType().ToElements()
            
        links = FilteredElementCollector(doc, doc.ActiveView.Id).OfClass(RevitLinkInstance).ToElements()
        
        report_data = []
        count = 1
        
        with forms.ProgressBar(title='Detecting Clashes in Active View...', cancellable=True) as pb:
            total = len(mep_elems)
            for idx, mep in enumerate(mep_elems):
                if pb.cancelled: break
                
                mep_solid = get_solid(mep)
                if not mep_solid: continue
                
                clashing_locals = FilteredElementCollector(doc, List[ElementId]([h.Id for h in local_hosts])).WherePasses(ElementIntersectsSolidFilter(mep_solid)).ToElements() if local_hosts else []
                
                clashing_links = []
                for link in links:
                    link_doc = link.GetLinkDocument()
                    if link_doc and host_cats:
                        link_cat_list = List[BuiltInCategory](host_cats)
                        try:
                            inverse_transform = link.GetTransform().Inverse
                            transformed_solid = SolidUtils.CreateTransformed(mep_solid, inverse_transform)
                            link_clashes = FilteredElementCollector(link_doc).WherePasses(ElementMulticategoryFilter(link_cat_list)).WherePasses(ElementIntersectsSolidFilter(transformed_solid)).ToElements()
                            for lc in link_clashes:
                                clashing_links.append((lc, link.Name))
                        except Exception:
                            pass
                            
                all_clashes = [(h, "Local") for h in clashing_locals] + clashing_links
                
                for host, origin in all_clashes:
                    level_id = mep.LevelId
                    level_name = doc.GetElement(level_id).Name if level_id != ElementId.InvalidElementId else "N/A"
                    
                    report_data.append({
                        "id": count, 
                        "category": mep.Category.Name, 
                        "level": level_name,
                        "element_id_str": mep.Id.ToString(),
                        "mep_name": mep.Name, 
                        "host_name": host.Name,
                        "origin": origin, 
                        "status": "Clash",
                        "mep_id_obj": mep.Id, 
                        "host_id_obj": host.Id
                    })
                    count += 1
                    
                pb.update_progress(idx + 1, total)

        if report_data:
            global final_report_data
            final_report_data = report_data
        else:
            forms.alert("No clashes detected in the current active view.", title="Result")
            
        self.Close()
        
    def BtnClose_Click(self, sender, e):
        self.Close()

# ---------------------------------------------------------
# Global Initialization Execution
# ---------------------------------------------------------
final_report_data = None

if __name__ == '__main__':
    if not os.path.exists(MAIN_XAML):
        forms.alert("Cannot find ui.xaml. Make sure it is in the same folder as script.py.")
    else:
        # 1. Run Initial Configuration Window Modally
        NeomorphicWindow(MAIN_XAML).show(modal=True)
        
        # 2. If Data Collected, Launch Modeless Report Window for Interaction
        if final_report_data:
            if not os.path.exists(REPORT_XAML):
                forms.alert("Cannot find report_ui.xaml.")
            else:
                report_win = ReportWindow(REPORT_XAML, final_report_data)
                report_win.Topmost = True
                report_win.Show()