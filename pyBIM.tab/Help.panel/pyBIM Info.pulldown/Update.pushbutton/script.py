# -*- coding: utf-8 -*-
from pyrevit import script, forms, HOST_APP
import subprocess
import os
import io

__title__ = "Update pyBIM"

def update_extension():
    script_dir = os.path.dirname(__file__)
    ext_dir = os.path.abspath(os.path.join(script_dir, '..', '..', '..', '..'))
    
    git_dir = os.path.join(ext_dir, '.git')
    if not os.path.exists(git_dir):
        forms.alert("Cannot update automatically.\n\nPlease install using the pyRevit CLI.", exitscript=True)

    try:
        # Hide the black command prompt window
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        process = subprocess.Popen(
            ['git', 'pull', 'origin', 'main'],
            cwd=ext_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            startupinfo=startupinfo
        )
        stdout, stderr = process.communicate()
        
        if process.returncode == 0:
            # --- NEW: Read and display CHANGELOG.md ---
            changelog_path = os.path.join(ext_dir, 'CHANGELOG.md')
            if os.path.exists(changelog_path):
                with io.open(changelog_path, 'r', encoding='utf-8') as f:
                    changelog_content = f.read()
                
                # Launch pyRevit's markdown output window
                output = script.get_output()
                output.set_title("pyBIM Release Notes")
                output.print_md(changelog_content)
            # ------------------------------------------

            note = ""
            try:
                import pybim_addins
                if pybim_addins.sync_view_transfer(HOST_APP.version):
                    note = "\n\nView Transfer was updated: restart Revit to use it."
            except Exception as e:
                note = "\n\nView Transfer was not updated: {}".format(e)

            result = forms.alert(
                "pyBIM Extension updated successfully!" + note + "\n\nReload pyRevit to apply changes?",
                title="Update Successful",
                options=["Yes, Reload", "No, I will reload later"]
            )
            
            if result == "Yes, Reload":
                from pyrevit.loader.sessionmgr import reload_pyrevit
                reload_pyrevit()
        else:
            forms.alert("Git pull failed:\n{}".format(stderr.decode('utf-8')), title="Update Error")
            
    except Exception as e:
        forms.alert("An error occurred:\n{}".format(str(e)), title="Update Error")

if __name__ == '__main__':
    update_extension()