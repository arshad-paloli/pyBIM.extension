# -*- coding: utf-8 -*-
"""
Diagnostic only — iteration 2: borderless window (WindowStyle="None") with
the same manual-drag mouse handlers the AI Assistant tool uses, but still no
DropShadowEffect, no neomorphic styling, no RenderMode override, no
ExternalEvent, no network calls.

Purpose: isolate whether "borderless + manual Left/Top drag" specifically
is what crashes Revit, independent of any visual styling.
"""
from pyrevit import script, forms
from System.Windows.Input import MouseButtonState


class TestWindow(forms.WPFWindow):
    def __init__(self, xaml_path):
        forms.WPFWindow.__init__(self, xaml_path)
        self.SendButton.Click += self.on_send
        self.TitleBar.MouseLeftButtonDown += self.on_drag_start
        self.TitleBar.MouseMove += self.on_drag_move
        self.TitleBar.MouseLeftButtonUp += self.on_drag_end

    def on_send(self, sender, args):
        from System.Windows.Controls import TextBlock
        tb = TextBlock()
        tb.Text = self.PromptBox.Text
        tb.Margin = 4
        self.ChatStack.Children.Add(tb)
        self.PromptBox.Text = ""

    def on_drag_start(self, sender, args):
        if args.LeftButton != MouseButtonState.Pressed:
            return
        if self.Left != self.Left or self.Top != self.Top:  # NaN guard
            self.Left = 200.0
            self.Top = 150.0
        self._drag_active = True
        self._drag_start_mouse = args.GetPosition(self)
        self._drag_start_left = self.Left
        self._drag_start_top = self.Top
        self.TitleBar.CaptureMouse()

    def on_drag_move(self, sender, args):
        if not getattr(self, "_drag_active", False):
            return
        if args.LeftButton != MouseButtonState.Pressed:
            self._end_drag()
            return
        pos = args.GetPosition(self)
        dx = pos.X - self._drag_start_mouse.X
        dy = pos.Y - self._drag_start_mouse.Y
        self.Left = self._drag_start_left + dx
        self.Top = self._drag_start_top + dy

    def on_drag_end(self, sender, args):
        self._end_drag()

    def _end_drag(self):
        self._drag_active = False
        try:
            self.TitleBar.ReleaseMouseCapture()
        except Exception:
            pass


if __name__ == "__main__":
    xaml_file = script.get_bundle_file("ui.xaml")
    win = TestWindow(xaml_file)
    win.Show()
