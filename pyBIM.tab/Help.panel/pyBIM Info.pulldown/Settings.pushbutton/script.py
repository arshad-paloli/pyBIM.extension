# -*- coding: utf-8 -*-
"""Choose the theme of every pyBIM window: light, dark or the same as Revit."""
import os

from pyrevit import forms
import pybim_theme

__title__ = "Settings"
__author__ = "Arshad Paloli"


class SettingsWindow(forms.WPFWindow):
    def __init__(self):
        pybim_theme.load(self, os.path.join(os.path.dirname(__file__), 'settings.xaml'))
        self.choices = {'light': self.rbLight, 'dark': self.rbDark, 'revit': self.rbRevit}
        self.choices[pybim_theme.setting()].IsChecked = True
        self.revitNow.Text = u'Revit is using its {} theme now.'.format(pybim_theme.revit_theme())
        self.btnSave.Click += self._save
        self.btnCancel.Click += self._close
        self.btnX.Click += self._close
        self.titlebar.MouseLeftButtonDown += self._drag

    def _save(self, sender, args):
        for name, button in self.choices.items():
            if button.IsChecked:
                pybim_theme.save(name)
        self.Close()

    def _close(self, sender, args):
        self.Close()

    def _drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass                            # the button was already released


if __name__ == '__main__':
    SettingsWindow().show_dialog()
