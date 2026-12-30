# -*- coding: utf-8 -*-
import os

from pyrevit import forms
import pybim_theme
import pybim_notes

__title__ = "About pyBIM"
__author__ = "Arshad Paloli"


class AboutWindow(forms.WPFWindow):
    def __init__(self):
        pybim_theme.load(self, os.path.join(os.path.dirname(__file__), 'about.xaml'))
        self.show_notes = False
        self.version.Text = pybim_notes.current_version()    # from CHANGELOG.md
        self.developer.Text = __author__
        self.btnClose.Click += self._close
        self.btnX.Click += self._close
        self.btnNotes.Click += self._notes
        self.titlebar.MouseLeftButtonDown += self._drag

    def _close(self, sender, args):
        self.Close()

    def _notes(self, sender, args):
        self.show_notes = True
        self.Close()

    def _drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass                            # the button was already released


if __name__ == '__main__':
    window = AboutWindow()
    window.show_dialog()
    if window.show_notes:
        pybim_notes.show()