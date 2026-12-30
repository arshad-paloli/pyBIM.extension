# -*- coding: utf-8 -*-
# the window stays open after the script ends, so keep its Python engine alive
__persistentengine__ = True

import os
import sys
from pyrevit import forms, revit, DB
from ui_models import ViewRangeWindow

if __name__ == '__main__':
    active_view = revit.doc.ActiveView
    
    # 1. Verify we are in a valid floor/ceiling plan
    if isinstance(active_view, DB.ViewPlan):
        
        # 2. Check if a view template is assigned and locking the view
        if active_view.ViewTemplateId != DB.ElementId.InvalidElementId:
            warning_msg = (
                "Please make sure no View Templates are assigned to your active floor or ceiling plan.\n\n"
                "If you proceed while a template is assigned, any changes made here will "
                "directly modify the template itself, affecting all other views associated with it."
            )
            proceed = forms.alert(warning_msg, title="Caution: View Template Assigned", options=["OK", "Cancel"])
            if proceed != "OK":
                sys.exit()

        # 3. Dynamically construct path for ui.xaml so the modular import resolves correctly
        xaml_path = os.path.join(os.path.dirname(__file__), 'ui.xaml')
        
        # 4. Launch the Modeless Window
        window = ViewRangeWindow(xaml_path)
        window.Show()
    else:
        forms.alert("Please open a Floor Plan or Ceiling Plan.", exitscript=True)