# -*- coding: utf-8 -*-
"""A comprehensive Architectural BIM automation tool to audit model elements against BEP requirements prior to IFC export. Features live data validation, batch parameter updating, a searchable multi-select requirement filter, and multi-format report generation (.csv, .html).

INCLUDED REQUIREMENTS:
• Walls: IFC_Type_Mark, Function, AcousticRating, Fire Rating, OmniClass
• Doors/Windows: Fire Rating, IsExternal, AcousticRating
• Rooms: Room Number, Room Name, Occupancy, Department
• MEP Spaces: Space Number, Space Name, Occupancy
• Floors/Roofs: Fire Rating, LoadBearing, Combustible, ThermalTransmittance, OmniClass
"""
# the window stays open after the script ends, so keep its Python engine alive
__persistentengine__ = True

import os
import sys
import clr

# Force IronPython to read from the current folder directory
current_dir = os.path.dirname(__file__)
if current_dir not in sys.path:
    sys.path.append(current_dir)

from pyrevit import revit, DB, forms
import pybim_theme
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent

import audit_rules
import audit_export

# ==========================================
# 1. EXTERNAL EVENT: SELECT SINGLE ELEMENT
# ==========================================
class SelectElementEventHandler(IExternalEventHandler):
    def __init__(self):
        self.element_id_int = None
    def Execute(self, app):
        if not self.element_id_int: return
        uidoc = app.ActiveUIDocument
        if not uidoc: return
        try:
            from System.Collections.Generic import List
            from pyrevit import DB
            ids = List[DB.ElementId]()
            ids.Add(DB.ElementId(self.element_id_int))
            uidoc.Selection.SetElementIds(ids)
            uidoc.ShowElements(ids)
        except: pass
    def GetName(self): return "Select Element Event"

# ==========================================
# 2. EXTERNAL EVENT: BATCH UPDATE PARAMETERS
# ==========================================
class BatchUpdateEventHandler(IExternalEventHandler):
    """Writes corrective values back to the model.

    Generic on purpose: reads the parameter metadata audit_rules attached to
    each row (bip / param_name / is_type), so adding a requirement over there
    needs no change here. The old label-matching if/elif chain is gone - that
    was the thing that would silently skip every new requirement.
    """

    def __init__(self, forms_module=None):
        self.safe_update_data = []
        self.forms = forms_module

    def _resolve_parameter(self, doc, element, data):
        from pyrevit import DB

        target = element
        if data.get("is_type"):
            try:
                type_id = element.GetTypeId()
                target = doc.GetElement(type_id) if type_id else None
            except Exception:
                target = None
        if target is None:
            return None

        bip_name = data.get("bip")
        if bip_name:
            bip = getattr(DB.BuiltInParameter, bip_name, None)
            if bip is not None:
                try:
                    param = target.get_Parameter(bip)
                    if param is not None:
                        return param
                except Exception:
                    pass

        param_name = data.get("param_name")
        if param_name:
            try:
                return target.LookupParameter(param_name)
            except Exception:
                pass
        return None

    def _set_value(self, param, text):
        """Set according to storage type. Returns True on success."""
        from pyrevit import DB
        storage = param.StorageType

        if storage == DB.StorageType.String:
            param.Set(text)
            return True

        if storage == DB.StorageType.Integer:
            param.Set(1 if text.strip().lower() in ("yes", "true", "1") else 0)
            return True

        if storage == DB.StorageType.Double:
            # SetValueString honours project display units, so "0.18" means
            # what the user sees in the properties palette.
            try:
                if param.SetValueString(text):
                    return True
            except Exception:
                pass
            try:
                param.Set(float(text))
                return True
            except Exception:
                return False

        return False

    def Execute(self, app):
        if not self.safe_update_data:
            return
        uidoc = app.ActiveUIDocument
        if not uidoc:
            return
        doc = uidoc.Document

        updated, skipped, readonly = 0, 0, 0

        try:
            from pyrevit import DB, revit
            with revit.Transaction("Batch Update Audited Parameters", doc=doc):
                for data in self.safe_update_data:
                    el = doc.GetElement(DB.ElementId(data["id_int"]))
                    if not el:
                        skipped += 1
                        continue

                    value = (data.get("value") or "").strip()
                    if not value:
                        skipped += 1
                        continue

                    param = self._resolve_parameter(doc, el, data)
                    if param is None:
                        skipped += 1
                        continue
                    if param.IsReadOnly:
                        readonly += 1
                        continue

                    if self._set_value(param, value):
                        updated += 1
                    else:
                        skipped += 1

            message = "Updated {} parameter(s).".format(updated)
            if readonly:
                message += "  {} were read-only.".format(readonly)
            if skipped:
                message += "  {} skipped.".format(skipped)

            if self.forms:
                self.forms.alert(message, title="Update Complete", warn_icon=False)

        except Exception as e:
            if self.forms:
                self.forms.alert("Error running batch update: {}".format(e),
                                 title="Error")

    def GetName(self): return "Batch Update Event"

# ==========================================
# 3. EXTERNAL EVENT: SAFE EXPORT ROUTER
# ==========================================
class ExportEventHandler(IExternalEventHandler):
    def __init__(self, exporter_module=None, forms_module=None, script_dir=None):
        self.raw_export_data = []
        self.chosen_format = ""
        self.exporter = exporter_module
        self.forms = forms_module
        self.script_dir = script_dir

    def _get_exporter(self):
        if self.exporter is not None:
            return self.exporter
        import sys
        if self.script_dir and self.script_dir not in sys.path:
            sys.path.append(self.script_dir)
        import audit_export
        self.exporter = audit_export
        return audit_export

    def Execute(self, app):
        import traceback
        from System.Diagnostics import Process, ProcessStartInfo

        if not self.raw_export_data:
            if self.forms:
                self.forms.alert("No audited elements available to export.", title="Export Report")
            return

        # Revit account name - read here because Execute() runs inside the
        # API context. Falls back to the Windows login inside the exporter.
        username = None
        try:
            username = app.Application.Username
        except Exception:
            username = None

        try:
            exporter = self._get_exporter()
            export_path = exporter.export_reports(
                self.raw_export_data, self.chosen_format,
                generated_by=username)

            info = ProcessStartInfo(export_path)
            info.UseShellExecute = True
            Process.Start(info)

        except Exception as e:
            print(traceback.format_exc())
            if self.forms:
                self.forms.alert("Export Failed: {}".format(e), title="Export Error")

    def GetName(self): return "Export Event"

# ==========================================
# 3b. EXTERNAL EVENT: RE-RUN THE AUDIT
# ==========================================
class RefreshEventHandler(IExternalEventHandler):
    def __init__(self, audit_module=None, forms_module=None):
        self.audit_rules = audit_module
        self.forms = forms_module
        self.on_complete = None

    def Execute(self, app):
        results, error = None, None
        try:
            uidoc = app.ActiveUIDocument
            if not uidoc:
                error = "No active document."
            else:
                results = self.audit_rules.run_all_audits(uidoc.Document)
        except Exception as e:
            import traceback
            print(traceback.format_exc())
            error = str(e)

        if self.on_complete:
            try:
                self.on_complete(results, error)
            except Exception:
                pass

    def GetName(self): return "Refresh Audit Event"

# ==========================================
# 3c. NEOMORPHIC MESSAGE DIALOG
# ==========================================
class NeoMessage(forms.WPFWindow):
    """Small styled OK dialog.

    CRITICAL: always opened with Owner set to the audit window. An ownerless
    modal launched from a modeless window disables every top-level window on
    the thread, Revit's included, and takes the process down. Owner scopes
    the modal correctly.

    No module globals are used in any method here - instances are created
    from click handlers that run after the script scope is torn down.
    """

    def __init__(self, xaml_path, title, message, icon="!", owner=None):
        pybim_theme.load(self, xaml_path)
        try:
            self.msgTitle.Text = title
            self.msgBody.Text = message
            self.msgIcon.Text = icon
        except Exception:
            pass
        if owner is not None:
            try:
                self.Owner = owner
            except Exception:
                pass

    def OnMessageOk(self, sender, args):
        try:
            self.Close()
        except Exception:
            pass

    def OnDragWindow(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass


# ==========================================
# 4. WPF WINDOW CONTROLLER
# ==========================================
class AuditWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name, results):
        pybim_theme.load(self, xaml_file_name)
        self.all_results = results
        self._syncing = False
        # Bound now, while the script scope is alive. Every one of these is
        # used from a handler or a deferred dispatcher callback that runs
        # AFTER pyRevit nulls this module's globals.
        self.forms = forms
        self.audit_rules = audit_rules
        self.NeoMessage = NeoMessage
        self.msgbox_xaml = os.path.join(
            os.path.dirname(xaml_file_name), "msgbox.xaml")
        
        self.select_handler = SelectElementEventHandler()
        self.select_event = ExternalEvent.Create(self.select_handler)
        
        self.update_handler = BatchUpdateEventHandler(forms_module=forms)
        self.update_event = ExternalEvent.Create(self.update_handler)
        
        self.refresh_handler = RefreshEventHandler(audit_module=audit_rules, forms_module=forms)
        self.refresh_handler.on_complete = self.on_refresh_complete
        self.refresh_event = ExternalEvent.Create(self.refresh_handler)

        self._apply_window_icon(os.path.dirname(xaml_file_name))

        self.export_handler = ExportEventHandler(
            exporter_module=audit_export,
            forms_module=forms,
            script_dir=current_dir)
        self.export_event = ExternalEvent.Create(self.export_handler)
        
        self.filter_options = []
        self._build_filter_options()
        self.filter_data()
        self.update_status()

    # ------------------------------------------------------------------
    # MESSAGES
    # ------------------------------------------------------------------

    def show_message(self, title, message, icon="!"):
        """Styled dialog, with a plain fallback if the XAML is unavailable."""
        try:
            dialog = self.NeoMessage(self.msgbox_xaml, title, message,
                                     icon=icon, owner=self)
            dialog.ShowDialog()
            return
        except Exception:
            pass
        try:
            self.forms.alert(message, title=title, warn_icon=False)
        except Exception:
            self._set_status("{}: {}".format(title, message))

    # ------------------------------------------------------------------
    # REQUIREMENT FILTER (multi-select)
    # ------------------------------------------------------------------

    def _build_filter_options(self, preserve=True):
        """Rebuild the tick list from whatever requirements are present.

        preserve=True keeps the user's existing ticks across a refresh, so a
        filter set before an Update survives the re-scan.
        """
        previously_off = set()
        if preserve:
            for option in getattr(self, "filter_options", []) or []:
                if not option.IsChecked:
                    previously_off.add(option.Label)

        labels = sorted(set([r.Category for r in self.all_results]))

        self.filter_options = [
            self.audit_rules.FilterOption(label, label not in previously_off)
            for label in labels
        ]

        # Everything unticked is meaningless - fall back to showing all.
        if self.filter_options and not any(o.IsChecked for o in self.filter_options):
            for option in self.filter_options:
                option.IsChecked = True

        self._apply_filter_search()
        self._update_filter_summary()

    def _visible_filter_options(self):
        """Options passing the popup's own search box.

        The search only changes what is DISPLAYED - self.filter_options stays
        complete, so ticks on hidden options are preserved and _checked_labels
        still sees the full picture.
        """
        options = getattr(self, "filter_options", []) or []
        try:
            needle = self.requirementSearchBox.Text.strip().lower()
        except Exception:
            needle = ""
        if not needle:
            return list(options)
        return [o for o in options if needle in o.Label.lower()]

    def _apply_filter_search(self):
        visible = self._visible_filter_options()
        try:
            self.requirementFilterList.ItemsSource = visible
        except Exception:
            pass

        # Placeholder text, shown only while the search box is empty.
        try:
            from System.Windows import Visibility
            has_text = bool(self.requirementSearchBox.Text.strip())
            self.requirementSearchHint.Visibility = (
                Visibility.Collapsed if has_text else Visibility.Visible)
        except Exception:
            pass

        try:
            total = len(getattr(self, "filter_options", []) or [])
            if len(visible) == total:
                self.requirementFilterCount.Text = ""
            else:
                self.requirementFilterCount.Text = "{} of {}".format(len(visible), total)
        except Exception:
            pass

    def OnRequirementSearchChanged(self, sender, args):
        self._apply_filter_search()

    def _checked_labels(self):
        return set([o.Label for o in getattr(self, "filter_options", []) if o.IsChecked])

    def _update_filter_summary(self):
        try:
            options = getattr(self, "filter_options", []) or []
            checked = [o for o in options if o.IsChecked]
            if not options:
                text = "No requirements"
            elif len(checked) == len(options):
                text = "All requirements ({})".format(len(options))
            elif len(checked) == 1:
                text = checked[0].Label
            else:
                text = "{} of {} requirements".format(len(checked), len(options))
            self.requirementFilterSummary.Text = text
        except Exception:
            pass

    def OnRequirementFilterToggled(self, sender, args):
        self._update_filter_summary()
        self.filter_data()

    def OnRequirementFilterAll(self, sender, args):
        # Acts on the listed subset, so searching then "Select all" is useful.
        for option in self._visible_filter_options():
            option.IsChecked = True
        self._update_filter_summary()
        self.filter_data()

    def OnRequirementFilterNone(self, sender, args):
        for option in self._visible_filter_options():
            option.IsChecked = False
        self._update_filter_summary()
        self.filter_data()

    def filter_data(self):
        if self._syncing:
            return

        allowed = self._checked_labels()
        filtered = [r for r in self.all_results if r.Category in allowed]

        try:
            search_text = self.searchBox.Text.strip().lower()
        except Exception:
            search_text = ""
        if search_text:
            filtered = [r for r in filtered if search_text in r.Name.lower()]

        self.resultsGrid.ItemsSource = filtered
        self.update_status()

    def OnSearchTextChanged(self, sender, args): self.filter_data()

    # ------------------------------------------------------------------
    # WINDOW CHROME
    # ------------------------------------------------------------------
    def OnHeaderDrag(self, sender, args):
        """Drag the chromeless window by its header.

        DragMove() throws InvalidOperationException if the left button is not
        genuinely down when it is called - and an unhandled throw in a WPF
        handler on a modeless window kills Revit. So: check the button state
        first, then swallow anything that still goes wrong.
        """
        try:
            from System.Windows.Input import MouseButtonState
            if args.LeftButton != MouseButtonState.Pressed:
                return
            if args.ClickCount == 2:      # ignore double-click (no maximise)
                return
            self.DragMove()
        except Exception:
            pass

    def OnCloseClicked(self, sender, args):
        try:
            self.Close()
        except Exception:
            pass

    def _apply_window_icon(self, folder):
        try:
            from pybim_compat import load_bitmap
            for name in ("icon.png", "icon.ico", "icon.dark.png"):
                path = os.path.join(folder, name)
                if os.path.exists(path):
                    image = load_bitmap(path)
                    if image is None:
                        continue
                    self.Icon = image
                    # Chromeless windows draw no title bar, so mirror the icon
                    # into the custom header and hide the text fallback.
                    try:
                        from System.Windows import Visibility
                        self.headerIcon.Source = image
                        self.headerIcon.Visibility = Visibility.Visible
                        self.headerBadge.Visibility = Visibility.Collapsed
                    except Exception:
                        pass
                    return
        except Exception: pass

    # ------------------------------------------------------------------
    # REFRESH
    # ------------------------------------------------------------------
    def _set_refresh_enabled(self, state):
        """Recovery paths must be incapable of failing.

        A raise inside an `except` escapes the handler, and an unhandled
        exception in a WPF click handler kills Revit outright - no traceback,
        just a .dmp.
        """
        try:
            button = getattr(self, "refreshButton", None)
            if button is not None:
                button.IsEnabled = state
        except Exception:
            pass

    def _set_status(self, message):
        try:
            self.statusText.Text = message
        except Exception:
            pass

    def OnRefreshClicked(self, sender, args):
        try:
            self._set_refresh_enabled(False)
            self._set_status("Re-scanning model...")
            self.refresh_event.Raise()
        except Exception as e:
            self._set_refresh_enabled(True)
            self._set_status("Refresh failed: {}".format(e))

    def on_refresh_complete(self, results, error):
        """Called from inside ExternalEvent.Execute - defer the UI rebuild."""
        try:
            from System import Action
            self.Dispatcher.BeginInvoke(
                Action(lambda: self._rebuild_after_refresh(results, error)))
        except Exception:
            self._rebuild_after_refresh(results, error)

    def _rebuild_after_refresh(self, results, error):
        try:
            self._set_refresh_enabled(True)
            if error:
                self._set_status("Refresh failed: {}".format(error))
                return

            # Abandon any half-finished cell edit before swapping ItemsSource.
            try:
                self.resultsGrid.CommitEdit()
                self.resultsGrid.CancelEdit()
                self.resultsGrid.UnselectAll()
            except Exception:
                pass

            self._syncing = True
            try:
                self.resultsGrid.ItemsSource = None
                self.all_results = list(results or [])
            finally:
                self._syncing = False

            self._build_filter_options(preserve=True)

            self.filter_data()
            if not self.all_results:
                self._set_status("All compliant - nothing outstanding.")
        except Exception as e:
            import traceback
            print(traceback.format_exc())
            self._set_status("Refresh error: {}".format(e))

    # ------------------------------------------------------------------
    # CHECKBOX / MULTI-SELECT
    # ------------------------------------------------------------------
    def _visible_rows(self):
        src = self.resultsGrid.ItemsSource
        return list(src) if src else []

    def update_status(self):
        try:
            ticked = len([r for r in self.all_results if r.IsSelected])
            shown = len(self._visible_rows())
            self.statusText.Text = "{} of {} shown  |  {} ticked".format(
                shown, len(self.all_results), ticked)
        except Exception:
            pass

    def _apply_tick(self, rows, state):
        self._syncing = True
        try:
            for row in rows:
                row.IsSelected = state
        finally:
            self._syncing = False
        self.update_status()

    def OnRowCheckClicked(self, sender, args):
        if self._syncing: return
        item = sender.DataContext
        if item is None: return

        state = bool(sender.IsChecked)
        selected_rows = list(self.resultsGrid.SelectedItems)
        if len(selected_rows) > 1 and item in selected_rows:
            self._apply_tick(selected_rows, state)
        else:
            self.update_status()

    def OnSelectAllClicked(self, sender, args):
        self._apply_tick(self._visible_rows(), bool(sender.IsChecked))

    def OnGridPreviewKeyDown(self, sender, args):
        try:
            from System.Windows.Input import Key
            from System.Windows.Controls import TextBox
            if args.Key != Key.Space: return
            if isinstance(args.OriginalSource, TextBox): return

            rows = list(self.resultsGrid.SelectedItems)
            if not rows: return
            new_state = not all(r.IsSelected for r in rows)
            self._apply_tick(rows, new_state)
            args.Handled = True
        except Exception: pass

    # ------------------------------------------------------------------
    # ACTIONS
    # ------------------------------------------------------------------
    def OnSelectClicked(self, sender, args):
        self.select_handler.element_id_int = sender.Tag.IdInt
        self.select_event.Raise()

    def OnExportClicked(self, sender, args):
        combo_item = self.exportFormatCombo.SelectedItem
        chosen_format = str(combo_item.Content) if combo_item else "CSV / Excel (.csv)"
        raw_export_data = []
        for item in self.resultsGrid.ItemsSource:
            raw_export_data.append({
                "category": item.Category,
                "name": item.Name,
                "level": getattr(item, "Level", ""),
                "id_str": item.IdStr
            })
        self.export_handler.raw_export_data = raw_export_data
        self.export_handler.chosen_format = chosen_format
        self.export_event.Raise()

    def OnUpdateClicked(self, sender, args):
        ticked = [item for item in self.all_results if item.IsSelected]

        if not ticked:
            self.show_message(
                "No element selected",
                "Element is not selected, please select element first "
                "and press 'Update Elements'.")
            return

        selected_items = [i for i in ticked if i.ValueInput.strip() != ""]

        if not selected_items:
            self.show_message(
                "No value entered",
                "Give an input value and press 'Update Elements' button.")
            return

        # --- BEP VALIDATION CHECK ---
        invalid_items = [item for item in selected_items if getattr(item, 'IsValid', True) is False]
        if invalid_items:
            hints = []
            for item in invalid_items:
                hint = getattr(item, "Hint", "") or "check the required format"
                line = "{}  ->  {}".format(item.Category, hint)
                if line not in hints:
                    hints.append(line)
            self.show_message(
                "Validation failed",
                "Some values do not match project BEP standards:\n\n"
                + "\n".join(hints[:8]))
            return
            
        safe_data = [{
            "id_int": i.IdInt,
            "category": i.Category,
            "value": i.ValueInput,
            "bip": getattr(i, "ParamBip", None),
            "param_name": getattr(i, "ParamName", None),
            "is_type": getattr(i, "IsTypeParam", False),
        } for i in selected_items]
        self.update_handler.safe_update_data = safe_data
        self.update_event.Raise()

# ==========================================
# 5. LAUNCH DASHBOARD
# ==========================================
ACTIVE_WINDOW = None
results = audit_rules.run_all_audits(revit.doc)
if results:
    ACTIVE_WINDOW = AuditWindow(os.path.join(current_dir, "ui.xaml"), results)
    ACTIVE_WINDOW.show()
else:
    forms.alert("All elements are fully compliant! You are ready for IFC Export.", title="Audit Complete", warn_icon=False)