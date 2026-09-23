# pyBIM AI Assistant — skeleton

Modeless pyRevit tool: chat with an assistant that calls a small library of
safe Revit functions, with a reviewed code-gen fallback for anything not yet
covered by a function.

## Setup

1. Drop the whole `pyBIM.extension` folder somewhere pyRevit scans for
   extensions (or symlink it), then reload pyRevit.
2. Edit `config.json` next to `script.py` and paste in an Anthropic API key.
   **Never commit this file with a real key in it.**
3. Click the "AI Assistant" button under the pyBIM tab.

## What's wired up

- `ui.xaml` — neomorphic chat panel (soft shadows, `#EEF2F7`, rounded cards,
  borderless custom title bar) matching the existing pyBIM house style.
- `context.py` — snapshots active view, levels, wall types, and current
  selection before every prompt, so the model has situational grounding.
- `llm_bridge.py` — calls the Claude Messages API with tool-use enabled.
  `TOOL_SCHEMA` lists the safe functions the model can call, plus a single
  `run_generated_code` escape hatch for anything not covered.
- `revit_functions.py` — the safe function library itself: `create_wall`,
  `move_element`, `copy_element`, `get_selection`, `get_elements_by_category`.
  Each is Transaction-wrapped and returns a plain `{ok, message, data}` dict.
- `script.py` — wires the window together and, importantly, marshals every
  Revit API touch onto Revit's own thread via `IExternalEventHandler` +
  `ExternalEvent`, since a modeless window's button handlers run on the WPF
  thread, not Revit's.

## Confirmation flow for generated code

When the model calls `run_generated_code` (only when no existing function
fits), the chat window shows the code in a review card before running it —
nothing from that fallback path executes without an explicit click.

## Known gaps / next steps

- The confirmation wait (`_request_code_confirmation`) blocks the WPF thread
  on a `threading.Event` — fine for a skeleton, but worth revisiting if you
  want the chat input to stay responsive while waiting on the user.
- `run_confirmed_code_on_revit_thread` uses a single shared `exec()` — no
  static safety checks on the generated code beyond what's in the system
  prompt. Consider a lightweight AST allowlist (no `import os`, no `open()`,
  etc.) before this goes near a real project.
- `_find_wall_type` and `_find_level_by_name` fall back to "the first thing
  found" when the model doesn't name one — reasonable default for a
  single-family or simple template model, worth tightening for anything with
  many wall types per level.
- No streaming — each turn waits for the full Claude response before
  updating the chat. Fine to start; consider SSE later if replies feel slow.
- Function library is intentionally narrow (modeling/geometry only per your
  scope). Natural next additions: `create_level`, `create_grid`,
  `copy_along_path` (could reuse logic from your Path Array tool),
  `set_parameter`, `delete_elements`.
