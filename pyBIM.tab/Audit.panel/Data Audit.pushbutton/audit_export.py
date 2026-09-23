# -*- coding: utf-8 -*-
"""
audit_export.py - report writer for the Pre-Export IFC Data Audit tool.

Touches no Revit API. Shows no dialogs. Returns the saved file path, or
raises with a message the caller can display.
"""

import os
import codecs
from datetime import datetime


# ==========================================
# 1. OUTPUT LOCATION
# ==========================================

def _dotnet_desktop():
    """Ask Windows where the Desktop really is.

    os.path.expanduser("~") + "Desktop" is wrong on any machine with OneDrive
    Known Folder Move enabled - the real Desktop lives under the OneDrive root
    and C:\\Users\\<name>\\Desktop does not exist at all. That is [Errno 2].
    """
    try:
        from System import Environment
        for special in ("DesktopDirectory", "Desktop"):
            try:
                folder = Environment.GetFolderPath(
                    getattr(Environment.SpecialFolder, special))
                if folder and os.path.isdir(folder):
                    return folder
            except Exception:
                continue
    except ImportError:
        pass
    return None


def _candidate_folders():
    """Ordered list of places to try, best first."""
    folders = []

    dotnet = _dotnet_desktop()
    if dotnet:
        folders.append(dotnet)

    home = os.path.expanduser("~")
    folders.append(os.path.join(home, "Desktop"))

    # Explicit OneDrive roots, in case the shell lookup is unavailable.
    for var in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        root = os.environ.get(var)
        if root:
            folders.append(os.path.join(root, "Desktop"))

    try:
        from System import Environment
        docs = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments)
        if docs:
            folders.append(docs)
    except Exception:
        pass

    folders.append(os.path.join(home, "Documents"))
    folders.append(os.environ.get("TEMP") or os.environ.get("TMP") or home)
    folders.append(home)

    ordered = []
    for f in folders:
        if f and f not in ordered:
            ordered.append(f)
    return ordered


def resolve_output_folder(preferred=None):
    """Return the first folder we can actually write a file into.

    Creates the folder if its parent exists. Raises IOError if nothing works,
    with the full list of what was tried so the message is diagnosable.
    """
    tried = []
    candidates = ([preferred] if preferred else []) + _candidate_folders()

    for folder in candidates:
        if not folder:
            continue
        tried.append(folder)
        try:
            if not os.path.isdir(folder):
                parent = os.path.dirname(folder.rstrip("\\/"))
                if not os.path.isdir(parent):
                    continue
                os.makedirs(folder)

            probe = os.path.join(folder, "~ifc_audit_probe.tmp")
            with open(probe, "wb") as fh:
                fh.write(b"ok")
            os.remove(probe)
            return folder
        except Exception:
            continue

    raise IOError(
        "No writable output folder found. Tried:\n  " + "\n  ".join(tried))


def _unique_path(folder, filename):
    """Two exports inside the same second must not clobber each other."""
    path = os.path.join(folder, filename)
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(filename)
    for i in range(1, 1000):
        candidate = os.path.join(folder, "{}({}){}".format(stem, i, ext))
        if not os.path.exists(candidate):
            return candidate
    return path


def resolve_user(generated_by=None):
    """The Revit user ID, and nothing else.

    Deliberately has NO Windows/OS fallback: the report must attribute to the
    Revit account, not to whoever happens to be logged into the machine. If
    Revit did not supply a name, the report says so rather than substituting
    a different identity.
    """
    if generated_by:
        text = str(generated_by).strip()
        if text:
            return text
    return "Not available"


# ==========================================
# 2. ENCODING HELPERS
# ==========================================

def _text(value):
    """Coerce to unicode without ever raising."""
    if value is None:
        return u""
    try:
        if isinstance(value, unicode):        # noqa: F821  IronPython 2.7
            return value
        if isinstance(value, str):
            return value.decode("utf-8", "replace")
        return unicode(value)                 # noqa: F821
    except Exception:
        try:
            return unicode(repr(value))       # noqa: F821
        except Exception:
            return u"<unprintable>"


def _csv_cell(value):
    """Manual CSV quoting.

    Deliberately not using the csv module: IronPython 2.7's writer is
    byte-oriented and raises UnicodeEncodeError on any non-ASCII element
    name (accented, CJK, or the em-dash Revit likes in family names).
    Also neutralises spreadsheet formula injection.
    """
    text = _text(value)
    text = text.replace(u"\r\n", u" ").replace(u"\r", u" ").replace(u"\n", u" ")
    if text[:1] in (u"=", u"+", u"-", u"@"):
        text = u"'" + text
    return u'"' + text.replace(u'"', u'""') + u'"'


def _html(value):
    text = _text(value)
    for src, dst in ((u"&", u"&amp;"), (u"<", u"&lt;"), (u">", u"&gt;"),
                     (u'"', u"&quot;"), (u"'", u"&#39;")):
        text = text.replace(src, dst)
    return text


# ==========================================
# 3. TEMPLATE
# ==========================================

_HTML_TEMPLATE = u"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Pre-Export IFC Audit Report Log</title>
    <style>
        body { font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f8fafc; color: #334155; padding: 30px; margin: 0; }
        .header-card { background: #ffffff; padding: 20px 25px; border-radius: 12px; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.05); margin-bottom: 25px; border-left: 5px solid #475569; }
        h2 { margin: 0 0 5px 0; color: #1e293b; font-size: 22px; }
        p { margin: 0; color: #64748b; font-size: 13px; }
        table { width: 100%; border-collapse: collapse; background: #ffffff; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.05); }
        th, td { padding: 14px 18px; text-align: left; font-size: 14px; }
        th { background-color: #475569; color: #ffffff; font-weight: 600; text-transform: uppercase; font-size: 12px; letter-spacing: 0.5px; }
        tr { border-bottom: 1px solid #e2e8f0; }
        tr:nth-child(even) { background-color: #f8fafc; }
        .id-badge { font-family: monospace; background: #e2e8f0; padding: 3px 8px; border-radius: 4px; color: #334155; font-weight: bold; }
        @media print { body { background: #ffffff; padding: 0; } table, .header-card { box-shadow: none; } }
    </style>
</head>
<body>
    <div class="header-card">
        <h2>Pre-Export IFC Data Audit Log</h2>
        <p>Generated by = <strong>__USER__</strong> &nbsp;&bull;&nbsp; __STAMP__ &nbsp;&bull;&nbsp; __COUNT__ issue(s) recorded</p>
    </div>
    <table>
        <thead>
            <tr><th>Missing Requirement</th><th>Element Name</th><th>Level</th><th>Element ID</th></tr>
        </thead>
        <tbody>
__ROWS__
        </tbody>
    </table>
</body>
</html>
"""


# ==========================================
# 4. PUBLIC ENTRY POINT
# ==========================================

def export_reports(extracted_payload, format_choice, target_folder=None,
                   generated_by=None):
    """Write the report and return the saved file path.

    target_folder is optional - pass a user-picked folder to override the
    automatic Desktop/Documents/Temp resolution.
    """
    payload = list(extracted_payload or [])
    folder = resolve_output_folder(target_folder)
    user = resolve_user(generated_by)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    is_csv = "csv" in _text(format_choice).lower()
    ext = "csv" if is_csv else "html"

    export_path = _unique_path(
        folder, "IFC_Missing_Requirements_{}.{}".format(timestamp, ext))

    if is_csv:
        lines = []
        lines.append(u",".join([_csv_cell(u"Generated by"), _csv_cell(user)]))
        lines.append(u",".join([_csv_cell(u"Generated on"),
                                _csv_cell(datetime.now().strftime("%d %b %Y, %H:%M"))]))
        lines.append(u"")
        lines.append(u",".join([_csv_cell(u"Missing Requirement Group"),
                            _csv_cell(u"Element Name Description"),
                            _csv_cell(u"Level"),
                            _csv_cell(u"Revit Element ID")]))
        for data in payload:
            lines.append(u",".join([_csv_cell(data.get("category")),
                                    _csv_cell(data.get("name")),
                                    _csv_cell(data.get("level")),
                                    _csv_cell(data.get("id_str"))]))
        # utf-8-sig so Excel reads accented names correctly on double-click.
        with codecs.open(export_path, "w", encoding="utf-8-sig") as fh:
            fh.write(u"\r\n".join(lines) + u"\r\n")

    else:
        rows = []
        for data in payload:
            rows.append(
                u'            <tr><td>{}</td><td>{}</td><td>{}</td>'
                u'<td><span class="id-badge">{}</span></td></tr>'.format(
                    _html(data.get("category")),
                    _html(data.get("name")),
                    _html(data.get("level")),
                    _html(data.get("id_str"))))

        if not rows:
            rows = [u'            <tr><td colspan="4" style="text-align:center;'
                    u'color:#94a3b8;padding:30px;">No missing requirements '
                    u'found.</td></tr>']

        html = _HTML_TEMPLATE \
            .replace(u"__USER__", _html(user)) \
            .replace(u"__STAMP__", _html(datetime.now().strftime("%d %b %Y, %H:%M"))) \
            .replace(u"__COUNT__", _text(len(payload))) \
            .replace(u"__ROWS__", u"\n".join(rows))

        with codecs.open(export_path, "w", encoding="utf-8") as fh:
            fh.write(html)

    if not os.path.exists(export_path):
        raise IOError("Write completed but the file is missing: " + export_path)

    return export_path
