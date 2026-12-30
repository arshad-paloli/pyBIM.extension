# -*- coding: utf-8 -*-
__title__ = "Project\nSetup"
__doc__ = "Launch the ISO 19650 Project Setup UI."

import os
import traceback
from pyrevit import revit, DB, forms
import pybim_theme
import constants 

# 1. Define the path to the XAML file
SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
XAML_FILE = os.path.join(SCRIPT_DIR, "UI_FullSetup.xaml")

# 2. Create the Window Class
class SetupWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        pybim_theme.load(self, xaml_file_name)
        
    def btnCancel_Click(self, sender, e):
        self.Close()
        
    def btnStart_Click(self, sender, e):
        doc = revit.doc
        
        def parse_unit(val_str):
            if not val_str or not val_str.strip():
                return 0.0
            try:
                length_type = DB.SpecTypeId.Length
            except AttributeError:
                length_type = DB.UnitType.UT_Length
                
            parsed, val = DB.UnitFormatUtils.TryParse(doc.GetUnits(), length_type, val_str.strip())
            if parsed:
                return val
            else:
                raise ValueError("Could not parse length: {}".format(val_str))

        # Extract Project & ISO Info
        proj_number = self.txtProjectNumber.Text.strip()
        proj_name = self.txtProjectName.Text.strip()
        iso_originator = self.txtOriginator.Text.strip()
        iso_volume = self.txtVolume.Text.strip()
        iso_role = self.txtRole.Text.strip()
        
        if not proj_number or not iso_originator:
            forms.alert("Please provide the Project Code and ISO Originator.")
            return
            
        # SAFETY CHECK: Ensure Elevations are provided!
        elevations_raw = self.txtElevations.Text.strip()
        if not elevations_raw:
            forms.alert("WARNING: The 'Default Floor Elevations' field in the Levels & Grids tab is empty.\n\nYou must provide comma-separated values (e.g., 0, 4000, 8000) for the tool to create Levels, Views, and Sheets.", title="Missing Information")
            return
            
        try:
            pbp_x = parse_unit(self.txtPbpX.Text or "0")
            pbp_y = parse_unit(self.txtPbpY.Text or "0")
            pbp_z = parse_unit(self.txtPbpZ.Text or "0")
            
            sp_x = parse_unit(self.txtSpX.Text or "0")
            sp_y = parse_unit(self.txtSpY.Text or "0")
            sp_z = parse_unit(self.txtSpZ.Text or "0")
        except Exception as ex:
            forms.alert("Invalid Coordinates input.\nDetails: {}".format(ex))
            return
            
        try:
            grid_count_x = int(self.txtGridCountX.Text) if self.txtGridCountX.Text else 0
            grid_count_y = int(self.txtGridCountY.Text) if self.txtGridCountY.Text else 0
            
            spacing_x_ft = parse_unit(self.txtGridSpacingX.Text) if grid_count_x > 0 else 0.0
            spacing_y_ft = parse_unit(self.txtGridSpacingY.Text) if grid_count_y > 0 else 0.0
        except Exception as ex:
            forms.alert("Invalid Grid inputs.\nDetails: {}".format(ex))
            return
            
        create_views = self.chkCreateViews.IsChecked == True
        create_sheets = self.chkCreateSheets.IsChecked == True
        enable_worksharing = self.chkEnableWorksharing.IsChecked == True
        view_template_name = self.txtViewTemplate.Text.strip()
        scope_box_name = self.txtScopeBox.Text.strip()
        worksets_raw = self.txtWorksets.Text.strip()
            
        self.Close()
        
        created_levels_count = 0
        created_grids_count = 0
        created_views_count = 0
        created_sheets_count = 0
        created_worksets_count = 0
        template_applied = False
        scope_box_applied = False
        
        worksharing_status = "Skipped/Already Enabled"
        if enable_worksharing and not doc.IsWorkshared:
            try:
                doc.EnableWorksharing("Shared Levels and Grids", "Workset1")
                worksharing_status = "Enabled Successfully"
            except Exception:
                worksharing_status = "Failed to Enable"
                pass 
        
        view_family_types = DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)
        floor_plan_type = next((v for v in view_family_types if v.ViewFamily == DB.ViewFamily.FloorPlan), None)
        
        title_blocks = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_TitleBlocks).OfClass(DB.FamilySymbol)
        first_title_block = title_blocks.FirstElement()
        tb_id = first_title_block.Id if first_title_block else DB.ElementId.InvalidElementId

        all_views = DB.FilteredElementCollector(doc).OfClass(DB.View).WhereElementIsNotElementType().ToElements()
        view_templates = [v for v in all_views if v.IsTemplate]
        target_template = next((v for v in view_templates if v.Name.lower() == view_template_name.lower()), None)

        all_scope_boxes = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_VolumeOfInterest).WhereElementIsNotElementType().ToElements()
        target_scope_box = next((sb for sb in all_scope_boxes if sb.Name.lower() == scope_box_name.lower()), None)

        try:
            with revit.Transaction("ISO 19650: Complete Project Setup"):
                
                proj_info = doc.ProjectInformation
                proj_info.get_Parameter(DB.BuiltInParameter.PROJECT_NUMBER).Set(proj_number)
                proj_info.get_Parameter(DB.BuiltInParameter.PROJECT_NAME).Set(proj_name)
                
                pbp_element = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_ProjectBasePoint).FirstElement()
                sp_element = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_SharedBasePoint).FirstElement()
                
                def set_base_point(element, x, y, z):
                    if not element: 
                        return
                    
                    was_pinned = element.Pinned
                    if was_pinned:
                        element.Pinned = False
                        
                    params = [
                        (DB.BuiltInParameter.BASEPOINT_EASTWEST_PARAM, x),
                        (DB.BuiltInParameter.BASEPOINT_NORTHSOUTH_PARAM, y),
                        (DB.BuiltInParameter.BASEPOINT_ELEVATION_PARAM, z)
                    ]
                    
                    for param_id, value in params:
                        param = element.get_Parameter(param_id)
                        if param and not param.IsReadOnly:
                            param.Set(value)
                            
                    if was_pinned:
                        element.Pinned = True

                set_base_point(pbp_element, pbp_x, pbp_y, pbp_z)
                set_base_point(sp_element, sp_x, sp_y, sp_z)
                
                if doc.IsWorkshared and worksets_raw:
                    workset_names = [w.strip() for w in worksets_raw.split(',') if w.strip()]
                    for w_name in workset_names:
                        if DB.WorksetTable.IsWorksetNameUnique(doc, w_name):
                            DB.Workset.Create(doc, w_name)
                            created_worksets_count += 1
                
                if elevations_raw:
                    elev_strings = [val.strip() for val in elevations_raw.split(',') if val.strip()]
                    for index, elev_str in enumerate(elev_strings):
                        elev_feet = parse_unit(elev_str)
                        iso_level = str(index).zfill(2)
                        
                        # LEVEL NAMING: 00 - Level 00
                        new_level = DB.Level.Create(doc, elev_feet)
                        new_level.Name = "{} - Level {}".format(iso_level, iso_level)
                        created_levels_count += 1
                        
                        if target_scope_box:
                            sb_param = new_level.get_Parameter(DB.BuiltInParameter.DATUM_VOLUME_OF_INTEREST)
                            if sb_param and not sb_param.IsReadOnly:
                                sb_param.Set(target_scope_box.Id)
                        
                        if create_views and floor_plan_type:
                            # VIEW NAMING: ARC-ZZ-00-M2-A-0001
                            iso_view_name = "{}-{}-{}-M2-{}-{:04d}".format(
                                iso_originator, iso_volume, iso_level, iso_role, index + 1
                            )
                            
                            new_view = DB.ViewPlan.Create(doc, floor_plan_type.Id, new_level.Id)
                            new_view.Name = iso_view_name
                            
                            if target_template:
                                new_view.ViewTemplateId = target_template.Id
                                template_applied = True
                                
                            if target_scope_box:
                                sb_param = new_view.get_Parameter(DB.BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)
                                if sb_param and not sb_param.IsReadOnly:
                                    sb_param.Set(target_scope_box.Id)
                                    scope_box_applied = True
                                
                            created_views_count += 1
                            
                            if create_sheets:
                                # SHEET NAMING: ARC-ZZ-00-DR-A-0100
                                iso_sheet_number = "{}-{}-{}-DR-{}-{:04d}".format(
                                    iso_originator, iso_volume, iso_level, iso_role, (index + 1) * 100
                                )
                                
                                new_sheet = DB.ViewSheet.Create(doc, tb_id)
                                new_sheet.Name = "Floor Plan - Level {}".format(iso_level)
                                new_sheet.SheetNumber = iso_sheet_number
                                
                                placement_pt = DB.XYZ(1.5, 1.0, 0)
                                DB.Viewport.Create(doc, new_sheet.Id, new_view.Id, placement_pt)
                                created_sheets_count += 1
                        
                if grid_count_x > 0 and grid_count_y > 0 and spacing_x_ft > 0 and spacing_y_ft > 0:
                    total_width_ft = (grid_count_x - 1) * spacing_x_ft
                    total_height_ft = (grid_count_y - 1) * spacing_y_ft
                    
                    for i in range(grid_count_x):
                        x_pos = i * spacing_x_ft
                        line = DB.Line.CreateBound(DB.XYZ(x_pos, 0, 0), DB.XYZ(x_pos, total_height_ft, 0))
                        grid = DB.Grid.Create(doc, line)
                        grid.Name = str(i + 1)
                        
                        if target_scope_box:
                            sb_param = grid.get_Parameter(DB.BuiltInParameter.DATUM_VOLUME_OF_INTEREST)
                            if sb_param and not sb_param.IsReadOnly:
                                sb_param.Set(target_scope_box.Id)
                                
                        created_grids_count += 1
                    
                    for i in range(grid_count_y):
                        y_pos = i * spacing_y_ft
                        line = DB.Line.CreateBound(DB.XYZ(0, y_pos, 0), DB.XYZ(total_width_ft, y_pos, 0))
                        grid = DB.Grid.Create(doc, line)
                        
                        grid_name = chr(65 + i) if i < 26 else "{}{}".format(chr(65 + (i//26) - 1), chr(65 + (i%26)))
                        grid.Name = grid_name
                        
                        if target_scope_box:
                            sb_param = grid.get_Parameter(DB.BuiltInParameter.DATUM_VOLUME_OF_INTEREST)
                            if sb_param and not sb_param.IsReadOnly:
                                sb_param.Set(target_scope_box.Id)
                                
                        created_grids_count += 1
                
            template_status = "Applied ({})".format(view_template_name) if template_applied else "Not Found/Empty"
            scope_box_status = "Applied ({})".format(scope_box_name) if scope_box_applied else "Not Found/Empty"
            
            summary_msg = (
                "ISO 19650 Architectural Setup Complete!\n\n"
                "Project: {} - {}\n"
                "Worksharing: {}\n"
                "Worksets Created: {}\n"
                "Levels Created: {}\n"
                "Grids Created: {}\n"
                "ISO Views Generated: {}\n"
                "ISO Sheets Generated: {}\n"
                "View Template: {}\n"
                "Scope Box: {}"
            ).format(
                proj_number, proj_name, 
                worksharing_status, created_worksets_count,
                created_levels_count, created_grids_count, 
                created_views_count, created_sheets_count,
                template_status, scope_box_status
            )
            forms.alert(summary_msg)

        except Exception as api_err:
            forms.alert("Revit API Error during setup:\n\n{}".format(traceback.format_exc()))

# 4. Launch the application
if __name__ == '__main__':
    try:
        SetupWindow(XAML_FILE).show_dialog()
    except Exception as e:
        forms.alert("Failed to initialize tool. Error: {}".format(e))