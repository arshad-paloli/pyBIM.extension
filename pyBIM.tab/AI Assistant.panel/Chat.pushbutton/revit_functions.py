# -*- coding: utf-8 -*-
"""
Safe function library for the AI Assistant.

Every function here is:
  - deliberately narrow (one clear purpose)
  - wrapped in its own Transaction
  - returns a plain dict: {"ok": bool, "message": str, "data": {...}}
    so the LLM bridge can feed the result straight back to the model.

Add new functions here, then register their JSON-schema in
llm_bridge.TOOL_SCHEMA so the model knows they exist.
"""
import clr
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")

from Autodesk.Revit.DB import (
    Transaction, XYZ, Line, Level, WallType, Wall,
    ElementId, ElementTransformUtils, BuiltInCategory,
    FilteredElementCollector,
)

doc = __revit__.ActiveUIDocument.Document  # noqa: F821  (pyRevit injects __revit__)
uidoc = __revit__.ActiveUIDocument          # noqa: F821


def _ok(message, data=None):
    return {"ok": True, "message": message, "data": data or {}}


def _fail(message):
    return {"ok": False, "message": message, "data": {}}


def _find_level_by_name(name):
    levels = FilteredElementCollector(doc).OfClass(Level).ToElements()
    for lvl in levels:
        if lvl.Name.lower() == str(name).lower():
            return lvl
    # fall back to the lowest level if the model didn't name one that exists
    return min(levels, key=lambda l: l.Elevation) if levels else None


def _find_wall_type(name=None):
    types = FilteredElementCollector(doc).OfClass(WallType).ToElements()
    if name:
        for wt in types:
            if wt.Name.lower() == str(name).lower():
                return wt
    return doc.GetElement(doc.GetDefaultElementTypeId(
        __import__("Autodesk.Revit.DB", fromlist=["ElementTypeGroup"]).ElementTypeGroup.WallType
    )) if types else (types[0] if types else None)


# ---------------------------------------------------------------------------
# Tool functions — each one is a candidate the LLM can call.
# ---------------------------------------------------------------------------

def create_wall(start, end, level_name=None, wall_type_name=None, height=None):
    """
    start / end: {"x": float, "y": float, "z": float}  (feet, Revit internal units)
    """
    try:
        level = _find_level_by_name(level_name) if level_name else \
            FilteredElementCollector(doc).OfClass(Level).FirstElement()
        if level is None:
            return _fail("No level found in the model to host the wall.")

        wall_type = _find_wall_type(wall_type_name)
        if wall_type is None:
            return _fail("No wall type available in the model.")

        p1 = XYZ(start["x"], start["y"], start.get("z", 0))
        p2 = XYZ(end["x"], end["y"], end.get("z", 0))
        curve = Line.CreateBound(p1, p2)

        t = Transaction(doc, "AI Assistant: Create Wall")
        t.Start()
        try:
            wall = Wall.Create(doc, curve, wall_type.Id, level.Id, height or 10.0, 0, False, False)
            t.Commit()
        except Exception as e:
            t.RollBack()
            return _fail("Failed to create wall: {}".format(e))

        return _ok("Created wall on level '{}'.".format(level.Name),
                    {"element_id": wall.Id.IntegerValue})
    except Exception as e:
        return _fail("create_wall error: {}".format(e))


def move_element(element_id, vector):
    """
    element_id: int
    vector: {"x": float, "y": float, "z": float}  (feet)
    """
    try:
        eid = ElementId(int(element_id))
        el = doc.GetElement(eid)
        if el is None:
            return _fail("Element {} not found.".format(element_id))

        move_vec = XYZ(vector.get("x", 0), vector.get("y", 0), vector.get("z", 0))

        t = Transaction(doc, "AI Assistant: Move Element")
        t.Start()
        try:
            ElementTransformUtils.MoveElement(doc, eid, move_vec)
            t.Commit()
        except Exception as e:
            t.RollBack()
            return _fail("Failed to move element: {}".format(e))

        return _ok("Moved element {}.".format(element_id))
    except Exception as e:
        return _fail("move_element error: {}".format(e))


def copy_element(element_id, offset, count=1):
    """
    element_id: int
    offset: {"x": float, "y": float, "z": float}  (feet, applied per copy)
    count: number of copies to create along that offset
    """
    try:
        eid = ElementId(int(element_id))
        el = doc.GetElement(eid)
        if el is None:
            return _fail("Element {} not found.".format(element_id))

        vec = XYZ(offset.get("x", 0), offset.get("y", 0), offset.get("z", 0))
        new_ids = []

        t = Transaction(doc, "AI Assistant: Copy Element")
        t.Start()
        try:
            for i in range(1, int(count) + 1):
                step = XYZ(vec.X * i, vec.Y * i, vec.Z * i)
                ids = ElementTransformUtils.CopyElement(doc, eid, step)
                new_ids.extend([i.IntegerValue for i in ids])
            t.Commit()
        except Exception as e:
            t.RollBack()
            return _fail("Failed to copy element: {}".format(e))

        return _ok("Created {} copy(ies) of element {}.".format(count, element_id),
                    {"new_element_ids": new_ids})
    except Exception as e:
        return _fail("copy_element error: {}".format(e))


def get_selection():
    """Return the currently selected elements' ids and categories."""
    try:
        sel_ids = uidoc.Selection.GetElementIds()
        items = []
        for eid in sel_ids:
            el = doc.GetElement(eid)
            if el is None:
                continue
            cat = el.Category.Name if el.Category else "Unknown"
            items.append({"id": eid.IntegerValue, "category": cat,
                          "name": getattr(el, "Name", "")})
        return _ok("{} element(s) selected.".format(len(items)), {"selection": items})
    except Exception as e:
        return _fail("get_selection error: {}".format(e))


def get_elements_by_category(category_name):
    """
    category_name: string matching a BuiltInCategory, e.g. "OST_Walls", "OST_Doors"
    """
    try:
        bic = getattr(BuiltInCategory, category_name, None)
        if bic is None:
            return _fail("Unknown category '{}'.".format(category_name))
        elements = FilteredElementCollector(doc).OfCategory(bic).WhereElementIsNotElementType().ToElements()
        items = [{"id": el.Id.IntegerValue, "name": getattr(el, "Name", "")} for el in elements]
        return _ok("Found {} element(s) in {}.".format(len(items), category_name),
                    {"elements": items})
    except Exception as e:
        return _fail("get_elements_by_category error: {}".format(e))


# ---------------------------------------------------------------------------
# Dispatcher — maps a function name (as chosen by the LLM) to the callable.
# ---------------------------------------------------------------------------

TOOL_FUNCTIONS = {
    "create_wall": create_wall,
    "move_element": move_element,
    "copy_element": copy_element,
    "get_selection": get_selection,
    "get_elements_by_category": get_elements_by_category,
}


def dispatch(name, kwargs):
    fn = TOOL_FUNCTIONS.get(name)
    if fn is None:
        return _fail("Unknown tool '{}'.".format(name))
    try:
        return fn(**kwargs)
    except TypeError as e:
        return _fail("Bad arguments for '{}': {}".format(name, e))
