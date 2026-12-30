## Tools added in v1.3.0
| Tool | Where | Notes |
|---|---|---|
| View Transfer | pyBIM tab, View Transfer panel | Installed automatically for your Revit version. Restart Revit once after installing or updating. |
| Detail Tracer | pyBIM tab, Detail Tracer panel | Run **Setup Engine** once (needs Python 3.10 - 3.12). The optional AI step uses your own key, stored on your PC only. |
## 📥 Installation

To ensure the built-in update tool and startup notifications function correctly, this extension must be installed via the Command Line. This links your local folder to GitHub so you can receive automatic updates.

### ⚠️ Prerequisites
Before installing, you must have both of these installed on your machine:
1. **[Git for Windows](https://git-scm.com/download/win):** Download the 64-bit setup and install it using all the default settings. *(Required for the Update button and notifications to function).*
2. **[pyRevit](https://github.com/pyrevitlabs/pyRevit):** Must be installed and functioning in Revit.

### Setup Instructions
1. Open your Windows **Start** menu, type `cmd`, and open the **Command Prompt**.
2. Copy and paste the following exact command, then press Enter:
   ```bash
   pyrevit extend ui pyBIM https://github.com/arshad-paloli/pyBIM.extension.git --branch main
   ```
3. Close and reopen Revit (or click **Reload** on the pyRevit tab). The **pyBIM** tab will appear.

> **Tip:** Type or paste the URL exactly as shown. Do not copy it from a rendered link, or the command can pick up extra `[ ]( )` characters and fail with `invalid scp-style path`.

### Supported Revit versions
Revit 2024, 2025 and 2026.

### Updating
Go to **pyBIM tab → Help → Update**, then reload pyRevit. Alternatively run `pyrevit extend update pyBIM` in Command Prompt.

### Troubleshooting
| Message | Fix |
|---|---|
| `invalid scp-style path` | The URL was pasted with markdown characters. Use the plain URL from step 2. |
| `... exists and is not an empty directory` | pyBIM is already installed or partially copied. Update it, or delete `%APPDATA%\pyRevit\Extensions\pyBIM.extension` and install again. |

## Adding a new tool

Every pyBIM window follows the theme set in **pyBIM Info > Settings** (light, dark or the same as Revit). In a new tool, write the XAML with light colours and load it through the theme:

```python
import pybim_theme

class MyWindow(forms.WPFWindow):
    def __init__(self):
        pybim_theme.load(self, script.get_bundle_file("ui.xaml"))
```

For colours set from Python use `pybim_theme.brush("text")`, `brush("accent")` and so on.
