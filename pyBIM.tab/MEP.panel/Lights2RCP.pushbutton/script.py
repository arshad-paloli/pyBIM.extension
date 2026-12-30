#! python
# -*- coding: utf-8 -*-

__author__ = "Ryan Johnston / Arshad Paloli"
__date__ = "2025-12-04"
__purpose__ = "Adjusts the height of selected elements to snap to the nearest ceiling in linked models."

import clr
import sys
import os

# Standard Revit API
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")
from Autodesk.Revit.DB import (
    BuiltInCategory,
    Transaction,
    ReferenceIntersector,
    FindReferenceTarget,
    XYZ,
    ElementCategoryFilter,
    ViewType,
    StorageType
)
from Autodesk.Revit.UI import TaskDialog, Selection

# WPF / Windows references for the logo image.
# NOTE: 'from System import Uri' fails on Revit 2025+ (.NET 8) because Uri lives in
# System.Private.Uri, so the logo is loaded from a stream instead (works on 2024-2026).
# The logo is cosmetic, so a failure here must never stop the tool from running.
try:
    clr.AddReference("PresentationCore")
    from System.IO import FileStream, FileMode, FileAccess, FileShare
    from System.Windows.Media.Imaging import BitmapImage, BitmapCacheOption
    HAS_BITMAP = True
except Exception:
    HAS_BITMAP = False

# pyRevit
from pyrevit import revit, script, forms
import pybim_theme

doc = revit.doc
uidoc = revit.uidoc

# --- DATA CLASSES ---
class ReportItem(object):
    """Wrapper class for WPF DataGrid binding"""
    def __init__(self, el_id, cat, fam, typ, adj):
        self.ElementID = el_id
        self.Category = cat
        self.Family = fam
        self.Type = typ
        self.Adjustment = adj

# --- UI CLASSES ---
class ConfigForm(forms.WPFWindow):
    def __init__(self, xaml_file_name, selected_count=0):
        pybim_theme.load(self, xaml_file_name)
        
        # Inject the Absolute Image Path using a different file name to avoid pyRevit lock
        script_dir = os.path.dirname(__file__)
        icon_path = os.path.join(script_dir, "ui_logo.png")
        
        if HAS_BITMAP and os.path.exists(icon_path):
            stream = None
            try:
                stream = FileStream(icon_path, FileMode.Open, FileAccess.Read, FileShare.Read)
                bitmap = BitmapImage()
                bitmap.BeginInit()
                bitmap.CacheOption = BitmapCacheOption.OnLoad  # read fully, then release the file
                bitmap.StreamSource = stream
                bitmap.EndInit()
                bitmap.Freeze()
                self.logo_img.Source = bitmap
            except Exception as e:
                print("DEBUG: Image found, but failed to load into WPF. Error: {}".format(e))
            finally:
                if stream is not None:
                    stream.Close()

        self.selected_categories = []
        self.target_parameter = "Offset from Host"
        self.should_reselect = False
        self.is_ok = False
        
        self.lbl_status.Text = "Selected Elements: {}".format(selected_count)
        self.btn_run.IsEnabled = selected_count > 0

    def OnHeaderDrag(self, sender, e):
        self.DragMove()

    def OnCloseClicked(self, sender, e):
        self.Close()

    def OnReselectClicked(self, sender, e):
        self.should_reselect = True
        self.Close()

    def OnRunClicked(self, sender, e):
        self.target_parameter = self.txt_param.Text
        self.selected_categories = []
        for item in self.chk_list.Items:
            if item.IsChecked:
                self.selected_categories.append(item.Content)
        self.is_ok = True
        self.Close()

class ResultsForm(forms.WPFWindow):
    def __init__(self, xaml_file_name, report_data):
        pybim_theme.load(self, xaml_file_name)
        self.results_grid.ItemsSource = report_data
        self.lbl_subtitle.Text = "Successfully modified {} elements.".format(len(report_data))

    def OnHeaderDrag(self, sender, e):
        self.DragMove()

    def OnCloseClicked(self, sender, e):
        self.Close()

# --- HELPER FUNCTIONS ---
def get_parameter_value(param):
    if not param: return 0.0
    if param.StorageType == StorageType.Double: return param.AsDouble()
    elif param.StorageType == StorageType.Integer: return param.AsInteger()
    return 0.0

def set_parameter_value(param, value):
    if not param or param.IsReadOnly: return False
    if param.StorageType == StorageType.Double: return param.Set(value)
    elif param.StorageType == StorageType.Integer: return param.Set(int(value))
    return False

def element_id_value(element_id):
    """ElementId.IntegerValue was removed in Revit 2026; .Value exists from 2024."""
    try:
        return element_id.Value
    except Exception:
        return element_id.IntegerValue

def get_category_name(element):
    if hasattr(element, "Category") and element.Category:
        return element.Category.Name
    return "Unknown"

# --- MAIN LOGIC ---
def main():
    active_view = doc.ActiveView
    
    if active_view.ViewType != ViewType.ThreeD:
        TaskDialog.Show("Error", "Please switch to a 3D View.")
        return

    # 1. UI Loop
    current_ids = uidoc.Selection.GetElementIds()
    target_param_name = "Offset from Host"
    target_categories = []
    
    # NOTE: Ensure xaml and png files are in the same folder as this script.
    config_xaml = "ui.xaml"
    results_xaml = "results.xaml"
    
    while True:
        form = ConfigForm(config_xaml, len(current_ids))
        form.txt_param.Text = target_param_name
        form.ShowDialog()
        
        if form.should_reselect:
            try:
                picked_refs = uidoc.Selection.PickObjects(Selection.ObjectType.Element, "Select elements to align")
                current_ids = [r.ElementId for r in picked_refs]
                uidoc.Selection.SetElementIds(current_ids)
            except:
                pass
            continue
            
        elif form.is_ok:
            target_param_name = form.target_parameter
            target_categories = form.selected_categories
            break
        else:
            return

    # 2. Filter Selection
    elements_to_process = []
    for eid in current_ids:
        el = doc.GetElement(eid)
        if get_category_name(el) in target_categories:
            elements_to_process.append(el)
            
    if not elements_to_process:
        TaskDialog.Show("Info", "No elements matched the selected categories.")
        return

    # 3. Setup Intersector
    intersector = ReferenceIntersector(
        ElementCategoryFilter(BuiltInCategory.OST_Ceilings), 
        FindReferenceTarget.All, 
        active_view
    )
    intersector.FindReferencesInRevitLinks = True

    # 4. Processing
    t = Transaction(doc, "Snap Elements to Ceiling")
    t.Start()
    
    moved_elements_report = []

    for el in elements_to_process:
        try:
            if not hasattr(el.Location, "Point"): continue
            
            location_pt = el.Location.Point
            
            ref_up = intersector.FindNearest(location_pt, XYZ.BasisZ)
            ref_down = intersector.FindNearest(location_pt, XYZ.BasisZ.Negate())
            
            target_pt = None
            dist_up = float('inf')
            dist_down = float('inf')

            if ref_up: dist_up = ref_up.GetReference().GlobalPoint.DistanceTo(location_pt)
            if ref_down: dist_down = ref_down.GetReference().GlobalPoint.DistanceTo(location_pt)

            if dist_up < dist_down: target_pt = ref_up.GetReference().GlobalPoint
            elif dist_down < dist_up: target_pt = ref_down.GetReference().GlobalPoint
            
            if not target_pt: continue

            z_delta = target_pt.Z - location_pt.Z
            
            p = el.LookupParameter(target_param_name)
            if p and not p.IsReadOnly:
                if target_param_name == "Offset from Host":
                    mh = el.LookupParameter("Mounting Height")
                    if mh and not mh.IsReadOnly: set_parameter_value(mh, 0)
                
                current_val = get_parameter_value(p)
                new_val = current_val + z_delta
                
                if set_parameter_value(p, new_val):
                    try:
                        el_type = doc.GetElement(el.GetTypeId())
                        fam = el_type.FamilyName if el_type else "?"
                        typ = el_type.Name if el_type else "?"
                    except:
                        fam, typ = "?", "?"
                        
                    report_item = ReportItem(
                        el_id=str(element_id_value(el.Id)),
                        cat=get_category_name(el),
                        fam=fam,
                        typ=typ,
                        adj="{:.2f}".format(z_delta)
                    )
                    moved_elements_report.append(report_item)

        except Exception as e:
            pass 

    t.Commit()
    
    # 5. Final Report Launch
    if moved_elements_report:
        results_window = ResultsForm(results_xaml, moved_elements_report)
        results_window.ShowDialog()
    else:
        TaskDialog.Show("Result", "No elements were moved or snapped.")

if __name__ == "__main__":
    main()