# -*- coding: utf-8 -*-
from pyrevit import forms, revit, DB
import clr
import os
import System  # NEW: Imported for Environment.TickCount
clr.AddReference("System")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
from System import Double
from pybim_compat import element_id_value
from System.IO import FileStream, FileMode, FileAccess
from System.Windows.Controls import Canvas
from System.Windows.Input import Key
import System.Windows.Media as SWM
import System.Windows.Media.Media3D as SWM3D
from System.Windows.Media.Imaging import BitmapImage, BitmapCacheOption

# ---------------------------------------------------------
# Mini 3D preview window
# ---------------------------------------------------------
class Mini3DWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name, swm, swm3d, model_elements, bounds):
        super(self.__class__, self).__init__(xaml_file_name)
        self.SWM = swm
        self.SWM3D = swm3d

        self.refresh_geometry(model_elements, bounds)
        self._build_clip_planes()
        self._init_camera_orbit()

    def refresh_geometry(self, model_elements, bounds):
        if bounds is not None:
            mn, mx = bounds
            self._center_x = (mn[0] + mx[0]) / 2.0
            self._center_y = (mn[1] + mx[1]) / 2.0
            self._center_z = (mn[2] + mx[2]) / 2.0
            dx = max(mx[0] - mn[0], 1.0)
            dy = max(mx[1] - mn[1], 1.0)
            dz = max(mx[2] - mn[2], 1.0)
            max_dim = max(dx, dy, dz)
        else:
            self._center_x = 0.0
            self._center_y = 0.0
            self._center_z = 0.0
            max_dim = 10.0
            
        target_half_extent = 3.0
        self._scale = target_half_extent / (max_dim / 2.0)

        self._scene_tris = []
        self._prepare_element_data(model_elements)
        self._build_model_geometry()

    def OnHeaderDrag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def OnCloseClicked(self, sender, args):
        self.Close()

    def _to_scene(self, rx, ry, rz):
        return (
            (rx - self._center_x) * self._scale,
            (rz - self._center_z) * self._scale,
            -(ry - self._center_y) * self._scale,
        )

    def _to_scene_y(self, rz):
        return (rz - self._center_z) * self._scale

    def _build_clip_planes(self):
        half = 3.5
        mesh = self.SWM3D.MeshGeometry3D()
        pts = self.SWM3D.Point3DCollection()
        pts.Add(self.SWM3D.Point3D(-half, 0, -half))
        pts.Add(self.SWM3D.Point3D(half, 0, -half))
        pts.Add(self.SWM3D.Point3D(half, 0, half))
        pts.Add(self.SWM3D.Point3D(-half, 0, half))
        mesh.Positions = pts

        idx = self.SWM.Int32Collection()
        for i in (0, 1, 2, 0, 2, 3, 0, 2, 1, 0, 3, 2):
            idx.Add(i)
        mesh.TriangleIndices = idx

        self._top_mesh_model = self._make_model(mesh, 40, 130, 255, 120)
        self._cut_mesh_model = self._make_model(mesh, 40, 220, 80, 120)
        self._bot_mesh_model = self._make_model(mesh, 255, 180, 40, 120)

        self.TopPlaneVisual.Content = self._top_mesh_model
        self.CutPlaneVisual.Content = self._cut_mesh_model
        self.BottomPlaneVisual.Content = self._bot_mesh_model

    def _prepare_element_data(self, model_elements):
        for (bmin, bmax, tris) in model_elements:
            for (p0, p1, p2) in tris:
                self._scene_tris.append((
                    self._to_scene(p0[0], p0[1], p0[2]),
                    self._to_scene(p1[0], p1[1], p1[2]),
                    self._to_scene(p2[0], p2[1], p2[2]),
                ))

    def _build_model_geometry(self):
        mesh = self.SWM3D.MeshGeometry3D()
        pts = self.SWM3D.Point3DCollection()
        idx = self.SWM.Int32Collection()
        vi = 0

        for (p0, p1, p2) in self._scene_tris:
            pts.Add(self.SWM3D.Point3D(p0[0], p0[1], p0[2]))
            pts.Add(self.SWM3D.Point3D(p1[0], p1[1], p1[2]))
            pts.Add(self.SWM3D.Point3D(p2[0], p2[1], p2[2]))
            idx.Add(vi)
            idx.Add(vi + 1)
            idx.Add(vi + 2)
            vi += 3

        if vi == 0:
            self.ModelGeometryVisual.Content = None
            return

        mesh.Positions = pts
        mesh.TriangleIndices = idx
        self.ModelGeometryVisual.Content = self._make_model(mesh, 150, 150, 150, 235, is_building=True)  

    def _make_model(self, mesh, r, g, b, a, is_building=False):
        color = self.SWM.Color.FromArgb(a, r, g, b)
        brush = self.SWM.SolidColorBrush(color)
        diffuse = self.SWM3D.DiffuseMaterial(brush)
        
        if is_building:
            model = self.SWM3D.GeometryModel3D(mesh, diffuse)
            model.BackMaterial = diffuse
            return model
            
        emissive_color = self.SWM.Color.FromArgb(a, int(r*0.6), int(g*0.6), int(b*0.6))
        emissive_brush = self.SWM.SolidColorBrush(emissive_color)
        emissive = self.SWM3D.EmissiveMaterial(emissive_brush)
        
        mat_group = self.SWM3D.MaterialGroup()
        mat_group.Children.Add(diffuse)
        mat_group.Children.Add(emissive)

        model = self.SWM3D.GeometryModel3D(mesh, mat_group)
        model.BackMaterial = mat_group
        return model

    def update_positions(self, top_z, cut_z, bot_z, top_unlimited=False, bot_unlimited=False):
        cut_y = self._to_scene_y(cut_z)
        self.CutPlaneVisual.Transform = self.SWM3D.TranslateTransform3D(0, cut_y, 0)

        if top_unlimited:
            self.TopPlaneVisual.Content = None
        else:
            if self.TopPlaneVisual.Content is None:
                self.TopPlaneVisual.Content = self._top_mesh_model
            top_y = self._to_scene_y(top_z)
            self.TopPlaneVisual.Transform = self.SWM3D.TranslateTransform3D(0, top_y, 0)
            
        if bot_unlimited:
            self.BottomPlaneVisual.Content = None
        else:
            if self.BottomPlaneVisual.Content is None:
                self.BottomPlaneVisual.Content = self._bot_mesh_model
            bot_y = self._to_scene_y(bot_z)
            self.BottomPlaneVisual.Transform = self.SWM3D.TranslateTransform3D(0, bot_y, 0)


    def _init_camera_orbit(self):
        import math
        self.math = math
        cam = self.MainCamera
        pos = cam.Position
        self._orbit_distance = self.math.sqrt(pos.X ** 2 + pos.Y ** 2 + pos.Z ** 2)
        self._orbit_azimuth = self.math.atan2(pos.Z, pos.X)
        ratio = pos.Y / self._orbit_distance if self._orbit_distance > 0 else 0.0
        ratio = max(-1.0, min(1.0, ratio))
        self._orbit_elevation = self.math.asin(ratio)
        self._dragging = False
        self._last_mouse_pos = None

    def _update_camera(self):
        d = self._orbit_distance
        az = self._orbit_azimuth
        el = self._orbit_elevation
        x = d * self.math.cos(el) * self.math.cos(az)
        z = d * self.math.cos(el) * self.math.sin(az)
        y = d * self.math.sin(el)
        self.MainCamera.Position = self.SWM3D.Point3D(x, y, z)
        self.MainCamera.LookDirection = self.SWM3D.Vector3D(-x, -y, -z)

    def OnViewportMouseDown(self, sender, args):
        try:
            self._dragging = True
            self._last_mouse_pos = args.GetPosition(sender)
            sender.CaptureMouse()
        except Exception:
            pass

    def OnViewportMouseMove(self, sender, args):
        try:
            if not self._dragging or self._last_mouse_pos is None:
                return
            pos = args.GetPosition(sender)
            dx = pos.X - self._last_mouse_pos.X
            dy = pos.Y - self._last_mouse_pos.Y
            self._last_mouse_pos = pos

            sensitivity = 0.01
            self._orbit_azimuth -= dx * sensitivity
            self._orbit_elevation += dy * sensitivity

            max_el = 1.48  
            self._orbit_elevation = max(-max_el, min(max_el, self._orbit_elevation))
            self._update_camera()
        except Exception:
            pass

    def OnViewportMouseUp(self, sender, args):
        try:
            self._dragging = False
            self._last_mouse_pos = None
            sender.ReleaseMouseCapture()
        except Exception:
            pass

    def OnViewportMouseWheel(self, sender, args):
        try:
            notches = args.Delta / 120.0  
            scale = 0.9 ** notches
            self._orbit_distance *= scale
            min_dist = 1.5
            max_dist = 60.0
            self._orbit_distance = max(min_dist, min(max_dist, self._orbit_distance))
            self._update_camera()
        except Exception:
            pass

# ---------------------------------------------------------
# Main modeless window
# ---------------------------------------------------------
class ViewRangeWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)

        self.doc = revit.doc
        self.uiapp = __revit__
        self.DB = DB
        self.clr = clr
        self.Double = Double
        self.Canvas = Canvas
        self.Key = Key
        self.SWM = SWM
        self.SWM3D = SWM3D
        self.Mini3DWindow = Mini3DWindow
        
        # NEW: Throttle tracker initialization
        self._last_slider_time = 0

        # NEW: Explicit FileStream Disposal
        try:
            script_dir = os.path.dirname(__file__)
            icon_path = os.path.join(script_dir, "icon.png")
                
            if os.path.exists(icon_path):
                stream = FileStream(icon_path, FileMode.Open, FileAccess.Read)
                try:
                    bitmap = BitmapImage()
                    bitmap.BeginInit()
                    bitmap.CacheOption = BitmapCacheOption.OnLoad
                    bitmap.StreamSource = stream
                    bitmap.EndInit()
                    self.UI_Icon.Source = bitmap
                finally:
                    stream.Dispose()
        except Exception:
            pass

        self.last_applied_top = None
        self.last_applied_cut = None
        self.last_applied_bot = None
        self._idling_attached = False
        self._error_count = 0
        self._max_errors = 5

        self._overridden_ids = set()          
        self._last_override_enabled = False
        self._last_override_cut = None
        self._solid_fill_id = None            
        self._cut_categories = None           

        self._mini3d_window = None
        self._conceptual_categories = None    

        self._cached_model_elements = None
        self._cached_model_bounds = None
        self._cache_outdated = True
        self._doc_changed_attached = False

        try:
            self.uiapp.Application.DocumentChanged += self.OnDocumentChanged
            self._doc_changed_attached = True
        except Exception:
            pass

        active_view = self.doc.ActiveView
        if not isinstance(active_view, self.DB.ViewPlan):
            return

        self._cut_categories = [
            self.DB.BuiltInCategory.OST_Walls,
            self.DB.BuiltInCategory.OST_Columns,
            self.DB.BuiltInCategory.OST_StructuralColumns,
            self.DB.BuiltInCategory.OST_StructuralFraming,
            self.DB.BuiltInCategory.OST_CurtainWallMullions,
        ]

        self._conceptual_categories = [
            self.DB.BuiltInCategory.OST_Walls,
            self.DB.BuiltInCategory.OST_Floors,
            self.DB.BuiltInCategory.OST_Roofs,
            self.DB.BuiltInCategory.OST_Columns,
            self.DB.BuiltInCategory.OST_StructuralColumns,
            self.DB.BuiltInCategory.OST_StructuralFraming,
        ]

        levels = self.DB.FilteredElementCollector(self.doc).OfClass(self.DB.Level).ToElements()
        if levels:
            min_elev = min([l.Elevation for l in levels])
            max_elev = max([l.Elevation for l in levels])
        else:
            min_elev, max_elev = 0.0, 100.0

        self.view_elev = active_view.GenLevel.Elevation if active_view.GenLevel else 0.0
        current_vr = active_view.GetViewRange()
        
        top_lvl = current_vr.GetLevelId(self.DB.PlanViewPlane.TopClipPlane)
        bot_lvl = current_vr.GetLevelId(self.DB.PlanViewPlane.BottomClipPlane)
        
        is_top_unlim = (top_lvl == self.DB.ElementId.InvalidElementId)
        is_bot_unlim = (bot_lvl == self.DB.ElementId.InvalidElementId)

        top_ft = self._plane_abs_elevation(current_vr, self.DB.PlanViewPlane.TopClipPlane) - self.view_elev
        cut_ft = self._plane_abs_elevation(current_vr, self.DB.PlanViewPlane.CutPlane) - self.view_elev
        bot_ft = self._plane_abs_elevation(current_vr, self.DB.PlanViewPlane.BottomClipPlane) - self.view_elev

        slider_min = min_elev - self.view_elev
        slider_max = max_elev - self.view_elev

        if slider_max <= 0: slider_max = 10.0
        if cut_ft > slider_max: slider_max = cut_ft + 5.0
        if cut_ft < slider_min: slider_min = cut_ft - 5.0

        self.CutPlaneSlider.Minimum = slider_min
        self.CutPlaneSlider.Maximum = slider_max
        self.CutPlaneSlider.Value = cut_ft

        top_dist_ft = max(0.0, top_ft - cut_ft)
        bot_dist_ft = max(0.0, cut_ft - bot_ft)

        self.TopOffsetInput.Text = self._format_length(self.doc, top_dist_ft)
        self.BottomOffsetInput.Text = self._format_length(self.doc, bot_dist_ft)
        self.CutPlaneValueInput.Text = self._format_length(self.doc, cut_ft)
        self.MaxLevelLabel.Text = "Max: " + self._format_length(self.doc, slider_max)
        self.MinLevelLabel.Text = "Min: " + self._format_length(self.doc, slider_min)

        self.TopUnlimitedToggle.IsChecked = is_top_unlim
        self.BotUnlimitedToggle.IsChecked = is_bot_unlim
        self.TopOffsetInput.IsEnabled = not is_top_unlim
        self.BottomOffsetInput.IsEnabled = not is_bot_unlim
        self.TopOffsetInput.Opacity = 0.5 if is_top_unlim else 1.0
        self.BottomOffsetInput.Opacity = 0.5 if is_bot_unlim else 1.0

        self.uiapp.Idling += self.OnIdling
        self._idling_attached = True

    def OnDocumentChanged(self, sender, args):
        self._cache_outdated = True

    def OnTopUnlimitedToggled(self, sender, args):
        is_unlimited = bool(self.TopUnlimitedToggle.IsChecked)
        self.TopOffsetInput.IsEnabled = not is_unlimited
        self.TopOffsetInput.Opacity = 0.5 if is_unlimited else 1.0

    def OnBotUnlimitedToggled(self, sender, args):
        is_unlimited = bool(self.BotUnlimitedToggle.IsChecked)
        self.BottomOffsetInput.IsEnabled = not is_unlimited
        self.BottomOffsetInput.Opacity = 0.5 if is_unlimited else 1.0

    def OnHeaderDrag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def OnCloseClicked(self, sender, args):
        self.Close()

    def _get_length_type(self):
        try:
            return self.DB.SpecTypeId.Length
        except AttributeError:
            return self.DB.UnitType.UT_Length

    def _parse_length(self, doc, string_val):
        parsed_val = self.clr.Reference[self.Double]()
        try:
            success = self.DB.UnitFormatUtils.TryParse(
                doc.GetUnits(), self._get_length_type(), string_val, parsed_val)
            if success:
                return parsed_val.Value
        except Exception:
            pass
        return None

    def _format_length(self, doc, internal_val):
        try:
            return self.DB.UnitFormatUtils.Format(
                doc.GetUnits(), self._get_length_type(), internal_val, False)
        except Exception:
            return str(internal_val)

    def _plane_abs_elevation(self, view_range, plane):
        try:
            level_id = view_range.GetLevelId(plane)
            if level_id == self.DB.ElementId.InvalidElementId:
                return 10000.0 if plane == self.DB.PlanViewPlane.TopClipPlane else -10000.0
            
            offset = view_range.GetOffset(plane)
            base_elev = 0.0
            if level_id is not None and level_id != self.DB.ElementId.InvalidElementId:
                level = self.doc.GetElement(level_id)
                if level is not None:
                    base_elev = level.Elevation
            return base_elev + offset
        except Exception:
            return view_range.GetOffset(plane)

    def _set_plane_absolute(self, view_range, plane, abs_elevation, is_unlimited=False):
        if is_unlimited:
            view_range.SetLevelId(plane, self.DB.ElementId.InvalidElementId)
            return

        try:
            level_id = view_range.GetLevelId(plane)
            if level_id == self.DB.ElementId.InvalidElementId:
                active_view = self.doc.ActiveView
                view_range.SetLevelId(plane, active_view.GenLevel.Id)
                level_id = active_view.GenLevel.Id
        except Exception:
            pass

        try:
            base_elev = 0.0
            if level_id is not None and level_id != self.DB.ElementId.InvalidElementId:
                level = self.doc.GetElement(level_id)
                if level is not None:
                    base_elev = level.Elevation
            view_range.SetOffset(plane, abs_elevation - base_elev)
        except Exception:
            view_range.SetOffset(plane, abs_elevation - self.view_elev)

    def _get_solid_fill_pattern_id(self, doc):
        if self._solid_fill_id is not None:
            return self._solid_fill_id
        try:
            patterns = self.DB.FilteredElementCollector(doc).OfClass(self.DB.FillPatternElement).ToElements()
            for fp in patterns:
                try:
                    if fp.GetFillPattern().IsSolidFill:
                        self._solid_fill_id = fp.Id
                        return self._solid_fill_id
                except Exception:
                    continue
        except Exception:
            pass
        self._solid_fill_id = self.DB.ElementId.InvalidElementId
        return self._solid_fill_id

    def _get_cutting_element_ids(self, doc, active_view, cut_elev):
        ids = set()
        try:
            target_cats = set(int(c) for c in self._cut_categories)
            collector = self.DB.FilteredElementCollector(doc, active_view.Id).WhereElementIsNotElementType()
            for el in collector:
                try:
                    cat = el.Category
                    if cat is None or element_id_value(cat.Id) not in target_cats:
                        continue
                    bbox = el.get_BoundingBox(active_view)
                    if bbox is None:
                        continue
                    if bbox.Min.Z <= cut_elev <= bbox.Max.Z:
                        ids.add(el.Id)
                except Exception:
                    continue
        except Exception:
            pass
        return ids

    def _apply_graphics_overrides(self, doc, active_view, elem_ids):
        solid_id = self._get_solid_fill_pattern_id(doc)
        ogs = self.DB.OverrideGraphicSettings()
        try:
            red = self.DB.Color(255, 0, 0)
            ogs.SetCutForegroundPatternColor(red)
            ogs.SetCutForegroundPatternId(solid_id)
            ogs.SetCutForegroundPatternVisible(True)
        except Exception:
            pass
        for eid in elem_ids:
            try:
                active_view.SetElementOverrides(eid, ogs)
            except Exception:
                continue

    def _clear_graphics_overrides(self, active_view, elem_ids):
        empty = self.DB.OverrideGraphicSettings()
        for eid in elem_ids:
            try:
                active_view.SetElementOverrides(eid, empty)
            except Exception:
                continue

    def _collect_model_geometry(self, doc, active_view, max_elements=400, max_triangles=60000):
        elements = []
        boxes = []
        total_tri_count = 0
        try:
            target_cats = set(int(c) for c in self._conceptual_categories)
            opts = self.DB.Options()
            opts.ComputeReferences = False
            opts.DetailLevel = self.DB.ViewDetailLevel.Coarse
            opts.IncludeNonVisibleObjects = False

            collector = self.DB.FilteredElementCollector(doc, active_view.Id).WhereElementIsNotElementType()
            count = 0
            for el in collector:
                if count >= max_elements or total_tri_count >= max_triangles:
                    break
                try:
                    cat = el.Category
                    if cat is None or element_id_value(cat.Id) not in target_cats:
                        continue

                    bbox = el.get_BoundingBox(active_view)
                    if bbox is None:
                        continue
                    bmin = (bbox.Min.X, bbox.Min.Y, bbox.Min.Z)
                    bmax = (bbox.Max.X, bbox.Max.Y, bbox.Max.Z)
                    boxes.append((bmin, bmax))

                    el_triangles = []
                    geom = el.get_Geometry(opts)
                    if geom is not None:
                        remaining = max_triangles - total_tri_count
                        self._extract_triangles(geom, el_triangles, 0, remaining)

                    if el_triangles:
                        elements.append((bmin, bmax, el_triangles))
                        total_tri_count += len(el_triangles)

                    count += 1
                except Exception:
                    continue
        except Exception:
            pass
        return elements, boxes

    def _extract_triangles(self, geom_elem, triangles, depth, max_triangles):
        try:
            for obj in geom_elem:
                if len(triangles) >= max_triangles:
                    return
                try:
                    if isinstance(obj, self.DB.Solid):
                        if obj.Volume <= 0:
                            continue
                        for face in obj.Faces:
                            if len(triangles) >= max_triangles:
                                return
                            try:
                                mesh = face.Triangulate()
                                if mesh is None:
                                    continue
                                verts = mesh.Vertices
                                for i in range(mesh.NumTriangles):
                                    tri = mesh.get_Triangle(i)
                                    p0 = verts[tri.get_Index(0)]
                                    p1 = verts[tri.get_Index(1)]
                                    p2 = verts[tri.get_Index(2)]
                                    triangles.append((
                                        (p0.X, p0.Y, p0.Z),
                                        (p1.X, p1.Y, p1.Z),
                                        (p2.X, p2.Y, p2.Z),
                                    ))
                            except Exception:
                                continue
                    elif depth < 1 and isinstance(obj, self.DB.GeometryInstance):
                        inst_geom = obj.GetInstanceGeometry()
                        if inst_geom is not None:
                            self._extract_triangles(inst_geom, triangles, depth + 1, max_triangles)
                except Exception:
                    continue
        except Exception:
            pass

    def _overall_bounds(self, boxes):
        if not boxes:
            return None
        min_x = min(b[0][0] for b in boxes)
        min_y = min(b[0][1] for b in boxes)
        min_z = min(b[0][2] for b in boxes)
        max_x = max(b[1][0] for b in boxes)
        max_y = max(b[1][1] for b in boxes)
        max_z = max(b[1][2] for b in boxes)
        return (min_x, min_y, min_z), (max_x, max_y, max_z)

    def _close_mini3d(self):
        if self._mini3d_window is not None:
            try:
                self._mini3d_window.Close()
            except Exception:
                pass
            self._mini3d_window = None

    def _on_mini3d_closed(self, sender, args):
        self._mini3d_window = None
        try:
            self.Mini3DCheckBox.IsChecked = False
        except Exception:
            pass

    def _disable_mini3d(self, reason):
        self._close_mini3d()
        try:
            self.Mini3DCheckBox.IsChecked = False
        except Exception:
            pass

    def _update_mini3d(self, doc, active_view, top_dist, bot_dist, cut_val, top_unlim, bot_unlim):
        try:
            mini3d_checked = bool(self.Mini3DCheckBox.IsChecked)
        except Exception:
            mini3d_checked = False

        if mini3d_checked:
            if self._cached_model_elements is None or self._cache_outdated:
                try:
                    elements, boxes = self._collect_model_geometry(doc, active_view)
                    self._cached_model_bounds = self._overall_bounds(boxes)
                    self._cached_model_elements = elements
                    self._cache_outdated = False 
                    
                    if self._mini3d_window is not None:
                        self._mini3d_window.refresh_geometry(
                            self._cached_model_elements, 
                            self._cached_model_bounds
                        )
                except Exception:
                    pass

            if self._mini3d_window is None:
                try:
                    mini3d_path = os.path.join(os.path.dirname(__file__), 'mini3d.xaml')
                    self._mini3d_window = self.Mini3DWindow(
                        mini3d_path, 
                        self.SWM, 
                        self.SWM3D, 
                        self._cached_model_elements, 
                        self._cached_model_bounds
                    )
                    self._mini3d_window.Closed += self._on_mini3d_closed
                    self._mini3d_window.Show()
                except Exception as e:
                    self._disable_mini3d("{0}: {1}".format(type(e).__name__, e))
                    return
        elif not mini3d_checked and self._mini3d_window is not None:
            self._close_mini3d()
            return

        if self._mini3d_window is None:
            return

        top_z = self.view_elev + cut_val + top_dist
        cut_z = self.view_elev + cut_val
        bot_z = self.view_elev + cut_val - bot_dist

        try:
            self._mini3d_window.update_positions(top_z, cut_z, bot_z, top_unlim, bot_unlim)
        except Exception as e:
            self._disable_mini3d("{0}: {1}".format(type(e).__name__, e))

    def OnSliderValueChanged(self, sender, args):
        try:
            # NEW: Log time to throttle OnIdling
            self._last_slider_time = System.Environment.TickCount

            if not (hasattr(self, 'CutPlaneValueInput') and hasattr(self, 'doc')):
                return

            val = self.CutPlaneSlider.Value
            if not self.CutPlaneValueInput.IsKeyboardFocusWithin:
                self.CutPlaneValueInput.Text = self._format_length(self.doc, val)

            track_height = self.CutPlaneSlider.Height  
            min_v = self.CutPlaneSlider.Minimum
            max_v = self.CutPlaneSlider.Maximum
            span = max_v - min_v
            proportion = (val - min_v) / span if span > 0 else 0.5

            label_h = self.CutValueBorder.ActualHeight
            if label_h <= 0:
                label_h = 26.0  

            top = (1.0 - proportion) * track_height - (label_h / 2.0)
            top = max(0.0, min(top, track_height - label_h))

            self.Canvas.SetTop(self.CutValueBorder, top)
        except Exception:
            pass

    def OnCutPlaneValueKeyDown(self, sender, args):
        try:
            if args.Key == self.Key.Enter:
                self._commit_cut_plane_value()
        except Exception:
            pass

    def OnCutPlaneValueCommitted(self, sender, args):
        try:
            self._commit_cut_plane_value()
        except Exception:
            pass

    def _commit_cut_plane_value(self):
        val = self._parse_length(self.doc, self.CutPlaneValueInput.Text)
        if val is None:
            self.CutPlaneValueInput.Text = self._format_length(self.doc, self.CutPlaneSlider.Value)
            return
        val = max(self.CutPlaneSlider.Minimum, min(val, self.CutPlaneSlider.Maximum))
        self.CutPlaneSlider.Value = val
        self.CutPlaneValueInput.Text = self._format_length(self.doc, val)

    def OnWindowClosed(self, sender, args):
        if self._idling_attached:
            try:
                self.uiapp.Idling -= self.OnIdling
            except Exception:
                pass
            self._idling_attached = False
            
        if self._doc_changed_attached:
            try:
                self.uiapp.Application.DocumentChanged -= self.OnDocumentChanged
            except Exception:
                pass
            self._doc_changed_attached = False

        self._close_mini3d()

        try:
            if self._overridden_ids:
                uidoc = self.uiapp.ActiveUIDocument
                if uidoc and uidoc.Document and uidoc.Document.IsValidObject:
                    doc = uidoc.Document
                    active_view = uidoc.ActiveView
                    t = self.DB.Transaction(doc, "Clear Live View Range Overrides")
                    t.Start()
                    try:
                        self._clear_graphics_overrides(active_view, self._overridden_ids)
                        t.Commit()
                    except Exception:
                        if t.GetStatus() == self.DB.TransactionStatus.Started:
                            t.RollBack()
                    finally:
                        t.Dispose()
                self._overridden_ids = set()
        except Exception:
            pass

    def OnIdling(self, sender, args):
        try:
            # NEW: Throttle check. If slider was moved < 100ms ago, skip execution
            if (System.Environment.TickCount - self._last_slider_time) < 100:
                return

            if not self.doc or not self.doc.IsValidObject:
                self.OnWindowClosed(None, None)
                return

            uidoc = sender.ActiveUIDocument
            if not uidoc:
                return
            doc = uidoc.Document
            active_view = uidoc.ActiveView
            if not isinstance(active_view, self.DB.ViewPlan):
                return

            cut_val = self.CutPlaneSlider.Value

            top_unlimited = False
            try: top_unlimited = bool(self.TopUnlimitedToggle.IsChecked)
            except: pass

            bot_unlimited = False
            try: bot_unlimited = bool(self.BotUnlimitedToggle.IsChecked)
            except: pass

            if top_unlimited:
                top_val = float('inf')
                top_dist = 0.0
            else:
                top_dist_raw = self._parse_length(self.doc, self.TopOffsetInput.Text)
                if top_dist_raw is None: return
                top_dist = abs(top_dist_raw)
                top_val = cut_val + top_dist

            if bot_unlimited:
                bot_val = float('-inf')
                bot_dist = 0.0
            else:
                bot_dist_raw = self._parse_length(self.doc, self.BottomOffsetInput.Text)
                if bot_dist_raw is None: return
                bot_dist = abs(bot_dist_raw)
                bot_val = cut_val - bot_dist

            if not (top_val >= cut_val >= bot_val):
                return

            self._update_mini3d(doc, active_view, top_dist, bot_dist, cut_val, top_unlimited, bot_unlimited)

            view_range_changed = (
                top_val != self.last_applied_top or
                cut_val != self.last_applied_cut or
                bot_val != self.last_applied_bot
            )

            try:
                overrides_enabled = bool(self.GraphicsOverrideCheckBox.IsChecked)
            except Exception:
                overrides_enabled = False

            overrides_need_refresh = overrides_enabled and (
                view_range_changed or
                overrides_enabled != self._last_override_enabled or
                cut_val != self._last_override_cut
            )
            overrides_need_clear = (not overrides_enabled) and self._overridden_ids

            if not view_range_changed and not overrides_need_refresh and not overrides_need_clear:
                return

            t = self.DB.Transaction(doc, "Live View Range Update")
            t.Start()
            try:
                if view_range_changed:
                    view_range = active_view.GetViewRange()

                    top_abs = self.view_elev + top_dist + cut_val
                    cut_abs = self.view_elev + cut_val
                    bot_abs = self.view_elev + cut_val - bot_dist

                    is_ceiling_plan = False
                    try:
                        is_ceiling_plan = (active_view.ViewType == self.DB.ViewType.CeilingPlan)
                    except Exception:
                        pass
                        
                    depth_abs = top_abs if is_ceiling_plan else bot_abs
                    depth_unlimited = top_unlimited if is_ceiling_plan else bot_unlimited

                    self._set_plane_absolute(view_range, self.DB.PlanViewPlane.TopClipPlane, top_abs, top_unlimited)
                    self._set_plane_absolute(view_range, self.DB.PlanViewPlane.CutPlane, cut_abs, False)
                    self._set_plane_absolute(view_range, self.DB.PlanViewPlane.BottomClipPlane, bot_abs, bot_unlimited)
                    self._set_plane_absolute(view_range, self.DB.PlanViewPlane.ViewDepthPlane, depth_abs, depth_unlimited)
                    active_view.SetViewRange(view_range)

                if overrides_enabled:
                    cut_elev = self.view_elev + cut_val
                    new_ids = self._get_cutting_element_ids(doc, active_view, cut_elev)
                    additional_ids = new_ids - self._overridden_ids
                    if additional_ids:
                        self._apply_graphics_overrides(doc, active_view, additional_ids)
                        self._overridden_ids = self._overridden_ids | new_ids
                    self._last_override_cut = cut_val
                elif self._overridden_ids:
                    self._clear_graphics_overrides(active_view, self._overridden_ids)
                    self._overridden_ids = set()

                t.Commit()

                self.last_applied_top = top_val
                self.last_applied_cut = cut_val
                self.last_applied_bot = bot_val
                self._last_override_enabled = overrides_enabled
                self._error_count = 0
            except Exception as e:
                if t.GetStatus() == self.DB.TransactionStatus.Started:
                    t.RollBack()
                self._report_error("Live update transaction", e)
            finally:
                t.Dispose()
        except Exception as e:
            self._report_error("OnIdling", e)

    def _report_error(self, where, exc):
        self._error_count += 1
        if self._error_count >= self._max_errors:
            self.OnWindowClosed(None, None)
            try:
                forms.alert(
                    "Live View Range stopped updating after repeated "
                    "errors. Last error:\n\n{0}: {1}".format(
                        type(exc).__name__, exc)
                )
            except Exception:
                pass