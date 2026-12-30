# -*- coding: utf-8 -*-
import os
from pyrevit import revit, DB, forms
import pybim_theme
import wpf
from System.Windows.Media.Imaging import BitmapImage
from pybim_compat import load_bitmap

doc = revit.doc

# -----------------------------
# Helper Functions
# -----------------------------
def collect_sheets(document):
    return [s for s in DB.FilteredElementCollector(document).OfClass(DB.ViewSheet) if not s.IsTemplate]

def build_sheet_display_name(sheet):
    try:
        sn = sheet.LookupParameter('Sheet Number').AsString() or ''
    except:
        sn = ''
    if sn:
        return "{} - {}".format(sn, sheet.Name)
    else:
        return sheet.Name

def get_viewports_on_sheet(document, sheet):
    return [document.GetElement(vpid) for vpid in sheet.GetAllViewports()]

def get_detail_number(view):
    p = view.LookupParameter("Detail Number")
    return p.AsString() if p else ""

# -----------------------------
# WPF UI Class definition
# -----------------------------
class SheetOption(object):
    """Simple wrapper class to bind sheets to the WPF CheckBox ListBox"""
    def __init__(self, name, sheet):
        self.Name = name
        self.sheet = sheet
        self.IsSelected = False

class VAlignUI(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        pybim_theme.load(self, xaml_file_name)
        
        # 1. Load the Icon dynamically
        icon_path = os.path.join(os.path.dirname(__file__), 'icon.png')
        if os.path.exists(icon_path):
            icon_src = load_bitmap(icon_path)
            if icon_src is not None:
                self.imgIcon.Source = icon_src

        # 2. Map Sheets
        self.sheets = collect_sheets(doc)
        self.sheet_map = {build_sheet_display_name(s): s for s in self.sheets}
        
        # 3. Populate Reference Sheet ComboBox
        self.cmbReferenceSheet.ItemsSource = sorted(self.sheet_map.keys())
        if self.cmbReferenceSheet.Items.Count > 0:
            self.cmbReferenceSheet.SelectedIndex = 0
            
        # 4. Populate Target Sheets ListBox
        # We store this in a base list so we can filter the view without losing data
        self.target_items = [SheetOption(name, s) for name, s in sorted(self.sheet_map.items())]
        self.lbTargetSheets.ItemsSource = self.target_items
        
        # 5. Hook up Events
        self.btnAlign.Click += self.on_align_clicked
        
        self.is_executed = False
        self.ref_sheet = None
        self.target_sheets = []

    # Window Actions
    def OnCloseClicked(self, sender, args):
        self.Close()
        
    def OnHeaderDrag(self, sender, args):
        self.DragMove()

    # Search Box Filtering
    def OnRefSearchChanged(self, sender, args):
        search_text = self.tbSearchRef.Text.lower()
        filtered_keys = [k for k in sorted(self.sheet_map.keys()) if search_text in k.lower()]
        self.cmbReferenceSheet.ItemsSource = filtered_keys
        if filtered_keys:
            self.cmbReferenceSheet.SelectedIndex = 0

    def OnTargetSearchChanged(self, sender, args):
        search_text = self.tbSearchTarget.Text.lower()
        # Filter the visual items; backend objects in self.target_items retain their check state!
        filtered_items = [item for item in self.target_items if search_text in item.Name.lower()]
        self.lbTargetSheets.ItemsSource = filtered_items

    # Main Execution
    def on_align_clicked(self, sender, args):
        ref_name = self.cmbReferenceSheet.SelectedItem
        if not ref_name:
            forms.alert("Please select a reference sheet.")
            return
            
        self.ref_sheet = self.sheet_map[ref_name]
        
        # Collect ticked target sheets directly from the persistent data model
        self.target_sheets = [
            opt.sheet for opt in self.target_items 
            if opt.IsSelected and opt.sheet.Id != self.ref_sheet.Id
        ]
        
        if not self.target_sheets:
            forms.alert("Please select at least one target sheet.")
            return
            
        self.is_executed = True
        self.Close()


# -----------------------------
# ALIGNMENT LOGIC (Detail Mode Only)
# -----------------------------
def detail_number_align(ref_sheet, target_sheets):
    ref_vps = get_viewports_on_sheet(doc, ref_sheet)
    if not ref_vps:
        forms.alert("Reference sheet has no views.")
        return

    ref_map = {}
    for vp in ref_vps:
        view = doc.GetElement(vp.ViewId)
        detail_num = get_detail_number(view)
        if detail_num:
            ref_map[detail_num] = vp.GetBoxCenter()

    if not ref_map:
        forms.alert("No Detail Numbers found on reference sheet.")
        return

    unmatched = []

    t = DB.Transaction(doc, "Align Views by Detail Number (Multi-Sheet)")
    t.Start()

    for tgt_sheet in target_sheets:
        tgt_vps = get_viewports_on_sheet(doc, tgt_sheet)
        if not tgt_vps:
            continue

        for vp in tgt_vps:
            view = doc.GetElement(vp.ViewId)
            detail_num = get_detail_number(view)
            if detail_num in ref_map:
                target_loc = ref_map[detail_num]
                pinned = vp.Pinned
                vp.Pinned = False
                vp.SetBoxCenter(target_loc)
                vp.Pinned = pinned
            else:
                unmatched.append(
                    "{} → {}".format(
                        build_sheet_display_name(tgt_sheet),
                        view.Name
                    )
                )

    t.Commit()

    if unmatched:
        forms.alert("These views could not be matched:\n\n" + "\n".join(unmatched))
    else:
        forms.alert("All target sheets aligned successfully by Detail Number!")


# -----------------------------
# MAIN EXECUTION
# -----------------------------
def main():
    sheets = collect_sheets(doc)
    if not sheets:
        forms.alert("No sheets found in document.")
        return
        
    # Launch the custom WPF UI
    ui = VAlignUI('ui.xaml')
    ui.ShowDialog()
    
    if not ui.is_executed:
        return
        
    detail_number_align(ui.ref_sheet, ui.target_sheets)

if __name__ == "__main__":
    main()