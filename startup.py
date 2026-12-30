# -*- coding: utf-8 -*-
import os
from pyrevit import forms, HOST_APP, script
import pybim_addins

def install_addins():
    try:
        if pybim_addins.sync_view_transfer(HOST_APP.version):
            forms.toast(
                "View Transfer was installed or updated.\n\nRestart Revit to use the new version.",
                title="pyBIM Update",
                appid="pyBIM Automation"
            )
    except Exception as e:
        script.get_logger().warning("pyBIM: View Transfer was not installed: {}".format(e))

def check_for_updates():
    # Get the root directory of the pyBIM extension
    ext_dir = os.path.dirname(__file__)
    git_dir = os.path.join(ext_dir, '.git')
    
    # Only proceed if it is a Git repository
    if not os.path.exists(git_dir):
        return

    try:
        import pybim_git
        behind, _ = pybim_git.check(ext_dir)
        if behind:
            forms.toast(
                "A new version of the pyBIM Extension is ready!\n\nGo to the pyBIM tab -> Help -> Update to install the latest tools.",
                title="pyBIM Update Available",
                appid="pyBIM Automation"
            )
    except Exception:
        # If the user has no internet, do nothing.
        pass

if __name__ == '__main__':
    install_addins()
    check_for_updates()