# -*- coding: utf-8 -*-
import clr
import os
import math
from pyrevit import forms, revit, script

# Revit API imports
from Autodesk.Revit.DB import *
import interior_dim  

# --- GLOBAL SAFE NAME EXTRACTION HELPER ---
def get_safe_name(elem):
    try:
        return elem.Name
    except Exception:
        return "Unnamed Element"

# Context Variables
doc = revit.doc
uidoc = revit.uidoc

class ViewSelectorPopup(forms.WPFWindow):
    def __init__(self, xaml_file_path, floor_plans, previously_selected):
        forms.WPFWindow.__init__(self, xaml_file_path)
        self.lb_PopupViews.ItemsSource = floor_plans
        self.final_selection = []
        for item in previously_selected:
            if item in floor_plans:
                self.lb_PopupViews.SelectedItems.Add(item)

    def save_popup_selection(self, sender, args):
        self.final_selection = [item for item in self.lb_PopupViews.SelectedItems]
        self.Close()

class AutoDimUI(forms.WPFWindow):
    def __init__(self, xaml_file_path):
        forms.WPFWindow.__init__(self, xaml_file_path)
        self.selected_views = []
        self.floor_plans = []
        self.setup_ui_data()

    def setup_ui_data(self):
        self.cb_Method.ItemsSource = [
            "Overall Bounding",
            "Grid-to-Grid",
            "Exterior / Façade Breakdown",
            "Interior Automatic Cut"
        ]
        self.cb_Method.SelectedIndex = 0

        dim_types = FilteredElementCollector(doc).OfClass(DimensionType).ToElements()
        linear_styles = [dt for dt in dim_types if dt.StyleType == DimensionStyleType.Linear]
        linear_styles.sort(key=get_safe_name)
        
        self.cb_DimStyle.ItemsSource = linear_styles
        if linear_styles:
            self.cb_DimStyle.SelectedIndex = 0

        views = FilteredElementCollector(doc).OfClass(ViewPlan).ToElements()
        self.floor_plans = [v for v in views if not v.IsTemplate and v.ViewType == ViewType.FloorPlan]
        self.floor_plans.sort(key=get_safe_name)

    def open_view_selector(self, sender, args):
        popup_path = os.path.join(os.path.dirname(__file__), 'popup.xaml')
        popup = ViewSelectorPopup(popup_path, self.floor_plans, self.selected_views)
        
        popup.Owner = self
        popup.ShowDialog()
        
        self.selected_views = popup.final_selection
        count = len(self.selected_views)
        
        if count == 1:
            self.lbl_SelectionCount.Text = "1 view selected"
        elif count > 1:
            self.lbl_SelectionCount.Text = "{} views selected".format(count)
        else:
            self.lbl_SelectionCount.Text = "No views selected"

    def execute_dimensioning(self, sender, args):
        selected_method = self.cb_Method.SelectedItem
        selected_style = self.cb_DimStyle.SelectedItem
        
        try:
            gap_mm = float(self.tb_Gap.Text)
            gap_internal = gap_mm / 304.8
            
            # Extract the new Offset value safely
            offset_mm = float(self.tb_Offset.Text)
            offset_internal = offset_mm / 304.8
        except ValueError:
            forms.alert("Please enter valid numbers for both Gap and Offset Distances.")
            return
        
        if not selected_style or not self.selected_views:
            forms.alert("Please click 'Select Views...' and pick at least one Target View.")
            return

        # Capture the user's active pre-selection for the interior method
        pre_selection = uidoc.Selection.GetElementIds()

        self.Close()
        
        with revit.TransactionGroup("Auto-Dimension Views"):
            for view in self.selected_views:
                safe_view_name = get_safe_name(view)
                
                with revit.Transaction("Dimensioning {}".format(safe_view_name)):
                    
                    try: view_z = view.GenLevel.Elevation
                    except: view_z = view.Origin.Z
                    
                    # =========================================================
                    # 1. GRID-TO-GRID LOGIC 
                    # =========================================================
                    if selected_method == "Grid-to-Grid":
                        grids = FilteredElementCollector(doc, view.Id).OfClass(Grid).ToElements()
                        x_refs, y_refs = ReferenceArray(), ReferenceArray() 
                        x_coords, y_coords = [], []
                        
                        for grid in grids:
                            curve = grid.Curve
                            if isinstance(curve, Line):
                                dir_y, dir_x = abs(curve.Direction.Y), abs(curve.Direction.X)
                                if dir_y > 0.5:
                                    x_refs.Append(Reference(grid))
                                    x_coords.append(curve.GetEndPoint(0).X)
                                elif dir_x > 0.5:
                                    y_refs.Append(Reference(grid))
                                    y_coords.append(curve.GetEndPoint(0).Y)
                                    
                        if not x_refs.IsEmpty and len(x_coords) > 1:
                            min_y = min([g.Curve.GetEndPoint(0).Y for g in grids if abs(g.Curve.Direction.Y) > 0.5])
                            p1 = XYZ(min(x_coords), min_y - gap_internal, view_z)
                            p2 = XYZ(max(x_coords), min_y - gap_internal, view_z)
                            doc.Create.NewDimension(view, Line.CreateBound(p1, p2), x_refs, selected_style)
                            
                        if not y_refs.IsEmpty and len(y_coords) > 1:
                            min_x = min([g.Curve.GetEndPoint(0).X for g in grids if abs(g.Curve.Direction.X) > 0.5])
                            p1 = XYZ(min_x - gap_internal, min(y_coords), view_z)
                            p2 = XYZ(min_x - gap_internal, max(y_coords), view_z)
                            doc.Create.NewDimension(view, Line.CreateBound(p1, p2), y_refs, selected_style)

                    # =========================================================
                    # 2. OVERALL BOUNDING & FAÇADE BREAKDOWN
                    # =========================================================
                    elif selected_method in ["Overall Bounding", "Exterior / Façade Breakdown"]:
                        walls = FilteredElementCollector(doc, view.Id).OfClass(Wall).ToElements()
                        
                        if walls:
                            dict_top, dict_bot, dict_right, dict_left = {}, {}, {}, {}
                            all_x, all_y = [], []
                            
                            g_min_x, g_max_x = float('inf'), float('-inf')
                            g_min_y, g_max_y = float('inf'), float('-inf')
                            g_min_x_ref, g_max_x_ref, g_min_y_ref, g_max_y_ref = None, None, None, None

                            ext_wall_widths = set()
                            geom_options = Options()
                            geom_options.ComputeReferences = True

                            for wall in walls:
                                func_param = wall.WallType.get_Parameter(BuiltInParameter.FUNCTION_PARAM)
                                if not func_param or func_param.AsInteger() != 1: 
                                    continue 
                                
                                ext_wall_widths.add(round(wall.Width, 3))
                                
                                try:
                                    ext_refs = HostObjectUtils.GetSideFaces(wall, ShellLayerType.Exterior)
                                    if not ext_refs: continue
                                    
                                    ext_face_raw = wall.GetGeometryObjectFromReference(ext_refs[0])
                                    if not isinstance(ext_face_raw, PlanarFace): continue
                                    
                                    t_origin = ext_face_raw.Origin
                                    t_normal = ext_face_raw.FaceNormal
                                    
                                    geom_elem = wall.get_Geometry(geom_options)
                                    if not geom_elem: continue
                                    
                                    true_ext_face = None
                                    solids = []
                                    for geom_obj in geom_elem:
                                        if isinstance(geom_obj, Solid) and geom_obj.Faces.Size > 0:
                                            solids.append(geom_obj)
                                        elif isinstance(geom_obj, GeometryInstance):
                                            for inst in geom_obj.GetInstanceGeometry():
                                                if isinstance(inst, Solid) and inst.Faces.Size > 0:
                                                    solids.append(inst)

                                    for solid in solids:
                                        for face in solid.Faces:
                                            if isinstance(face, PlanarFace):
                                                if face.FaceNormal.IsAlmostEqualTo(t_normal) and face.Origin.DistanceTo(t_origin) < 0.1:
                                                    true_ext_face = face
                                                    break
                                        if true_ext_face: break

                                    if true_ext_face:
                                        normal = true_ext_face.FaceNormal
                                        is_top = normal.Y > 0.9
                                        is_bot = normal.Y < -0.9
                                        is_right = normal.X > 0.9
                                        is_left = normal.X < -0.9

                                        if is_top or is_bot or is_right or is_left:
                                            for loop in true_ext_face.EdgeLoops:
                                                for edge in loop:
                                                    curve = edge.AsCurve()
                                                    if isinstance(curve, Line) and abs(curve.Direction.Z) > 0.9:
                                                        ref = edge.Reference
                                                        if ref:
                                                            origin = curve.GetEndPoint(0)
                                                            
                                                            all_x.append(origin.X)
                                                            all_y.append(origin.Y)

                                                            if origin.X < g_min_x: g_min_x, g_min_x_ref = origin.X, ref
                                                            if origin.X > g_max_x: g_max_x, g_max_x_ref = origin.X, ref
                                                            if origin.Y < g_min_y: g_min_y, g_min_y_ref = origin.Y, ref
                                                            if origin.Y > g_max_y: g_max_y, g_max_y_ref = origin.Y, ref

                                                            if is_top: dict_top[round(origin.X, 3)] = ref
                                                            elif is_bot: dict_bot[round(origin.X, 3)] = ref
                                                            elif is_right: dict_right[round(origin.Y, 3)] = ref
                                                            elif is_left: dict_left[round(origin.Y, 3)] = ref
                                except Exception:
                                    pass

                            if all_x and all_y:
                                if g_min_x_ref:
                                    dict_top[round(g_min_x, 3)] = g_min_x_ref
                                    dict_bot[round(g_min_x, 3)] = g_min_x_ref
                                if g_max_x_ref:
                                    dict_top[round(g_max_x, 3)] = g_max_x_ref
                                    dict_bot[round(g_max_x, 3)] = g_max_x_ref
                                if g_min_y_ref:
                                    dict_left[round(g_min_y, 3)] = g_min_y_ref
                                    dict_right[round(g_min_y, 3)] = g_min_y_ref
                                if g_max_y_ref:
                                    dict_left[round(g_max_y, 3)] = g_max_y_ref
                                    dict_right[round(g_max_y, 3)] = g_max_y_ref

                                def sweep_artifacts(ref_dict, wall_widths):
                                    keys = sorted(ref_dict.keys())
                                    keys_to_delete = set()
                                    
                                    for i in range(len(keys) - 1):
                                        dist = keys[i+1] - keys[i]
                                        if 0 < dist < 0.15: 
                                            keys_to_delete.add(keys[i+1])
                                            continue
                                        for w in wall_widths:
                                            if abs(dist - w) < 0.05:
                                                if keys[i] < (keys[0] + keys[-1]) / 2.0:
                                                    keys_to_delete.add(keys[i+1])
                                                else:
                                                    keys_to_delete.add(keys[i])
                                                break
                                                
                                    for k in keys_to_delete:
                                        if k in ref_dict: del ref_dict[k]
                                    return ref_dict

                                dict_top = sweep_artifacts(dict_top, ext_wall_widths)
                                dict_bot = sweep_artifacts(dict_bot, ext_wall_widths)
                                dict_left = sweep_artifacts(dict_left, ext_wall_widths)
                                dict_right = sweep_artifacts(dict_right, ext_wall_widths)

                                def draw_string(ref_dict, p1, p2):
                                    if len(ref_dict) > 1:
                                        ref_array = ReferenceArray()
                                        for key in sorted(ref_dict.keys()):
                                            ref_array.Append(ref_dict[key])
                                        try: doc.Create.NewDimension(view, Line.CreateBound(p1, p2), ref_array, selected_style)
                                        except Exception: pass

                                def draw_overall(ref_dict, p1, p2):
                                    if len(ref_dict) > 1:
                                        keys = sorted(ref_dict.keys())
                                        ref_array = ReferenceArray()
                                        ref_array.Append(ref_dict[keys[0]])
                                        ref_array.Append(ref_dict[keys[-1]])
                                        try: doc.Create.NewDimension(view, Line.CreateBound(p1, p2), ref_array, selected_style)
                                        except Exception: pass

                                if selected_method == "Exterior / Façade Breakdown":
                                    draw_string(dict_top, XYZ(g_min_x, g_max_y + gap_internal, view_z), XYZ(g_max_x, g_max_y + gap_internal, view_z))
                                    draw_string(dict_bot, XYZ(g_min_x, g_min_y - gap_internal, view_z), XYZ(g_max_x, g_min_y - gap_internal, view_z))
                                    draw_string(dict_right, XYZ(g_max_x + gap_internal, g_min_y, view_z), XYZ(g_max_x + gap_internal, g_max_y, view_z))
                                    draw_string(dict_left, XYZ(g_min_x - gap_internal, g_min_y, view_z), XYZ(g_min_x - gap_internal, g_max_y, view_z))

                                    draw_overall(dict_top, XYZ(g_min_x, g_max_y + (gap_internal * 2), view_z), XYZ(g_max_x, g_max_y + (gap_internal * 2), view_z))
                                    draw_overall(dict_bot, XYZ(g_min_x, g_min_y - (gap_internal * 2), view_z), XYZ(g_max_x, g_min_y - (gap_internal * 2), view_z))
                                    draw_overall(dict_right, XYZ(g_max_x + (gap_internal * 2), g_min_y, view_z), XYZ(g_max_x + (gap_internal * 2), g_max_y, view_z))
                                    draw_overall(dict_left, XYZ(g_min_x - (gap_internal * 2), g_min_y, view_z), XYZ(g_min_x - (gap_internal * 2), g_max_y, view_z))

                                elif selected_method == "Overall Bounding":
                                    draw_overall(dict_top, XYZ(g_min_x, g_max_y + gap_internal, view_z), XYZ(g_max_x, g_max_y + gap_internal, view_z))
                                    draw_overall(dict_right, XYZ(g_max_x + gap_internal, g_min_y, view_z), XYZ(g_max_x + gap_internal, g_max_y, view_z))

                    # =========================================================
                    # 3. ROUTER TO NEW INTERIOR MODULE
                    # =========================================================
                    elif selected_method == "Interior Automatic Cut":
                        interior_dim.process_interior_dimensions(doc, view, view_z, offset_internal, selected_style, pre_selection)
        
        forms.alert("Batch Dimensioning Complete!", title="Success")

# --- ABSOLUTE PATH RESOLUTION ---
script_dir = os.path.dirname(__file__)
xaml_absolute_path = os.path.join(script_dir, 'ui.xaml')
AutoDimUI(xaml_absolute_path).ShowDialog()