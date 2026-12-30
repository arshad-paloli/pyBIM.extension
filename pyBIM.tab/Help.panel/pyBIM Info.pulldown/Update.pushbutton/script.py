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
    return stdout.decode('utf-8', 'replace').strip()


def update_extension():
    """Show whether a newer version exists. Nothing changes until Update now is clicked."""
    script_dir = os.path.dirname(__file__)
    ext_dir = os.path.abspath(os.path.join(script_dir, '..', '..', '..', '..'))

    if not os.path.exists(os.path.join(ext_dir, '.git')):
        forms.alert("Cannot update automatically.\n\nPlease install using the pyRevit CLI.", exitscript=True)

    import pybim_notes

    try:
        git(ext_dir, 'fetch', 'origin', 'main')
        behind = int(git(ext_dir, 'rev-list', '--count', 'HEAD..origin/main'))
    except Exception as e:
        forms.alert(u"Could not check for updates:\n{}".format(e), title="pyBIM Update")
        return

    installed = pybim_notes.current_version()
    if not behind:
        status = u"Already up to date: you have the latest version, v{}.".format(installed)
        if pybim_notes.show(status, offer_again=True) == 'again':
            update_extension()
        return

    notes = git(ext_dir, 'show', 'origin/main:CHANGELOG.md')
    found = pybim_notes.releases(notes)
    latest = found[0][0] if found else installed
    status = u"Version {} is available. You have v{} until you click Update now.".format(latest, installed)
    if pybim_notes.show(status, newer=notes) == 'update':
        install(ext_dir)


def install(ext_dir):
    import pybim_addins
    import pybim_notes

    try:
        git(ext_dir, 'pull', '--ff-only', 'origin', 'main')
    except Exception as e:
        forms.alert(u"Update failed:\n{}".format(e), title="pyBIM Update")
        return

    restart = False
    problem = u""
    try:
        restart = pybim_addins.sync_view_transfer(HOST_APP.version)
    except Exception as e:
        problem = u"\nView Transfer was not updated: {}".format(e)

    status = u"Updated to v{}. Reload pyRevit to apply the changes.".format(pybim_notes.current_version())
    if restart:
        status += u"\nView Transfer was updated: restart Revit to use it."

    if pybim_notes.show(status + problem, good=not problem, offer_reload=True) == 'reload':
        from pyrevit.loader.sessionmgr import reload_pyrevit
        reload_pyrevit()


if __name__ == '__main__':
    update_extension()
