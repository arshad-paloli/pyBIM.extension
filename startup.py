# -*- coding: utf-8 -*-
import os
import subprocess
from pyrevit import forms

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
    check_for_updates()