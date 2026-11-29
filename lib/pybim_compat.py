# -*- coding: utf-8 -*-
"""pyBIM compatibility helpers for Revit 2024, 2025 and 2026.

Revit 2025+ runs on .NET 8, which changes two things the pyBIM tools relied on:
  * 'from System import Uri' fails (Uri lives in System.Private.Uri).
  * ElementId.IntegerValue was removed in Revit 2026 (ElementId.Value exists from 2024).

Import from here instead of using those directly:
    from pybim_compat import element_id_value, load_bitmap
"""


def element_id_value(element_id):
    """Integer value of an ElementId on every supported Revit version."""
    try:
        return element_id.Value  # Revit 2024+
    except Exception:
        return element_id.IntegerValue  # Revit 2023 and older


def load_bitmap(path):
    """Load an image file as a frozen WPF BitmapImage without using System.Uri.

    Returns None if the file is missing or cannot be loaded, so a missing logo
    or icon never stops a tool from running.
    """
    stream = None
    try:
        import clr
        clr.AddReference("PresentationCore")
        from System.IO import FileStream, FileMode, FileAccess, FileShare
        from System.Windows.Media.Imaging import BitmapImage, BitmapCacheOption

        stream = FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read)
        bitmap = BitmapImage()
        bitmap.BeginInit()
        bitmap.CacheOption = BitmapCacheOption.OnLoad  # read fully, then release the file
        bitmap.StreamSource = stream
        bitmap.EndInit()
        bitmap.Freeze()
        return bitmap
    except Exception:
        return None
    finally:
        if stream is not None:
            try:
                stream.Close()
            except Exception:
                pass
