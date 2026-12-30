# -*- coding: utf-8 -*-
__title__ = 'Setup\nEngine'
__author__ = 'Detail Tracer'
__doc__ = """One-time setup (or repair) of the tracing engine.

Creates a private Python environment in %APPDATA%\\DetailTracer and installs
numpy, opencv-contrib-python and pymupdf into it (about 150 MB download).
Nothing is installed into Revit or pyRevit."""

import os
import tempfile
import shutil

from pyrevit import forms, script

# importing engine_client first loads the .NET 8 Process assembly (Revit 2025+)
from dtracer import engine_client as ec
from System.Diagnostics import Process, ProcessStartInfo


def _health():
    """Return (ok, text) describing the current engine."""
    work = tempfile.mkdtemp(prefix='dtracer_')
    try:
        info = ec.selfcheck(work)
    except Exception as e:
        return False, 'Engine found but could not be started:\n%s' % e
    finally:
        shutil.rmtree(work, ignore_errors=True)
    lines = ['Python  %s' % info.get('python'),
             'numpy   %s' % info.get('numpy'),
             'OpenCV  %s  (contrib: %s)' % (info.get('cv2'), info.get('ximgproc')),
             'PyMuPDF %s' % (info.get('pymupdf') or info.get('fitz'))]
    return bool(info.get('ok') and info.get('pdf')), '\n'.join(lines)


def main():
    if ec.get_python():
        ok, text = _health()
        if ok:
            choice = forms.alert('The tracing engine is installed and working.\n\n' + text,
                                 title='Setup Engine', options=['Close', 'Reinstall / repair'])
            if choice != 'Reinstall / repair':
                script.exit()
        else:
            forms.alert('The engine needs repair.\n\n' + text, title='Setup Engine')

    choice = forms.alert(
        'This will create a private Python environment and download about 150 MB '
        '(numpy, OpenCV, PyMuPDF).\n\n'
        'It needs Python 3.9 - 3.12 installed on this PC. '
        'A console window will show the progress - Revit stays usable meanwhile.',
        title='Setup Engine',
        options=['Auto-detect Python', 'Choose python.exe ...', 'Cancel'])
    if choice is None or choice == 'Cancel':
        script.exit()

    base = ''
    if choice.startswith('Choose'):
        base = forms.pick_file(file_ext='exe') or ''
        if not base:
            script.exit()

    psi = ProcessStartInfo(ec.SETUP_BAT)
    psi.Arguments = u'"%s" "%s"' % (base, ec.VENV_DIR)
    psi.WorkingDirectory = ec.ENGINE_DIR
    psi.UseShellExecute = True
    Process.Start(psi)

    forms.alert('Setup is running in a separate console window.\n\n'
                'When it says "installed successfully", the "Trace to Detail" button is ready to use.',
                title='Setup Engine')


main()
