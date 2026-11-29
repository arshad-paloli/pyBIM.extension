# -*- coding: utf-8 -*-

from pyrevit import revit, DB, forms
from pybim_compat import element_id_value

doc = revit.doc

# --------------------------------------------------
# VALIDATE ACTIVE VIEW
# --------------------------------------------------
active_view = doc.ActiveView

if not isinstance(active_view, DB.ViewSheet):
    forms.alert("Please open a sheet view.", exitscript=True)

sheet = active_view


# --------------------------------------------------
# COLLECT VIEWPORTS
# --------------------------------------------------
viewports = list(
    DB.FilteredElementCollector(doc, sheet.Id)
    .OfClass(DB.Viewport)
    .ToElements()
)

if not viewports:
    forms.alert("No viewports found on this sheet.", exitscript=True)


# --------------------------------------------------
# SORT BY PLACEMENT ORDER (ElementId)
# --------------------------------------------------
viewports_sorted = sorted(viewports, key=lambda vp: element_id_value(vp.Id))


# --------------------------------------------------
# RENUMBER FUNCTION
# --------------------------------------------------
t = DB.Transaction(doc, "Renumber Viewports (Placement Order)")

try:
    t.Start()

    # STEP 1: TEMP VALUES (avoid duplicate conflict)
    for i, vp in enumerate(viewports_sorted, 1):
        param = vp.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER)
        if param and not param.IsReadOnly:
            param.Set("TMP{}".format(i))

    # STEP 2: FINAL VALUES (Single Digit)
    for i, vp in enumerate(viewports_sorted, 1):
        param = vp.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER)
        if param and not param.IsReadOnly:
            param.Set(str(i))   # 1, 2, 3, 4...

    t.Commit()

    forms.alert("✅ Viewports renumbered successfully (1, 2, 3...)!")

except Exception as e:
    if t.HasStarted():
        t.RollBack()
    forms.alert("Error:\n{}".format(str(e)))