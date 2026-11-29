# -*- coding: utf-8 -*-
"""
audit_rules.py - requirement definitions for the Pre-Export IFC Data Audit.

TO ADD A NEW REQUIREMENT: add one ParamSpec to the relevant list in section 4.
Nothing else needs editing - the checker, the write-back in script.py, and the
validation all read the same spec, so they cannot drift apart.

Everything here runs inside Revit's API context (called from run_all_audits,
which script.py only invokes at startup or from the refresh ExternalEvent).
Never call into this module from a window event handler.
"""

import re
import clr
clr.AddReference("System")

from System.ComponentModel import INotifyPropertyChanged, PropertyChangedEventArgs
from pyrevit import DB
from pybim_compat import element_id_value


# When True, a requirement is also raised for elements whose parameter is not
# present in the project at all (e.g. the IFC shared parameter was never
# loaded). Off by default: those rows cannot be fixed by the Update button,
# so they would be noise. Turn on for a true pre-export completeness sweep.
FLAG_MISSING_PARAMS = False


# ==========================================
# 0. BINDABLE BASE
# ==========================================
class NotifyBase(INotifyPropertyChanged):
    def __init__(self):
        self._property_handlers = []

    def add_PropertyChanged(self, handler):
        self._property_handlers.append(handler)

    def remove_PropertyChanged(self, handler):
        if handler in self._property_handlers:
            self._property_handlers.remove(handler)

    def OnPropertyChanged(self, prop_name):
        args = PropertyChangedEventArgs(prop_name)
        for handler in list(self._property_handlers):
            try:
                handler(self, args)
            except Exception:
                pass


class FilterOption(NotifyBase):
    """One tickable requirement in the filter dropdown."""

    def __init__(self, label, is_checked=True):
        NotifyBase.__init__(self)
        self.Label = label
        self._IsChecked = bool(is_checked)

    @property
    def IsChecked(self):
        return self._IsChecked

    @IsChecked.setter
    def IsChecked(self, value):
        value = bool(value)
        if value != self._IsChecked:
            self._IsChecked = value
            self.OnPropertyChanged("IsChecked")


def _bip(name):
    """BuiltInParameter by name, or None if this Revit version lacks it."""
    return getattr(DB.BuiltInParameter, name, None)


def _bic(name):
    """BuiltInCategory by name, or None if this Revit version lacks it."""
    return getattr(DB.BuiltInCategory, name, None)


# ==========================================
# 1. LEVEL RESOLUTION
# ==========================================
_LEVEL_PARAMS = [
    "WALL_BASE_CONSTRAINT",
    "FAMILY_LEVEL_PARAM",
    "INSTANCE_REFERENCE_LEVEL_PARAM",
    "SCHEDULE_LEVEL_PARAM",
    "ROOM_LEVEL_ID",
    "LEVEL_PARAM",
    "ROOF_BASE_LEVEL_PARAM",
]


def get_level_name(doc, element):
    """Best-effort level name for any element. Never raises."""
    try:
        level_id = None
        try:
            candidate = element.LevelId
            if candidate and candidate != DB.ElementId.InvalidElementId:
                level_id = candidate
        except Exception:
            pass

        if level_id is None:
            try:
                lvl = element.Level
                if lvl is not None:
                    return lvl.Name
            except Exception:
                pass

        if level_id is None:
            for name in _LEVEL_PARAMS:
                bip = _bip(name)
                if bip is None:
                    continue
                try:
                    param = element.get_Parameter(bip)
                except Exception:
                    continue
                if not param or not param.HasValue:
                    continue
                try:
                    candidate = param.AsElementId()
                    if candidate and candidate != DB.ElementId.InvalidElementId:
                        level_id = candidate
                        break
                except Exception:
                    pass
                text = param.AsValueString() or param.AsString()
                if text and text.strip():
                    return text.strip()

        if level_id is not None and doc is not None:
            lvl = doc.GetElement(level_id)
            if lvl is not None:
                try:
                    return lvl.Name
                except Exception:
                    pass
    except Exception:
        pass
    return "-"


# ==========================================
# 1b. DISPLAY NAME
# ==========================================

# Revit category names are plural; the row reads better singular.
_CATEGORY_SINGULAR = {
    "Walls": "Wall",
    "Doors": "Door",
    "Windows": "Window",
    "Floors": "Floor",
    "Roofs": "Roof",
    "Rooms": "Room",
    "MEP Spaces": "Space",
    "Ceilings": "Ceiling",
    "Columns": "Column",
    "Structural Columns": "Structural Column",
    "Structural Framing": "Framing",
    "Curtain Panels": "Curtain Panel",
    "Curtain Wall Mullions": "Mullion",
    "Stairs": "Stair",
    "Railings": "Railing",
    "Generic Models": "Generic Model",
}


def _category_label(element):
    """Singular category name, e.g. 'Door'. None if unavailable."""
    try:
        category = element.Category
        if category is None:
            return None
        name = category.Name
        if not name:
            return None
        if name in _CATEGORY_SINGULAR:
            return _CATEGORY_SINGULAR[name]
        # Trim one trailing 's' only - never turn "Glass" into "Glas".
        return name[:-1] if name.endswith("s") and not name.endswith("ss") else name
    except Exception:
        return None


def _family_name(element):
    """Family name for a loadable family instance, else None."""
    try:
        symbol = getattr(element, "Symbol", None)
        if symbol is not None and symbol.Family is not None:
            name = symbol.Family.Name
            if name and name.strip():
                return name.strip()
    except Exception:
        pass
    return None


def _base_name(element):
    """The element's own name, falling back to the room name parameter."""
    try:
        if hasattr(element, "Name") and element.Name:
            return element.Name
        room_name = _bip("ROOM_NAME")
        param = element.get_Parameter(room_name) if room_name else None
        if param and param.HasValue:
            text = param.AsString()
            if text and text.strip():
                return text.strip()
    except Exception:
        pass
    return "Unnamed Element"


def get_display_name(element):
    """'Door: M_Single-Flush - 1810x2110mm'.

    A bare type name like "1810x2110mm" is impossible to place in the list,
    so prefix the category and include the family when it adds information.
    """
    base = _base_name(element)

    family = _family_name(element)
    if family and family.lower() not in base.lower():
        core = "{} - {}".format(family, base)
    else:
        core = base

    label = _category_label(element)
    return "{}: {}".format(label, core) if label else core


# ==========================================
# 2. REQUIREMENT SPEC
# ==========================================
class ParamSpec(object):
    """One thing that must be filled in before IFC export.

    label   : text shown in the Requirement column
    bip     : BuiltInParameter name (string), tried first
    name    : shared/project parameter name, used if bip is absent
    is_type : look on the element's type rather than the instance
    pattern : regex the corrective value must match (None = anything)
    hint    : example shown to the user when validation fails
    """

    def __init__(self, label, bip=None, name=None, is_type=False,
                 pattern=None, hint="", placeholders=None):
        self.label = label
        self.bip = bip
        self.name = name
        self.is_type = is_type
        self.pattern = pattern
        self.hint = hint
        # Values Revit fills in automatically that mean "nobody set this".
        # Compared lowercase and EXACTLY - a substring test would flag a
        # genuine "Meeting Room" as unset.
        self.placeholders = [p.strip().lower() for p in (placeholders or [])]

    def get_parameter(self, element):
        if element is None:
            return None
        if self.bip:
            bip = _bip(self.bip)
            if bip is not None:
                try:
                    param = element.get_Parameter(bip)
                    if param is not None:
                        return param
                except Exception:
                    pass
        if self.name:
            try:
                return element.LookupParameter(self.name)
            except Exception:
                pass
        return None


# Reusable value patterns
_P_FIRE = r"^\d+(\.\d+)?\s*(HR|H|MIN|M)$"
_P_OMNI = r"^\d{2}-\d{2}(\.\d{2})*$"
_P_BOOL = r"^(yes|no|true|false|1|0)$"
_P_NUM = r"^\d+(\.\d+)?$"
_P_ACOUSTIC = r"^\d+(\.\d+)?\s*(dB)?$"
_P_FUNCTION = r"^(exterior|interior|external|internal|foundation|retaining|soffit|core-?shaft)$"


# ==========================================
# 3. DATA MODEL & LIVE VALIDATION
# ==========================================
class AuditResult(NotifyBase):
    def __init__(self, element, spec, doc=None, note=None):
        NotifyBase.__init__(self)

        self.IdInt = element_id_value(element.Id)
        self.IdStr = str(element_id_value(element.Id))
        self.Level = get_level_name(doc, element)

        try:
            self.Name = get_display_name(element)
        except Exception:
            self.Name = "Unnamed Element"

        # Bare type name, kept for anyone who wants it unprefixed.
        try:
            self.RawName = _base_name(element)
        except Exception:
            self.RawName = self.Name

        self.Category = spec.label
        self.Note = note or ""

        # Write-back metadata, read by BatchUpdateEventHandler in script.py.
        self.ParamBip = spec.bip
        self.ParamName = spec.name
        self.IsTypeParam = spec.is_type
        self.Pattern = spec.pattern
        self.Hint = spec.hint

        self._IsSelected = False
        self._ValueInput = ""
        self._IsValid = True

    @property
    def IsSelected(self):
        return self._IsSelected

    @IsSelected.setter
    def IsSelected(self, value):
        value = bool(value)
        if value != self._IsSelected:
            self._IsSelected = value
            self.OnPropertyChanged("IsSelected")

    @property
    def IsValid(self):
        return self._IsValid

    @IsValid.setter
    def IsValid(self, value):
        if value != self._IsValid:
            self._IsValid = value
            self.OnPropertyChanged("IsValid")

    @property
    def ValueInput(self):
        return self._ValueInput

    @ValueInput.setter
    def ValueInput(self, value):
        value = value if value is not None else ""
        if value != self._ValueInput:
            self._ValueInput = value
            self.validate()
            self.OnPropertyChanged("ValueInput")

    def validate(self):
        """Regex check driven by the spec, not by parsing the label text."""
        val = self._ValueInput.strip()
        if not val:
            self.IsValid = True      # empty until they actually click Update
            return
        if not self.Pattern:
            self.IsValid = True
            return
        self.IsValid = bool(re.match(self.Pattern, val, re.IGNORECASE))


# ==========================================
# 4. REQUIREMENT DEFINITIONS
# ==========================================

WALL_SPECS = [
    ParamSpec("IFC_Type_Mark (Instance)", name="IFC_Type_Mark"),
    ParamSpec("Function (Type)", bip="FUNCTION_PARAM", is_type=True,
              pattern=_P_FUNCTION, hint="Exterior or Interior"),
    ParamSpec("AcousticRating (Type)", name="AcousticRating", is_type=True,
              pattern=_P_ACOUSTIC, hint="e.g. 45 or 45dB"),
    ParamSpec("Fire Rating (Type)", bip="FIRE_RATING", is_type=True,
              pattern=_P_FIRE, hint="e.g. 1HR, 2HR, 60MIN"),
    ParamSpec("OmniClass (Type)", bip="OMNICLASS_CODE", is_type=True,
              pattern=_P_OMNI, hint="e.g. 23-17.11.00"),
]

DOOR_WINDOW_SPECS = [
    ParamSpec("Fire Rating (Type)", bip="FIRE_RATING", is_type=True,
              pattern=_P_FIRE, hint="e.g. 1HR, 30MIN"),
    ParamSpec("IsExternal (Type)", name="IsExternal", is_type=True,
              pattern=_P_BOOL, hint="Yes or No"),
    ParamSpec("AcousticRating (Type)", name="AcousticRating", is_type=True,
              pattern=_P_ACOUSTIC, hint="e.g. 45 or 45dB"),
]

ROOM_SPECS = [
    ParamSpec("Room Number (Instance)", bip="ROOM_NUMBER",
              hint="any non-empty value"),
    ParamSpec("Room Name (Instance)", bip="ROOM_NAME",
              hint="a real room name, not the default 'Room'",
              placeholders=["room", "rooms"]),
    ParamSpec("Occupancy (Instance)", bip="ROOM_OCCUPANCY",
              hint="e.g. Office, Meeting"),
    ParamSpec("Department (Instance)", bip="ROOM_DEPARTMENT",
              hint="e.g. Facilities"),
]

SPACE_SPECS = [
    ParamSpec("Space Number (Instance)", bip="ROOM_NUMBER",
              hint="any non-empty value"),
    ParamSpec("Space Name (Instance)", bip="ROOM_NAME",
              hint="a real space name, not the default 'Space'",
              placeholders=["space", "spaces", "room"]),
    ParamSpec("Occupancy (Instance)", bip="ROOM_OCCUPANCY",
              hint="e.g. Office, Plant"),
]

FLOOR_ROOF_SPECS = [
    ParamSpec("Fire Rating (Type)", bip="FIRE_RATING", is_type=True,
              pattern=_P_FIRE, hint="e.g. 1HR, 2HR"),
    ParamSpec("LoadBearing (Type)", name="LoadBearing", is_type=True,
              pattern=_P_BOOL, hint="Yes or No"),
    ParamSpec("Combustible (Type)", name="Combustible", is_type=True,
              pattern=_P_BOOL, hint="Yes or No"),
    ParamSpec("ThermalTransmittance (Type)", name="ThermalTransmittance",
              is_type=True, pattern=_P_NUM, hint="U-value, e.g. 0.18"),
    ParamSpec("OmniClass (Type)", bip="OMNICLASS_CODE", is_type=True,
              pattern=_P_OMNI, hint="e.g. 23-17.11.00"),
]


# ==========================================
# 5. GENERIC CHECKER
# ==========================================

def _is_blank(param):
    """True when the parameter carries no meaningful value.

    Note on Yes/No parameters: Revit stores these as Integer and they always
    hold 0 or 1, so an untouched 'No' is indistinguishable from a deliberate
    'No'. IsExternal / LoadBearing / Combustible therefore only surface here
    when the parameter is genuinely absent (needs FLAG_MISSING_PARAMS).
    """
    if param is None:
        return True
    try:
        if not param.HasValue:
            return True
        storage = param.StorageType
        if storage == DB.StorageType.String:
            text = param.AsString()
            return not text or not text.strip()
        if storage == DB.StorageType.ElementId:
            eid = param.AsElementId()
            return (eid is None) or (eid == DB.ElementId.InvalidElementId)
        if storage == DB.StorageType.Integer:
            return False        # see docstring
        if storage == DB.StorageType.Double:
            return False
    except Exception:
        return False
    return False


def _is_placeholder(param, placeholders):
    """True when the value is Revit's own default rather than real data.

    A new room is named "Room" and a new space "Space" the moment it is
    placed, so those parameters are never blank and would otherwise slip
    through the audit entirely.
    """
    if not placeholders or param is None:
        return False
    try:
        if param.StorageType != DB.StorageType.String:
            return False
        text = param.AsString()
        if not text:
            return False
        return text.strip().lower() in placeholders
    except Exception:
        return False


def _check_category(doc, bic_name, specs, element_filter=None):
    """Run every spec against every element of one category."""
    failures = []
    bic = _bic(bic_name)
    if bic is None:
        return failures

    try:
        elements = DB.FilteredElementCollector(doc)\
                     .OfCategory(bic)\
                     .WhereElementIsNotElementType()\
                     .ToElements()
    except Exception:
        return failures

    type_cache = {}

    for el in elements:
        if element_filter is not None:
            try:
                if not element_filter(el):
                    continue
            except Exception:
                continue

        el_type = None
        try:
            type_id = el.GetTypeId()
            if type_id and type_id != DB.ElementId.InvalidElementId:
                key = element_id_value(type_id)
                if key not in type_cache:
                    type_cache[key] = doc.GetElement(type_id)
                el_type = type_cache[key]
        except Exception:
            el_type = None

        for spec in specs:
            target = el_type if spec.is_type else el
            if target is None:
                continue

            param = spec.get_parameter(target)

            if param is None:
                if FLAG_MISSING_PARAMS:
                    failures.append(
                        AuditResult(el, spec, doc, note="parameter not present"))
                continue

            if _is_blank(param):
                failures.append(AuditResult(el, spec, doc))
            elif _is_placeholder(param, spec.placeholders):
                failures.append(
                    AuditResult(el, spec, doc, note="still the default name"))

    return failures


def _room_is_placed(room):
    """Skip unplaced / unenclosed rooms - they have no area and cannot export."""
    try:
        return hasattr(room, "Area") and room.Area > 0
    except Exception:
        return False


# ==========================================
# 6. MASTER EXECUTION
# ==========================================

def run_all_audits(doc):
    failures = []

    failures.extend(_check_category(doc, "OST_Walls", WALL_SPECS))
    failures.extend(_check_category(doc, "OST_Doors", DOOR_WINDOW_SPECS))
    failures.extend(_check_category(doc, "OST_Windows", DOOR_WINDOW_SPECS))
    failures.extend(_check_category(doc, "OST_Rooms", ROOM_SPECS,
                                    element_filter=_room_is_placed))
    failures.extend(_check_category(doc, "OST_MEPSpaces", SPACE_SPECS,
                                    element_filter=_room_is_placed))
    failures.extend(_check_category(doc, "OST_Floors", FLOOR_ROOF_SPECS))
    failures.extend(_check_category(doc, "OST_Roofs", FLOOR_ROOF_SPECS))

    return failures
