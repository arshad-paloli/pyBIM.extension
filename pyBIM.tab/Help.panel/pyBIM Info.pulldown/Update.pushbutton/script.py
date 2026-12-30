# -*- coding: utf-8 -*-
from pyrevit import script, forms, HOST_APP
import subprocess
import os

__title__ = "Update pyBIM"


def git(ext_dir, *arguments):
    # Hide the black command prompt window
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    process = subprocess.Popen(
        ['git'] + list(arguments),
        cwd=ext_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        startupinfo=startupinfo
    )
    stdout, stderr = process.communicate()
    if process.returncode != 0:
        raise Exception(stderr.decode('utf-8'))
    return stdout.decode('utf-8').strip()


def update_extension():
    script_dir = os.path.dirname(__file__)
    ext_dir = os.path.abspath(os.path.join(script_dir, '..', '..', '..', '..'))

    if not os.path.exists(os.path.join(ext_dir, '.git')):
        forms.alert("Cannot update automatically.\n\nPlease install using the pyRevit CLI.", exitscript=True)

    try:
        before = git(ext_dir, 'rev-parse', 'HEAD')
        git(ext_dir, 'pull', 'origin', 'main')
        updated = git(ext_dir, 'rev-parse', 'HEAD') != before
    except Exception as e:
        forms.alert(u"Update failed:\n{}".format(e), title="pyBIM Update")
        return

    import pybim_addins
    import pybim_notes

    restart = False
    problem = u""
    try:
        restart = pybim_addins.sync_view_transfer(HOST_APP.version)
    except Exception as e:
        problem = u"\nView Transfer was not updated: {}".format(e)

    version = pybim_notes.current_version()
    if updated:
        status = u"Updated to v{}. Reload pyRevit to apply the changes.".format(version)
    else:
        status = u"Already up to date: you have the latest version, v{}.".format(version)
    if restart:
        status += u"\nView Transfer was updated: restart Revit to use it."

    choice = pybim_notes.show(status + problem, good=not problem, offer_reload=updated,
                              offer_again=not updated)
    if choice == 'reload':
        from pyrevit.loader.sessionmgr import reload_pyrevit
        reload_pyrevit()
    elif choice == 'again':
        update_extension()


if __name__ == '__main__':
    update_extension()