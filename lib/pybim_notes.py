# -*- coding: utf-8 -*-
"""
The pyBIM Updates window: what is new in the installed version, and earlier
versions that open on click. The text comes from CHANGELOG.md, which uses

    # pyBIM v1.3.0 Update
    ### Heading
    * bullet with **bold** words
"""
import io
import os
import re

from pyrevit import forms
from System.Windows import FontWeights, TextWrapping, Thickness, Visibility
from System.Windows.Controls import DockPanel, Dock, Expander, StackPanel, TextBlock
from System.Windows.Documents import Run
from System.Windows.Media import BrushConverter

LIB_DIR = os.path.dirname(os.path.abspath(__file__))
EXT_DIR = os.path.dirname(LIB_DIR)


def releases():
    """[(version, [(kind, text)])], newest first. kind is 'head', 'item' or 'text'."""
    path = os.path.join(EXT_DIR, 'CHANGELOG.md')
    found = []
    if not os.path.isfile(path):
        return found
    with io.open(path, 'r', encoding='utf-8-sig') as f:
        for line in f:
            line = line.strip()
            title = re.match(r'^#\s+.*?v(\d+(?:\.\d+)*)', line)
            if title:
                found.append((title.group(1), []))
            elif not found or not line or line == '---':
                continue
            elif line.startswith('#'):
                found[-1][1].append(('head', line.lstrip('# ')))
            elif line.startswith('* ') or line.startswith('- '):
                found[-1][1].append(('item', line[2:]))
            else:
                found[-1][1].append(('text', line))
    return found


def current_version():
    all_releases = releases()
    return all_releases[0][0] if all_releases else '?'


def _brush(colour):
    return BrushConverter().ConvertFromString(colour)


def _block(text, size=12, colour='#4A5568', bold=False, margin=(0, 0, 0, 0)):
    """A wrapped line; **words** are bold and `words` lose their backticks."""
    block = TextBlock()
    block.TextWrapping = TextWrapping.Wrap
    block.FontSize = size
    block.Foreground = _brush(colour)
    block.Margin = Thickness(*margin)
    if bold:
        block.FontWeight = FontWeights.SemiBold
    for index, part in enumerate(text.replace('`', '').split('**')):
        if part:
            run = Run(part)
            if index % 2:
                run.FontWeight = FontWeights.SemiBold
                run.Foreground = _brush('#2D3748')
            block.Inlines.Add(run)
    return block


def _fill(panel, lines):
    for kind, text in lines:
        if kind == 'head':
            panel.Children.Add(_block(text, 12.5, '#2D3748', True, (0, 8, 0, 4)))
        elif kind == 'item':
            row = DockPanel()
            row.Margin = Thickness(2, 2, 0, 2)
            dot = _block(u'\u2022', 12, '#3D7BE0', True, (0, 0, 8, 0))
            DockPanel.SetDock(dot, Dock.Left)
            row.Children.Add(dot)
            row.Children.Add(_block(text))
            panel.Children.Add(row)
        else:
            panel.Children.Add(_block(text, margin=(0, 4, 0, 0)))


class NotesWindow(forms.WPFWindow):
    def __init__(self, status, good, offer_reload):
        forms.WPFWindow.__init__(self, os.path.join(LIB_DIR, 'pybim_notes.xaml'))
        self.reload_wanted = False
        all_releases = releases()
        self.subtitle.Text = u'Installed version {}'.format(current_version())

        if status:
            self.banner.Visibility = Visibility.Visible
            self.banner.Background = _brush('#DFF3E6' if good else '#FBE6E1')
            self.bannerText.Foreground = _brush('#1E7A46' if good else '#C8452F')
            self.bannerText.Text = status
        if offer_reload:
            self.btnReload.Visibility = Visibility.Visible

        if all_releases:
            version, lines = all_releases[0]
            self.current.Children.Add(_block(u"What's new in v{}".format(version), 15, '#3D7BE0', True))
            _fill(self.current, lines)
        else:
            self.current.Children.Add(_block(u'No release notes were found.'))

        for version, lines in all_releases[1:]:
            body = StackPanel()
            _fill(body, lines)
            expander = Expander()
            expander.Style = self.FindResource('VersionExpander')
            expander.Header = _block(u'pyBIM v{}'.format(version), 13, '#2D3748', True)
            expander.Content = body
            self.previous.Children.Add(expander)
        if len(all_releases) < 2:
            self.previousLabel.Visibility = Visibility.Collapsed

        self.btnClose.Click += self._close
        self.btnX.Click += self._close
        self.btnReload.Click += self._reload
        self.titlebar.MouseLeftButtonDown += self._drag

    def _close(self, sender, args):
        self.Close()

    def _reload(self, sender, args):
        self.reload_wanted = True
        self.Close()

    def _drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass                            # the button was already released


def show(status=None, good=True, offer_reload=False):
    """Show the window. True when the user chose Reload now."""
    window = NotesWindow(status, good, offer_reload)
    window.show_dialog()
    return window.reload_wanted