# -*- coding: utf-8 -*-
import os
import subprocess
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
        # Configure subprocess to hide the black command prompt window
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        # 1. Fetch the latest metadata from GitHub silently
        subprocess.call(
            ['git', 'fetch', 'origin'],
            cwd=ext_dir,
            startupinfo=startupinfo
        )
        
        # 2. Check the status to see if the local branch is behind the remote
        status_output = subprocess.check_output(
            ['git', 'status', '-sb'],
            cwd=ext_dir,
            startupinfo=startupinfo
        )
        
        # Convert output to string (handles IronPython byte array differences)
        status_str = str(status_output).lower()
        
        # 3. If "behind" is in the status, trigger the Windows notification
        if "behind" in status_str:
            forms.toast(
                "A new version of the pyBIM Extension is ready!\n\nGo to the pyBIM tab -> Help -> Update to install the latest tools.",
                title="pyBIM Update Available",
                appid="pyBIM Automation"
            )
            
    except Exception:
        # If the user has no internet or Git fails, do absolutely nothing.
        pass

if __name__ == '__main__':
    install_addins()
    check_for_updates()