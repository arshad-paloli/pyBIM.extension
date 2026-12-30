import clr
from pyrevit import revit, DB, forms, script
import pybim_theme
import xlrd 

doc = revit.doc
logger = script.get_logger()

# Define the XAML UI directly in the script
XAML_UI = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Excel to Worksets" Height="220" Width="400" WindowStartupLocation="CenterScreen">
    <StackPanel Margin="20">
        <CheckBox x:Name="chkWorksharing" Content="Enable Worksharing (if not enabled)" Margin="0,0,0,10" IsChecked="True"/>
        <CheckBox x:Name="chkAdvanced" Content="Advanced Options (Apply Visibility Settings)" Margin="0,0,0,20"/>
        <Button Content="Select Excel File &amp; Create Worksets" Height="40" Click="RunScript"/>
    </StackPanel>
</Window>
"""

class WorksetCreatorWindow(forms.WPFWindow):
    def __init__(self):
        pybim_theme.load(self, XAML_UI, literal_string=True)
        
    def RunScript(self, sender, args):
        self.Close()
        
        # 1. Check and Enable Worksharing
        enable_ws = self.chkWorksharing.IsChecked
        if enable_ws and not doc.IsWorkshared:
            try:
                doc.EnableWorksharing("Shared Levels and Grids", "Workset1")
                logger.info("Worksharing enabled successfully.")
            except Exception as e:
                forms.alert("Failed to enable worksharing: {}".format(e))
                return
        elif not doc.IsWorkshared:
            forms.alert("The model is not workshared. Please enable worksharing first.")
            return

        # 2. Select Excel File
        excel_path = forms.pick_file(file_ext='xlsx')
        if not excel_path:
            return
            
        advanced_options = self.chkAdvanced.IsChecked
        
        # 3. Read Excel Data
        data = self.read_excel(excel_path)
        if not data:
            forms.alert("No valid data found in the Excel file.")
            return
            
        # 4. Create Worksets
        self.create_worksets(data, advanced_options)

    def read_excel(self, file_path):
        data = []
        try:
            # Open workbook natively in Python without launching Excel.exe
            wb = xlrd.open_workbook(file_path)
            ws = wb.sheet_by_index(0)
            
            # xlrd is 0-indexed. Row 0 is the header, so we start at Row 1
            for row_idx in range(1, ws.nrows):
                val_name = ws.cell_value(row_idx, 0)
                
                # Handle cases where Excel parses numbers as floats (e.g. "100" becomes 100.0)
                if isinstance(val_name, float) and val_name.is_integer():
                    ws_name = str(int(val_name)).strip()
                else:
                    ws_name = str(val_name).strip()
                    
                if not ws_name:
                    continue  # Stop or skip if Workset Name is empty
                    
                # Read Editable (Col 2)
                val_editable = str(ws.cell_value(row_idx, 1)).strip().lower()
                editable = True if val_editable in ["yes", "true", "1"] else False
                
                # Read Opened (Col 3)
                val_opened = str(ws.cell_value(row_idx, 2)).strip().lower()
                opened = True if val_opened in ["yes", "true", "1"] else False
                
                # Read Visibility (Col 4)
                val_visible = str(ws.cell_value(row_idx, 3)).strip().lower()
                visible = True if val_visible in ["yes", "true", "1"] else False
                
                data.append({
                    "name": ws_name,
                    "editable": editable,
                    "opened": opened,
                    "visible": visible
                })
                
        except Exception as e:
            forms.alert("Error reading Excel: {}".format(e))
            
        return data

    def create_worksets(self, data, advanced_options):
        # Get existing worksets to avoid duplication errors
        existing_worksets = [ws.Name for ws in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset)]
        visibility_settings = DB.WorksetDefaultVisibilitySettings.GetWorksetDefaultVisibilitySettings(doc)
        
        with revit.Transaction("Create Worksets from Excel"):
            for item in data:
                name = item["name"]
                
                if name in existing_worksets:
                    logger.warning("Workset '{}' already exists. Skipping creation.".format(name))
                    continue
                    
                # FIX: Use WorksetTable instead of Workset to check for name uniqueness
                if not DB.WorksetTable.IsWorksetNameUnique(doc, name):
                    logger.warning("Workset name '{}' is in use by a deleted or hidden workset. Skipping.".format(name))
                    continue
                    
                # Create the Workset
                new_workset = DB.Workset.Create(doc, name)
                logger.info("Created Workset: {}".format(name))
                
                # Apply Advanced Options (Visibility only)
                if advanced_options:
                    visibility_settings.SetWorksetVisibility(new_workset.Id, item["visible"])
                    
        forms.alert("Workset creation completed. Check the pyRevit output window for details.")

# Execute UI
WorksetCreatorWindow().ShowDialog()