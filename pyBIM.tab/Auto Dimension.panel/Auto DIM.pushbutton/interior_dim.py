# -*- coding: utf-8 -*-
from Autodesk.Revit.DB import *
import math

def process_interior_dimensions(doc, view, view_z, offset_internal, selected_style, pre_selection=None):
    """
    Architectural Topological Engine:
    - Traces actual room perimeters (handles L-shapes and complex rooms).
    - Ignores exterior doors and walls.
    - Draws detailed strings for interior openings.
    - Uses a Memory Filter to guarantee NO duplicate overall strings on parallel walls.
    """
    rooms = FilteredElementCollector(doc, view.Id).OfCategory(BuiltInCategory.OST_Rooms).ToElements()
    valid_rooms = [r for r in rooms if r.Area > 0]

    if not valid_rooms:
        print("Skipped: No enclosed 'Room' elements found in this view.")
        return

    options = SpatialElementBoundaryOptions()
    options.SpatialElementBoundaryLocation = SpatialElementBoundaryLocation.Finish
    geom_options = Options()
    geom_options.ComputeReferences = True
    geom_options.IncludeNonVisibleObjects = True

    # Helper: Identify if an opening or its host wall is Exterior
    def is_exterior_opening(elem, host_wall):
        if host_wall:
            w_func = host_wall.get_Parameter(BuiltInParameter.FUNCTION_PARAM)
            if w_func and w_func.AsInteger() == 1: return True
        if elem:
            e_func = elem.get_Parameter(BuiltInParameter.FUNCTION_PARAM)
            if e_func and e_func.AsInteger() == 1: return True
        return False

    # Helper: Get corner references from intersecting parallel walls & separation lines
    def get_capping_ref(target_id, target_pt, expected_normal):
        elem = doc.GetElement(target_id)
        if not elem: return None
        if isinstance(elem, Wall):
            ge = elem.get_Geometry(geom_options)
            if not ge: return None
            best_ref = None
            min_dist = 9999
            for go in ge:
                if isinstance(go, Solid):
                    for face in go.Faces:
                        if isinstance(face, PlanarFace):
                            if abs(face.FaceNormal.DotProduct(expected_normal)) > 0.9:
                                proj = face.Project(target_pt)
                                if proj is not None:
                                    dist = abs(proj.Distance)
                                    if dist < 1.0:
                                        if dist < min_dist:
                                            min_dist = dist
                                            for eloop in face.EdgeLoops:
                                                for edge in eloop:
                                                    c = edge.AsCurve()
                                                    if isinstance(c, Line) and abs(c.Direction.Z) > 0.9:
                                                        best_ref = edge.Reference
                                                        break
            return best_ref
        elif isinstance(elem, ModelCurve):
            curve = elem.GeometryCurve
            if isinstance(curve, Line):
                if abs(curve.Direction.DotProduct(expected_normal)) < 0.1:
                    return curve.Reference
        return None

    for room in valid_rooms:
        boundaries = room.GetBoundarySegments(options)
        if not boundaries: continue
        
        main_loop = boundaries[0]
        n_segments = len(main_loop)
        if n_segments == 0: continue
        
        bbox = room.get_BoundingBox(view)
        if not bbox: continue
        room_center = XYZ((bbox.Min.X + bbox.Max.X) / 2.0, (bbox.Min.Y + bbox.Max.Y) / 2.0, view_z)
        
        drawn_overall_signatures = set()

        # Analyze every wall of the room topologically
        for i in range(n_segments):
            segment = main_loop[i]
            prev_segment = main_loop[(i - 1 + n_segments) % n_segments]
            next_segment = main_loop[(i + 1) % n_segments]
            
            curve = segment.GetCurve()
            if not isinstance(curve, Line): continue
            direction = curve.Direction
            
            z_axis = XYZ(0, 0, 1)
            inward_vector = z_axis.CrossProduct(direction).Normalize()
            
            mid_pt = curve.Evaluate(0.5, True)
            mid_pt_z = XYZ(mid_pt.X, mid_pt.Y, view_z)
            
            # Guarantee offset pushes toward room center
            to_center = (room_center - mid_pt_z).Normalize()
            if inward_vector.DotProduct(to_center) < 0:
                inward_vector = inward_vector.Negate()
                
            translation = inward_vector.Multiply(offset_internal)
            pt1 = curve.GetEndPoint(0)
            pt2 = curve.GetEndPoint(1)
            
            p1_offset = pt1.Add(translation).Subtract(direction.Multiply(2.0))
            p2_offset = pt2.Add(translation).Add(direction.Multiply(2.0))
            
            # Base cut line for Detailed strings
            cut_line_det = Line.CreateBound(XYZ(p1_offset.X, p1_offset.Y, view_z), XYZ(p2_offset.X, p2_offset.Y, view_z))
            
            ref_dict = {}
            
            # Get the parallel walls for overall Width/Length caps
            ref_start = get_capping_ref(prev_segment.ElementId, pt1, direction)
            ref_end = get_capping_ref(next_segment.ElementId, pt2, direction)
            if ref_start: ref_dict[round(pt1.DotProduct(direction), 3)] = ref_start
            if ref_end: ref_dict[round(pt2.DotProduct(direction), 3)] = ref_end
            
            c1, c2 = pt1.DotProduct(direction), pt2.DotProduct(direction)
            min_c, max_c = min(c1, c2), max(c1, c2)
            
            current_wall = doc.GetElement(segment.ElementId)
            has_interior_openings = False
            
            # Extract Doors/Windows if applicable
            if isinstance(current_wall, Wall):
                valid_openings = []
                try:
                    inserts = current_wall.FindInserts(True, True, True, True)
                    for insert_id in inserts:
                        insert_elem = doc.GetElement(insert_id)
                        if isinstance(insert_elem, FamilyInstance):
                            cat_id = insert_elem.Category.Id.IntegerValue
                            if cat_id in [int(BuiltInCategory.OST_Doors), int(BuiltInCategory.OST_Windows)]:
                                # Check if it's an exterior door/wall (Skip if true)
                                if not is_exterior_opening(insert_elem, current_wall):
                                    loc_pt = insert_elem.Location.Point
                                    d_coord = loc_pt.DotProduct(direction)
                                    if min_c - 0.5 <= d_coord <= max_c + 0.5:
                                        has_interior_openings = True
                                        valid_openings.append(d_coord)
                                        try:
                                            center_refs = insert_elem.GetReferences(FamilyInstanceReferenceType.CenterLeftRight)
                                            if center_refs and len(center_refs) > 0: 
                                                ref_dict[round(d_coord, 3)] = center_refs[0]
                                        except: pass
                except: pass

                if has_interior_openings:
                    ge = current_wall.get_Geometry(geom_options)
                    if ge:
                        for go in ge:
                            if isinstance(go, Solid) and go.Faces.Size > 0:
                                for face in go.Faces:
                                    if isinstance(face, PlanarFace):
                                        if abs(face.FaceNormal.DotProduct(direction)) > 0.9:
                                            for eloop in face.EdgeLoops:
                                                for edge in eloop:
                                                    c_edge = edge.AsCurve()
                                                    if isinstance(c_edge, Line) and abs(c_edge.Direction.Z) > 0.9:
                                                        coord = c_edge.GetEndPoint(0).DotProduct(direction)
                                                        if min_c + 0.1 < coord < max_c - 0.1:
                                                            # Only tag geometric jambs near confirmed interior openings
                                                            if any(abs(coord - op_coord) < 2.0 for op_coord in valid_openings):
                                                                ref = edge.Reference
                                                                if ref: ref_dict[round(coord, 3)] = ref

            # Artifact Sweeper
            keys = sorted(ref_dict.keys())
            keys_to_delete = set()
            for k_idx in range(len(keys) - 1):
                if (keys[k_idx+1] - keys[k_idx]) < 0.5: 
                    keys_to_delete.add(keys[k_idx+1])
            for k in keys_to_delete: del ref_dict[k]

            if len(ref_dict) >= 2:
                coords = sorted(ref_dict.keys())
                
                # DRAW DETAILED STRING (If interior doors exist)
                if has_interior_openings:
                    ref_arr_det = ReferenceArray()
                    for k in coords: ref_arr_det.Append(ref_dict[k])
                    try: doc.Create.NewDimension(view, cut_line_det, ref_arr_det, selected_style)
                    except: pass
                
                # PREPARE OVERALL STRING
                total_dist = round(abs(coords[-1] - coords[0]), 2)
                axis_sig = "{}_{}".format(round(abs(direction.X), 1), round(abs(direction.Y), 1))
                overall_signature = "{}_{}".format(axis_sig, total_dist)
                
                # DRAW OVERALL STRING (Only if we haven't dimensioned this exact length on this axis yet)
                if overall_signature not in drawn_overall_signatures:
                    drawn_overall_signatures.add(overall_signature)
                    
                    ref_arr_ovr = ReferenceArray()
                    ref_arr_ovr.Append(ref_dict[coords[0]])
                    ref_arr_ovr.Append(ref_dict[coords[-1]])
                    
                    # Push overall string further inside if there is a detailed string sharing the wall
                    ovr_translation = inward_vector.Multiply(offset_internal + (2.0 if has_interior_openings else 0.0))
                    p1_ovr = pt1.Add(ovr_translation).Subtract(direction.Multiply(2.0))
                    p2_ovr = pt2.Add(ovr_translation).Add(direction.Multiply(2.0))
                    cut_line_ovr = Line.CreateBound(XYZ(p1_ovr.X, p1_ovr.Y, view_z), XYZ(p2_ovr.X, p2_ovr.Y, view_z))
                    
                    try: doc.Create.NewDimension(view, cut_line_ovr, ref_arr_ovr, selected_style)
                    except: pass