# -*- coding: utf-8 -*-
import os
import sys
import clr
from System import Double
from pyrevit import revit, DB, forms
import wpf
from System.Windows.Media.Imaging import BitmapImage
from System.Windows.Media import Brushes
from System.Windows.Input import Key
from pybim_compat import load_bitmap, element_id_value

doc = revit.doc

# -----------------------------
# Smart Dimension Parser
# -----------------------------
def parse_length_string(text, document):
    try:
        return float(text)
    except ValueError:
        pass

    units = document.GetUnits()
    parsed_val = clr.Reference[Double]()
    
    try:
        if DB.UnitFormatUtils.TryParse(units, DB.SpecTypeId.Length, text, parsed_val):
            return parsed_val.Value
    except AttributeError:
        try:
            if DB.UnitFormatUtils.TryParse(units, DB.UnitType.UT_Length, text, parsed_val):
                return parsed_val.Value
        except Exception:
            pass
            
    raise ValueError("Invalid dimension format")

# -----------------------------
# Data Wrapper for WPF DataGrid
# -----------------------------
class ViewOption(object):
    def __init__(self, view):
        self.view = view
        self.Name = view.Name
        
        vt_str = str(view.ViewType)
        self.ViewTypeStr = "3D" if vt_str == "ThreeD" else vt_str
        
        self.IsSelected = False
        self.DetailNumber = ""
        
        self.scale_map = {
            1: "12\" = 1'-0\" (1:1)",
            2: "6\" = 1'-0\" (1:2)",
            4: "3\" = 1'-0\" (1:4)",
            8: "1 1/2\" = 1'-0\" (1:8)",
            10: "1:10",
            12: "1\" = 1'-0\"",
            16: "3/4\" = 1'-0\"",
            20: "1:20",
            24: "1/2\" = 1'-0\"",
            32: "3/8\" = 1'-0\"",
            48: "1/4\" = 1'-0\"",
            50: "1:50",
            64: "3/16\" = 1'-0\"",
            96: "1/8\" = 1'-0\"",
            100: "1:100",
            128: "3/32\" = 1'-0\"",
            192: "1/16\" = 1'-0\"",
            200: "1:200",
            500: "1:500"
        }
        
        sorted_scales = [v for k, v in sorted(self.scale_map.items())]
        self.AvailableScales = sorted_scales + ["Custom"]
        
        denom = view.Scale
        if denom in self.scale_map:
            self.SelectedScaleString = self.scale_map[denom]
            self.CustomScaleText = "1:{}".format(denom)
        else:
            self.SelectedScaleString = "Custom"
            self.CustomScaleText = "1:{}".format(denom)

    def get_final_scale(self):
        if self.SelectedScaleString != "Custom":
            for denom, string_val in self.scale_map.items():
                if string_val == self.SelectedScaleString:
                    return denom
            return self.view.Scale
        else:
            try:
                txt = self.CustomScaleText.replace(" ", "")
                if ":" in txt:
                    return int(txt.split(":")[1])
                elif "/" in txt:
                    return int(txt.split("/")[1])
                else:
                    return int(txt)
            except Exception:
                return self.view.Scale

# -----------------------------
# Helper Functions
# -----------------------------
def collect_sheets(document):
    return [s for s in DB.FilteredElementCollector(document).OfClass(DB.ViewSheet).ToElements() if not s.IsTemplate]

def build_sheet_display_name(sheet):
    sn = sheet.SheetNumber or ""
    if sn:
        return "{} - {}".format(sn, sheet.Name)
    return sheet.Name

def collect_unplaced_views(document):
    all_views = DB.FilteredElementCollector(document).OfClass(DB.View).ToElements()
    placed_view_ids = [vp.ViewId for vp in DB.FilteredElementCollector(document).OfClass(DB.Viewport).ToElements()]

    valid_types = [
        DB.ViewType.DraftingView,
        DB.ViewType.FloorPlan,
        DB.ViewType.CeilingPlan,
        DB.ViewType.Section,
        DB.ViewType.Elevation,
        DB.ViewType.Detail,
        DB.ViewType.ThreeD
    ]
    
    unplaced_views = []
    for v in all_views:
        if not v.IsTemplate and v.ViewType in valid_types:
            if v.Id not in placed_view_ids:
                unplaced_views.append(v)
                
    return unplaced_views

def get_title_blocks(document):
    return [tb for tb in DB.FilteredElementCollector(document)
             .OfCategory(DB.BuiltInCategory.OST_TitleBlocks)
             .WhereElementIsElementType()
             .ToElements() if isinstance(tb, DB.FamilySymbol)]

# -----------------------------
# WPF UI - Grid Options Popup
# -----------------------------
class GridUI(forms.WPFWindow):
    def __init__(self, xaml_file_name, owner_window):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.Owner = owner_window
        
        grid_options = [
            "1x2", "1x3", "1x4", 
            "2x1", "2x2", "2x3", "2x4", 
            "3x1", "3x2", "3x3", "3x4", 
            "4x1", "4x2", "4x3", "4x4", 
            "5x1", "5x2", "5x3", "5x4"
        ]
        self.cmbGrid.ItemsSource = grid_options
        self.cmbGrid.SelectedIndex = 4
        
        self.is_executed = False
        self.grid_string = None
        self.x_offset = 0.0
        self.y_offset = 0.0
        self.gap = 0.0

    def OnHeaderDrag(self, sender, args):
        self.DragMove()
        
    def OnCancelClicked(self, sender, args):
        self.Close()

    def OnSaveClicked(self, sender, args):
        try:
            self.x_offset = parse_length_string(self.tbOffsetX.Text, doc)
            self.y_offset = parse_length_string(self.tbOffsetY.Text, doc)
            self.gap = parse_length_string(self.tbGap.Text, doc)
        except ValueError:
            forms.alert("Could not parse dimensions.\nPlease enter standard Revit units (e.g. 6\", 1'-2\", or 0.5).")
            return
            
        self.grid_string = self.cmbGrid.SelectedItem
        self.is_executed = True
        self.Close()

# -----------------------------
# WPF UI - Create Sheet Popup
# -----------------------------
class CreateSheetUI(forms.WPFWindow):
    def __init__(self, xaml_file_name, owner_window):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.Owner = owner_window
        
        t_blocks = get_title_blocks(doc)
        self.tb_map = {}
        for tb in t_blocks:
            try:
                f_param = tb.get_Parameter(DB.BuiltInParameter.SYMBOL_FAMILY_NAME_PARAM)
                t_param = tb.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                
                f_name = f_param.AsString() if f_param else "TitleBlock"
                t_name = t_param.AsString() if t_param else str(element_id_value(tb.Id))
                
                self.tb_map["{} - {}".format(f_name, t_name)] = tb
            except Exception:
                pass
        
        items = ["<None>"] + sorted(self.tb_map.keys())
        self.cmbTitleBlock.ItemsSource = items
        self.cmbTitleBlock.SelectedIndex = 0
        
        self.is_executed = False
        self.sheet_number = ""
        self.sheet_name = ""
        self.selected_title_block = None

    def OnHeaderDrag(self, sender, args):
        self.DragMove()
        
    def OnCancelClicked(self, sender, args):
        self.Close()

    def OnCreateClicked(self, sender, args):
        if not self.tbSheetNumber.Text or not self.tbSheetName.Text:
            forms.alert("Please provide both a Sheet Number and a Sheet Name.")
            return
            
        self.sheet_number = self.tbSheetNumber.Text
        self.sheet_name = self.tbSheetName.Text
        
        tb_selection = self.cmbTitleBlock.SelectedItem
        if tb_selection != "<None>":
            self.selected_title_block = self.tb_map[tb_selection]
            
        self.is_executed = True
        self.Close()

# -----------------------------
# WPF UI - Main Window
# -----------------------------
class ViewPlacerUI(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        
        icon_path = os.path.join(os.path.dirname(__file__), 'icon.png')
        if os.path.exists(icon_path):
            icon_src = load_bitmap(icon_path)
            if icon_src is not None:
                self.imgIcon.Source = icon_src

        self.views = collect_unplaced_views(doc)
        if not self.views:
            forms.alert("No unplaced views found in the project.")
            sys.exit()
            
        self.view_items = sorted([ViewOption(v) for v in self.views], key=lambda x: x.Name)
        self.dgViews.ItemsSource = self.view_items
        
        view_types = sorted(list(set(v.ViewTypeStr for v in self.view_items)))
        view_types.insert(0, "All Types")
        self.cmbViewTypeFilter.ItemsSource = view_types
        self.cmbViewTypeFilter.SelectedIndex = 0
        
        self.refresh_sheets_dropdown()
        
        self.btnGrid.Click += self.on_grid_clicked
        self.btnPlaceViews.Click += self.on_place_views_clicked
        self.btnNewSheet.Click += self.on_new_sheet_clicked
        
        self.is_executed = False
        self.target_sheet = None
        self.selected_views_data = []
        self.grid_settings = None

    def refresh_sheets_dropdown(self, preselect_sheet=None):
        self.sheets = collect_sheets(doc)
        self.sheet_map = {build_sheet_display_name(s): s for s in self.sheets}
        
        filtered_keys = sorted(self.sheet_map.keys())
        self.cmbTargetSheet.ItemsSource = filtered_keys
        
        if preselect_sheet and preselect_sheet in filtered_keys:
            self.cmbTargetSheet.SelectedItem = preselect_sheet
        elif filtered_keys:
            self.cmbTargetSheet.SelectedIndex = 0

    def OnCloseClicked(self, sender, args):
        self.Close()
        
    def OnHeaderDrag(self, sender, args):
        self.DragMove()

    def OnSheetSearchChanged(self, sender, args):
        search_text = self.tbSearchSheet.Text.lower()
        filtered_keys = [k for k in sorted(self.sheet_map.keys()) if search_text in k.lower()]
        self.cmbTargetSheet.ItemsSource = filtered_keys
        if filtered_keys:
            self.cmbTargetSheet.SelectedIndex = 0

    def OnViewFilterChanged(self, sender, args):
        search_text = self.tbSearchView.Text.lower()
        selected_type = self.cmbViewTypeFilter.SelectedItem
        
        filtered_items = []
        for item in self.view_items:
            match_search = search_text in item.Name.lower() if search_text else True
            match_type = (selected_type == "All Types" or item.ViewTypeStr == selected_type) if selected_type else True
            
            if match_search and match_type:
                filtered_items.append(item)
                
        self.dgViews.ItemsSource = filtered_items

    def OnSelectAllClicked(self, sender, args):
        new_state = sender.IsChecked
        for item in self.dgViews.ItemsSource:
            item.IsSelected = new_state
        self.dgViews.Items.Refresh()
        
    def OnDataGridKeyDown(self, sender, args):
        if args.Key == Key.Space:
            if self.dgViews.SelectedItems.Count > 0:
                first_item = self.dgViews.SelectedItems[0]
                new_state = not first_item.IsSelected
                for item in self.dgViews.SelectedItems:
                    item.IsSelected = new_state
                self.dgViews.Items.Refresh()
                args.Handled = True

    def OnCheckBoxClicked(self, sender, args):
        current_item = sender.DataContext
        if self.dgViews.SelectedItems.Count > 1 and current_item in self.dgViews.SelectedItems:
            new_state = sender.IsChecked
            for item in self.dgViews.SelectedItems:
                item.IsSelected = new_state
            self.dgViews.Items.Refresh()

    # --- NEW: Bulk Scale Updates ---
    def OnScaleDropDownClosed(self, sender, args):
        current_item = sender.DataContext
        if current_item and current_item.IsSelected:
            new_scale = current_item.SelectedScaleString
            needs_refresh = False
            for item in self.view_items:
                if item.IsSelected and item != current_item:
                    if item.SelectedScaleString != new_scale:
                        item.SelectedScaleString = new_scale
                        needs_refresh = True
            if needs_refresh:
                self.dgViews.Items.Refresh()

    def OnCustomScaleLostFocus(self, sender, args):
        current_item = sender.DataContext
        if current_item and current_item.IsSelected:
            new_text = current_item.CustomScaleText
            needs_refresh = False
            for item in self.view_items:
                if item.IsSelected and item != current_item:
                    if item.CustomScaleText != new_text:
                        item.CustomScaleText = new_text
                        needs_refresh = True
            if needs_refresh:
                self.dgViews.Items.Refresh()
    # -------------------------------

    def on_grid_clicked(self, sender, args):
        selected_count = sum(1 for opt in self.view_items if opt.IsSelected)
        if selected_count <= 1:
            forms.alert("Please check at least 2 views in the list to configure a Grid Layout.")
            return
            
        popup = GridUI('grid_options.xaml', self)
        popup.ShowDialog()
        
        if popup.is_executed:
            self.grid_settings = {
                "layout": popup.grid_string,
                "x_offset": popup.x_offset,
                "y_offset": popup.y_offset,
                "gap": popup.gap
            }
            self.btnGrid.Foreground = Brushes.Green

    def on_new_sheet_clicked(self, sender, args):
        popup = CreateSheetUI('create_sheet.xaml', self)
        popup.ShowDialog()
        
        if popup.is_executed:
            t = DB.Transaction(doc, "Create New Sheet")
            t.Start()
            try:
                tb_id = popup.selected_title_block.Id if popup.selected_title_block else DB.ElementId.InvalidElementId
                new_sheet = DB.ViewSheet.Create(doc, tb_id)
                new_sheet.SheetNumber = popup.sheet_number
                new_sheet.Name = popup.sheet_name
                t.Commit()
                
                new_display_name = build_sheet_display_name(new_sheet)
                self.refresh_sheets_dropdown(preselect_sheet=new_display_name)
                
            except Exception as ex:
                t.RollBack()
                forms.alert("Failed to create sheet:\n\n{}".format(str(ex)))

    def on_place_views_clicked(self, sender, args):
        sheet_name = self.cmbTargetSheet.SelectedItem
        if not sheet_name:
            forms.alert("Please select a target sheet.")
            return
            
        self.target_sheet = self.sheet_map[sheet_name]
        
        self.selected_views_data = [
            (opt.view, opt.DetailNumber, opt.get_final_scale()) for opt in self.view_items if opt.IsSelected
        ]
        
        if not self.selected_views_data:
            forms.alert("Please select at least one view to place.")
            return
            
        self.is_executed = True
        self.Close()

# -----------------------------
# DYNAMIC GRID LOGIC
# -----------------------------
def place_views_on_sheet(sheet, view_data, grid_settings=None):
    t = DB.Transaction(doc, "Place Views on Sheet")
    t.Start()

    placed_vps = []
    errors = []

    for view, detail_num, v_scale in view_data:
        try:
            if v_scale and view.Scale != v_scale:
                try: view.Scale = v_scale
                except: pass

            if not DB.Viewport.CanAddViewToSheet(doc, sheet.Id, view.Id):
                errors.append("'{}' cannot be placed.".format(view.Name))
                continue

            vp = DB.Viewport.Create(doc, sheet.Id, view.Id, DB.XYZ(0, 0, 0))
            placed_vps.append(vp)

            if detail_num:
                param = vp.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER)
                if param and not param.IsReadOnly:
                    param.Set(detail_num)

        except Exception as ex:
            errors.append("Failed to place '{}': {}".format(view.Name, str(ex)))

    doc.Regenerate()

    if grid_settings and len(placed_vps) > 1:
        cols = int(grid_settings["layout"].split("x")[0])
        x_offset = grid_settings["x_offset"]
        y_offset = grid_settings["y_offset"]
        margin = grid_settings["gap"]

        tb = DB.FilteredElementCollector(doc, sheet.Id).OfCategory(DB.BuiltInCategory.OST_TitleBlocks).FirstElement()
        if tb:
            bb = tb.get_BoundingBox(sheet)
            if bb:
                start_x, start_y = bb.Min.X, bb.Max.Y
            else:
                start_x, start_y = 0.0, 0.0
        else:
            start_x, start_y = 0.0, 0.0

        grid_matrix = []
        current_row = []
        for vp in placed_vps:
            current_row.append(vp)
            if len(current_row) == cols:
                grid_matrix.append(current_row)
                current_row = []
        if current_row:
            grid_matrix.append(current_row)

        vp_outlines = {}
        for row in grid_matrix:
            for vp in row:
                outline = vp.GetBoxOutline()
                w = outline.MaximumPoint.X - outline.MinimumPoint.X
                h = outline.MaximumPoint.Y - outline.MinimumPoint.Y
                vp_outlines[vp.Id] = (w, h)

        current_y = start_y - y_offset
        
        for row in grid_matrix:
            current_x = start_x + x_offset
            max_h = 0.0
            
            for vp in row:
                _, h = vp_outlines[vp.Id]
                if h > max_h:
                    max_h = h

            for vp in row:
                w, h = vp_outlines[vp.Id]
                
                center = DB.XYZ(current_x + (w / 2.0), current_y - (h / 2.0), 0)
                vp.SetBoxCenter(center)

                current_x += (w + margin)
                
            current_y -= (max_h + margin)
    else:
        x_pos = 0.0
        margin = grid_settings["gap"] if grid_settings else 0.05
        for vp in placed_vps:
            outline = vp.GetBoxOutline()
            w = outline.MaximumPoint.X - outline.MinimumPoint.X
            vp.SetBoxCenter(DB.XYZ(x_pos + (w/2.0), 0, 0))
            x_pos += (w + margin)

    t.Commit()
    
    if errors:
        forms.alert("Placed {} views, but encountered issues:\n\n{}".format(len(placed_vps), "\n".join(errors)), title="Report")
    else:
        forms.alert("{} views placed successfully!".format(len(placed_vps)), title="Done")

# -----------------------------
# MAIN EXECUTION
# -----------------------------
def main():
    ui = ViewPlacerUI('ui.xaml')
    ui.ShowDialog()
    
    if not ui.is_executed:
        return
        
    place_views_on_sheet(ui.target_sheet, ui.selected_views_data, ui.grid_settings)

if __name__ == "__main__":
    main()