# -*- coding: utf-8 -*-
"""
Keeps the compiled pyBIM add-ins (View Transfer) up to date.

The extension carries the released files in  addins/ViewTransfer/<Revit year>/.
This copies them into the current user's Revit Addins folder when a new release
arrives. Revit loads them the next time it starts.

A marker file remembers which release was installed, so a locally built copy is
left alone until the repository publishes a different one.
"""
import hashlib
import os
import shutil
import time

EXT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _hash(path):
    with open(path, 'rb') as f:
        return hashlib.md5(f.read()).hexdigest()


def sync_view_transfer(year):
    """Install or update View Transfer for Revit `year`. True if a restart is needed."""
    release = os.path.join(EXT_DIR, 'addins', 'ViewTransfer')
    dll = os.path.join(release, str(year), 'ViewTransfer.dll')
    appdata = os.environ.get('APPDATA')
    if not appdata or not os.path.isfile(dll):
        return False

    addins = os.path.join(appdata, 'Autodesk', 'Revit', 'Addins', str(year))
    folder = os.path.join(addins, 'ViewTransfer')
    target = os.path.join(folder, 'ViewTransfer.dll')
    manifest = os.path.join(addins, 'ViewTransfer.addin')
    state = os.path.join(appdata, 'pyBIM', 'ViewTransfer')
    marker = os.path.join(state, 'installed_%s.txt' % year)

    wanted = _hash(dll)
    installed = os.path.isfile(target) and os.path.isfile(manifest)
    if installed and os.path.isfile(marker):
        with open(marker) as f:
            if f.read().strip() == wanted:
                return False

    changed = not installed or _hash(target) != wanted
    if changed:
        if not os.path.isdir(folder):
            os.makedirs(folder)
        # Revit keeps a loaded DLL locked: it cannot be overwritten, but it can be renamed.
        for name in os.listdir(folder):
            if name.endswith('.old'):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass                                # still loaded by another Revit
        aside = None
        if os.path.isfile(target):
            aside = '%s.%d.old' % (target, int(time.time()))
            os.rename(target, aside)
        try:
            shutil.copyfile(dll, target)
        except Exception:
            if aside:
                os.rename(aside, target)                # keep the version that worked
            raise
        shutil.copyfile(os.path.join(release, 'ViewTransfer.addin'), manifest)

    if not os.path.isdir(state):
        os.makedirs(state)
    with open(marker, 'w') as f:
        f.write(wanted)
    return changed