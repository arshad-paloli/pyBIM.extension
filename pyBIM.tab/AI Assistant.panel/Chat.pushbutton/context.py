# -*- coding: utf-8 -*-
"""
Builds a compact snapshot of the current Revit state to send alongside
each chat prompt, so the model isn't reasoning blind.
"""
import clr
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")

from Autodesk.Revit.DB import FilteredElementCollector, Level, WallType, Category

doc = __revit__.ActiveUIDocument.Document  # noqa: F821
uidoc = __revit__.ActiveUIDocument          # noqa: F821


def build_context():
    active_view = doc.ActiveView
    sel_ids = uidoc.Selection.GetElementIds()

    levels = [lvl.Name for lvl in FilteredElementCollector(doc).OfClass(Level).ToElements()]
    wall_types = [wt.Name for wt in FilteredElementCollector(doc).OfClass(WallType).ToElements()]

    selection = []
    for eid in sel_ids:
        el = doc.GetElement(eid)
        if el is None:
            continue
        selection.append({
            "id": eid.IntegerValue,
            "category": el.Category.Name if el.Category else "Unknown",
        })

    units_format = doc.GetUnits()  # kept simple; expand later if the model needs display units

    return {
        "active_view": active_view.Name if active_view else None,
        "view_type": str(active_view.ViewType) if active_view else None,
        "levels": levels,
        "wall_types": wall_types,
        "selection": selection,
        "document_title": doc.Title,
    }
