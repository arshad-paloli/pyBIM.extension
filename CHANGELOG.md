# pyBIM v1.7.0 Update

### Update works without Git
* **pyBIM Info > Update** no longer needs Git installed on the PC.
* If Update showed "cannot find the file specified", update once with the **Update** button on the **pyRevit** tab, then restart Revit.

### Tool fixes
* **MEP Opening** finds pipes and sizes each opening to the part inside the wall or floor.
* **Smart Rerouter** works with pipes again.
* **Snap2Ceiling** opens again.
* **Data Audit** and **Live Range** windows stay working while open.
* Window title bars follow the dark theme.

---

# pyBIM v1.6.1 Update

### View Transfer stays after Reload
* Fixed **View Transfer** disappearing from the pyBIM tab after a pyRevit reload.
* Restart Revit once after updating to get the fix.

---

# pyBIM v1.6.0 Update

### Dark theme that matches Revit
* The dark theme uses Revit's own dark colours.
* Fixed unreadable text in lists, tables and the Updates window.

### Update only when you choose
* **pyBIM Info > Update** now shows what is in a new version and installs it only when you click **Update now**. Until then you keep your current version.

---

# pyBIM v1.5.0 Update

### Light and dark themes
* New **pyBIM Info > Settings** button: choose **Light**, **Dark** or **Same as Revit**.
* Every pyBIM window follows it, including **View Transfer** (restart Revit to get its update).
* All tools now share the flat pyBIM design.

---

# pyBIM v1.4.0 Update

### New light design
* **View Transfer** has a new window: **From / To** cards, view type tabs with counts, on/off switches and a button that shows how many views will transfer. Restart Revit to get it.
* **Help > About pyBIM** and **Help > Update** use the same design, and Updates has a **Check again** button.

---

# pyBIM v1.3.2 Update

### About window
* **Help > About pyBIM** has the pyBIM style, with a **What's new** button.

---

# pyBIM v1.3.1 Update

### Updates window
* **Help > Update** now opens a pyBIM window: what is new on top, earlier versions open on click.
* It says when you are **already up to date**.

### View Transfer 1.3.0
* The window title shows the version, with the pyBIM footer under it.

---
# pyBIM v1.3.0 Update

### New: View Transfer
* Transfers views, with their model elements, annotations and view settings, from one open project to another. Finish Transfer keeps the result, Cancel Transfer removes it.
* Finish, Cancel and Report are small stacked buttons.
* **Restart Revit after updating.** View Transfer is installed during the reload and appears the next time Revit starts. If Revit asks about an unsigned add-in, choose **Always Load**.
* Tested in Revit 2025. Not yet tested in Revit 2024 and 2026.

### New: Detail Tracer
* **Setup Engine** and **Trace to Detail** are now in the pyBIM tab. Run Setup Engine once on each PC (needs Python 3.10 - 3.12).
* If you installed the separate DetailTracer extension before, turn it off or remove it so the tools are not listed twice.

---
# pyBIM v1.2.0 Update

### ✅ Revit 2025 and 2026 Support
* pyBIM tools now run on **Revit 2024, 2025 and 2026**.
* Fixed `Cannot import name Uri` and `IntegerValue` errors affecting **Lights2RCP (Snap2Ceiling)**, **Place Views**, **V-Align**, **Renumber Views**, **MEP Opening**, **Reroute**, **LiveRange** and **Data Audit**.

### 🧹 Removed Tools
* **AI Assistant panel** (Chat and Window Move Test) has been removed.
* **Auto Dimension panel** (Auto DIM) has been removed.

### 🐛 Other Fixes
* Fixed the installation command in the README.

After updating, reload pyRevit. All other tools are unchanged.
