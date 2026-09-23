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
   pyrevit extend ui pyBIM [https://github.com/arshad-paloli/pyBIM.extension.git](https://github.com/arshad-paloli/pyBIM.extension.git) --branch main
