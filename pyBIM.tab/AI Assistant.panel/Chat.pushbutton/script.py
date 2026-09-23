# -*- coding: utf-8 -*-
"""
pyBIM AI Assistant — modeless chat panel.

Threading note (important — this is the part every modeless pyRevit tool with
Revit API calls has to get right): once this window is shown with .Show(),
this script.py thread returns control to Revit and the window's own event
handlers (button clicks, etc.) run on the WPF dispatcher thread, NOT Revit's
API thread. Any call into the Revit API from there — including everything in
revit_functions.py and any code-gen fallback — MUST be marshaled onto Revit's
thread via IExternalEventHandler + ExternalEvent. That's what ToolBridgeHandler
below does. The Claude API call itself is a plain HTTP call and is safe to run
directly on the WPF thread.
"""
import threading
import traceback

import clr
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")

from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent
from System.Windows import Visibility
from System.Windows.Media import Brushes

from pyrevit import script, forms

import context
import llm_bridge
import revit_functions

logger = script.get_logger()


# ---------------------------------------------------------------------------
# Revit-thread bridge: runs one dispatch() call per Raise(), synchronously,
# and hands the result back to whichever WPF-thread caller is waiting.
# ---------------------------------------------------------------------------
class ToolBridgeHandler(IExternalEventHandler):
    def __init__(self):
        self.pending_name = None
        self.pending_args = None
        self.result = None
        self.done_event = threading.Event()

    def Execute(self, uiapp):
        try:
            self.result = revit_functions.dispatch(self.pending_name, self.pending_args)
        except Exception as e:
            self.result = {"ok": False, "message": "Bridge error: {}".format(e), "data": {}}
        finally:
            self.done_event.set()

    def GetName(self):
        return "pyBIM AI Assistant Tool Bridge"


class CodeRunHandler(IExternalEventHandler):
    """Separate handler for the reviewed/confirmed code-gen fallback, kept apart
    from ToolBridgeHandler so a normal tool call can never accidentally run
    through the same path as unreviewed generated code."""

    def __init__(self):
        self.pending_code = None
        self.result = None
        self.done_event = threading.Event()

    def Execute(self, uiapp):
        doc = __revit__.ActiveUIDocument.Document  # noqa: F821
        uidoc = __revit__.ActiveUIDocument          # noqa: F821
        from Autodesk.Revit.DB import Transaction
        t = Transaction(doc, "AI Assistant: Generated Script")
        t.Start()
        try:
            exec_globals = {"doc": doc, "uidoc": uidoc, "__builtins__": __builtins__}
            exec(self.pending_code, exec_globals)
            t.Commit()
            self.result = {"ok": True, "message": "Generated code ran successfully.", "data": {}}
        except Exception as e:
            t.RollBack()
            self.result = {"ok": False,
                            "message": "Generated code failed: {}\n{}".format(e, traceback.format_exc()),
                            "data": {}}
        finally:
            self.done_event.set()

    def GetName(self):
        return "pyBIM AI Assistant Code Runner"


tool_handler = ToolBridgeHandler()
tool_event = ExternalEvent.Create(tool_handler)

code_handler = CodeRunHandler()
code_event = ExternalEvent.Create(code_handler)


def call_tool_on_revit_thread(name, args, timeout_seconds=20):
    tool_handler.pending_name = name
    tool_handler.pending_args = args
    tool_handler.done_event.clear()
    tool_event.Raise()
    finished = tool_handler.done_event.wait(timeout_seconds)
    if not finished:
        return {"ok": False, "message": "Timed out waiting for Revit.", "data": {}}
    return tool_handler.result


def run_confirmed_code_on_revit_thread(code, timeout_seconds=30):
    code_handler.pending_code = code
    code_handler.done_event.clear()
    code_event.Raise()
    finished = code_handler.done_event.wait(timeout_seconds)
    if not finished:
        return {"ok": False, "message": "Timed out waiting for Revit.", "data": {}}
    return code_handler.result


def _safe_handler(fn):
    """Wrap a WPF event handler so an exception inside it can never bubble up
    into the CLR callback unhandled — in IronPython that has been observed to
    take the whole Revit process down instead of just failing the click."""
    def wrapped(self, sender, args):
        try:
            return fn(self, sender, args)
        except Exception:
            logger.error(traceback.format_exc())
            try:
                self._add_bubble("Internal error — see pyRevit log.", "status")
            except Exception:
                pass
    return wrapped


# ---------------------------------------------------------------------------
# WPF window
# ---------------------------------------------------------------------------
class ChatWindow(forms.WPFWindow):
    def __init__(self, xaml_path):
        forms.WPFWindow.__init__(self, xaml_path)
        self.history = []  # Anthropic-format message history for this session
        self._pending_generated_code = None

        self.SendButton.Click += self.on_send
        self.RunCodeBtn.Click += self.on_run_code
        self.RejectCodeBtn.Click += self.on_reject_code
        # Window move/resize/close are handled entirely by native Windows
        # chrome now (no custom title bar, no manual drag code) — that
        # custom-chrome + manual-drag combination was the source of a
        # crash on at least one machine, so it's been removed rather than
        # patched further.

    # -- chat bubble rendering ----------------------------------------------
    def _add_bubble(self, text, kind="assistant"):
        from System.Windows.Controls import Border, TextBlock
        style_key = {"user": "BubbleUser", "assistant": "BubbleAssistant", "status": "BubbleStatus"}[kind]
        border = Border()
        border.Style = self.Resources[style_key]
        tb = TextBlock()
        tb.Text = text
        tb.TextWrapping = 3  # TextWrapping.Wrap
        if kind == "user":
            tb.Foreground = Brushes.White
        border.Child = tb
        self.ChatStack.Children.Add(border)
        self.ChatScroll.ScrollToEnd()

    # -- send flow -----------------------------------------------------------
    @_safe_handler
    def on_send(self, sender, args):
        text = self.PromptBox.Text.strip() if self.PromptBox.Text else ""
        if not text:
            return
        self.PromptBox.Text = ""
        self._add_bubble(text, "user")
        self._add_bubble("Thinking...", "status")

        # Network + orchestration happens on the WPF thread; only actual Revit
        # API touches get marshaled onto Revit's thread via ExternalEvent.
        try:
            ctx = self._get_context_safely()
            reply, self.history = llm_bridge.send_turn(
                text, ctx, self.history, dispatcher=self._dispatch_from_model)
            self._add_bubble(reply, "assistant")
        except Exception as e:
            self._add_bubble("Error: {}".format(e), "assistant")
            logger.error(traceback.format_exc())

    def _get_context_safely(self):
        # context.build_context() only reads the model — still must run on
        # Revit's thread since it touches the Revit API.
        result = self._run_reader_on_revit_thread()
        return result

    def _run_reader_on_revit_thread(self):
        # Reuses the same ToolBridgeHandler mechanism with a dedicated
        # 'read context' pseudo-tool so reads also happen on the right thread.
        tool_handler.pending_name = "__read_context__"
        tool_handler.pending_args = {}
        tool_handler.done_event.clear()
        tool_event.Raise()
        tool_handler.done_event.wait(10)
        return tool_handler.result.get("data", {}) if tool_handler.result else {}

    def _dispatch_from_model(self, name, args):
        if name == "run_generated_code":
            return self._request_code_confirmation(args)
        return call_tool_on_revit_thread(name, args)

    # -- code-gen fallback confirmation --------------------------------------
    def _request_code_confirmation(self, args):
        code = args.get("code", "")
        explanation = args.get("explanation", "")
        self._pending_generated_code = code
        self.CodePreview.Text = "# {}\n\n{}".format(explanation, code)
        self.ConfirmCard.Visibility = Visibility.Visible

        # Block this (WPF-thread) call until the user picks Run/Cancel, so the
        # result can be fed back into the same tool_result the model is waiting on.
        self._confirm_event = threading.Event()
        self._confirm_outcome = None
        self._confirm_event.wait(300)  # 5 min to review before auto-cancelling
        self.ConfirmCard.Visibility = Visibility.Collapsed
        if self._confirm_outcome is None:
            return {"ok": False, "message": "User did not confirm in time.", "data": {}}
        return self._confirm_outcome

    def on_run_code(self, sender, args):
        code = self._pending_generated_code or ""
        self._confirm_outcome = run_confirmed_code_on_revit_thread(code)
        self._confirm_event.set()
    on_run_code = _safe_handler(on_run_code)

    def on_reject_code(self, sender, args):
        self._confirm_outcome = {"ok": False, "message": "User cancelled the generated script.", "data": {}}
        self._confirm_event.set()
    on_reject_code = _safe_handler(on_reject_code)


# ---------------------------------------------------------------------------
# Also handle the pseudo-tool "__read_context__" inside ToolBridgeHandler so
# context reads share the same thread-marshaling path as real tool calls.
# ---------------------------------------------------------------------------
_original_execute = ToolBridgeHandler.Execute


def _patched_execute(self, uiapp):
    if self.pending_name == "__read_context__":
        try:
            self.result = {"ok": True, "message": "", "data": context.build_context()}
        except Exception as e:
            self.result = {"ok": False, "message": str(e), "data": {}}
        finally:
            self.done_event.set()
        return
    _original_execute(self, uiapp)


ToolBridgeHandler.Execute = _patched_execute


if __name__ == "__main__":
    xaml_file = script.get_bundle_file("ui.xaml")
    win = ChatWindow(xaml_file)
    win.Show()
