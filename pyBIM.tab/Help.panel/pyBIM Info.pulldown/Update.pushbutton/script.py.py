# -*- coding: utf-8 -*-
from pyrevit import script, forms, EXEC_PARAMS
import subprocess
import os

__title__ = "Update pyBIM"

def update_extension():
    # Get the root directory of the extension
    # script path: pyBIM.extension/pyBIM.tab/Help.panel/pyBIM Info.pulldown/Update.pushbutton/script.py
    script_dir = os.path.dirname(__file__)
    ext_dir = os.path.abspath(os.path.join(script_dir, '..', '..', '..', '..'))
    
    # Verify it is a git repository
    git_dir = os.path.join(ext_dir, '.git')
    if not os.path.exists(git_dir):
        forms.alert(
            "Cannot update automatically.\n\n"
            "This extension was not installed via Git. Please install using the pyRevit CLI to enable automatic updates.",
            title="Update Failed", 
            exitscript=True
        )

    try:
        # Execute git pull in the background
        process = subprocess.Popen(
            ['git', 'pull', 'origin', 'main'], # Change 'main' to 'master' if your default branch is master
            cwd=ext_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=True
        )
        stdout, stderr = process.communicate()
        
        if process.returncode == 0:
            result = forms.alert(
                "pyBIM Extension updated successfully!\n\n"
                "pyRevit needs to be reloaded to apply the changes. Reload now?",
                title="Update Successful",
                options=["Yes, Reload", "No, I will reload later"]
            )
            
            if result == "Yes, Reload":
                # Programmatically reload pyRevit
                from pyrevit.loader.sessionmgr import reload_pyrevit
                reload_pyrevit()
        else:
            forms.alert(
                "Git pull failed with error:\n{}".format(stderr.decode('utf-8')), 
                title="Update Error"
            )
            
    except Exception as e:
        forms.alert("An error occurred during the update:\n{}".format(str(e)), title="Update Error")

if __name__ == '__main__':
    update_extension()