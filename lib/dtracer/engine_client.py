# -*- coding: utf-8 -*-
"""
Runs the external CPython trace engine (engine/trace_engine.py) as a hidden
child process and returns its JSON result.

Why external?  pyRevit scripts run in IronPython 2.7, which cannot load
numpy / OpenCV / PyMuPDF.  The engine lives in its own virtual environment
(created by "Setup Engine") so nothing touches pyRevit's or Revit's Python.
"""
import os
import json

import clr
clr.AddReference('System')
# Revit 2025+ runs on .NET 8, where Process lives in its own assembly
for _asm in ('System.Diagnostics.Process', 'System.ComponentModel.Primitives'):
    try:
        clr.AddReference(_asm)
    except Exception:
        pass                                  # .NET Framework (Revit <= 2024): not needed
from System.Diagnostics import Process, ProcessStartInfo
from System.Text import Encoding

from dtracer import settings

# <extension>/lib/dtracer/engine_client.py  ->  <extension>
EXT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENGINE_DIR = os.path.join(EXT_DIR, 'engine')
ENGINE_SCRIPT = os.path.join(ENGINE_DIR, 'trace_engine.py')
SETUP_BAT = os.path.join(ENGINE_DIR, 'setup_engine.bat')

DATA_DIR = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'DetailTracer')
VENV_DIR = os.path.join(DATA_DIR, 'venv')
VENV_PY = os.path.join(VENV_DIR, 'Scripts', 'python.exe')


class EngineError(Exception):
    pass


def get_python():
    """Path to the engine's python.exe, or None if Setup has not been run."""
    custom = settings.get('python_path', None)
    if custom and os.path.exists(custom):
        return custom
    if os.path.exists(VENV_PY):
        return VENV_PY
    return None


def _quote(arg):
    arg = u'%s' % arg
    if arg == '' or ' ' in arg or '\t' in arg or '"' in arg:
        return u'"%s"' % arg.replace('"', '\\"')
    return arg


def run(args, timeout_s=600):
    """Run engine with `args` (list). Returns (exit_code, stdout_text, stderr_text)."""
    py = get_python()
    if not py:
        raise EngineError('The tracing engine is not installed yet.\n'
                          'Click "Setup Engine" in the Detail Tracer panel of the pyBIM tab first.')
    psi = ProcessStartInfo(py)
    psi.Arguments = u' '.join([_quote(ENGINE_SCRIPT)] + [_quote(a) for a in args])
    psi.WorkingDirectory = ENGINE_DIR
    psi.UseShellExecute = False
    psi.CreateNoWindow = True
    psi.RedirectStandardOutput = True
    psi.RedirectStandardError = True
    psi.StandardOutputEncoding = Encoding.UTF8
    psi.StandardErrorEncoding = Encoding.UTF8
    psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'

    out_lines, err_lines = [], []

    def on_out(sender, e):
        if e.Data is not None:
            out_lines.append(e.Data)

    def on_err(sender, e):
        if e.Data is not None:
            err_lines.append(e.Data)

    proc = Process()
    proc.StartInfo = psi
    proc.OutputDataReceived += on_out
    proc.ErrorDataReceived += on_err
    proc.Start()
    proc.BeginOutputReadLine()
    proc.BeginErrorReadLine()
    if not proc.WaitForExit(int(timeout_s * 1000)):
        try:
            proc.Kill()
        except Exception:
            pass
        raise EngineError('The engine did not finish within %d s and was stopped.' % timeout_s)
    proc.WaitForExit()                       # flush async output streams
    return proc.ExitCode, u'\n'.join(out_lines), u'\n'.join(err_lines)


def _read_result(path, code, err_text):
    data = None
    if os.path.exists(path):
        with open(path, 'rb') as f:
            data = json.loads(f.read().decode('utf-8'))
    if data is None:
        raise EngineError('Engine returned nothing (exit code %s).\n%s' % (code, err_text[-1500:]))
    if data.get('error'):
        raise EngineError(data['error'])
    return data


def selfcheck(work_dir):
    out = os.path.join(work_dir, 'selfcheck.json')
    code, _, err = run(['selfcheck', '--out', out], timeout_s=120)
    return _read_result(out, code, err)


def pick(work_dir, input_path, page, dpi, photo=False):
    """Open the click-two-points window. Returns dict (cancelled / px_distance)."""
    out = os.path.join(work_dir, 'pick.json')
    if os.path.exists(out):
        os.remove(out)
    args = ['pick', '--input', input_path, '--page', page, '--dpi', dpi, '--out', out]
    if photo:
        args.append('--photo')
    code, _, err = run(args, timeout_s=1800)
    return _read_result(out, code, err)


def pick_area(work_dir, input_path, page, dpi, photo=False, crop=None):
    """Open the drag-a-rectangle window. Returns {'cancelled': bool, 'crop': [x0,y0,x1,y1] | None}."""
    out = os.path.join(work_dir, 'area.json')
    if os.path.exists(out):
        os.remove(out)
    args = ['pick', '--area', '--input', input_path, '--page', page, '--dpi', dpi, '--out', out]
    if photo:
        args.append('--photo')
    if crop:
        args += ['--crop', ','.join('%.6f' % v for v in crop)]
    code, _, err = run(args, timeout_s=1800)
    return _read_result(out, code, err)


def trace(work_dir, input_path, o):
    """o = options dict from the dialog. Returns the engine's result dict."""
    out = os.path.join(work_dir, 'trace.json')
    if os.path.exists(out):
        os.remove(out)
    args = ['trace', '--input', input_path, '--out', out,
            '--page', o['page'], '--dpi', o['dpi'],
            '--source-scale', repr(float(o['source_scale'])),
            '--mode', o['mode'],
            '--simplify-mm', o['simplify_mm'], '--min-length-mm', o['min_length_mm'],
            '--snap-mm', o['snap_mm'], '--ortho-deg', o['ortho_deg'],
            '--threshold', o['threshold'], '--gap-mm', o.get('gap_mm', 1.5),
            '--straight', o.get('straight', 1.2), '--auto', o.get('auto', 'balanced')]
    if o.get('ignore_text'):
        args.append('--ignore-text')
    if o.get('dashes'):
        args.append('--dashes')
    if o.get('text'):
        args.append('--text')
    if o.get('regions'):
        args.append('--regions')
    if o.get('hatch'):
        args.append('--hatch')
    if o.get('dims'):
        args.append('--dims')
    if o.get('weights'):
        args.append('--weights')
    if o.get('underlay'):
        args += ['--underlay', os.path.join(work_dir, 'underlay.png')]
    if o.get('preview'):
        args.append('--preview')
    if o.get('photo'):
        args.append('--photo')
    if o.get('sketch'):
        args += ['--sketch', '--grid-mm', o.get('grid_mm', 0)]
    if o.get('crop'):
        args += ['--crop', ','.join('%.6f' % v for v in o['crop'])]
    if o.get('ai'):
        args.append('--ai')
        if o.get('ai_provider'):
            args += ['--ai-provider', o['ai_provider']]
    code, _, err = run(args, timeout_s=3600 if o.get('preview') else 900)
    return _read_result(out, code, err)
