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
import pybim_theme
from System.Windows import FontWeights, TextWrapping, Thickness, Visibility
from System.Windows.Controls import DockPanel, Dock, Expander, StackPanel, TextBlock
from System.Windows.Documents import Run

LIB_DIR = os.path.dirname(os.path.abspath(__file__))
EXT_DIR = os.path.dirname(LIB_DIR)


def releases(text=None):
    """[(version, [(kind, text)])], newest first. kind is 'head', 'item' or 'text'."""
    if text is None:
        path = os.path.join(EXT_DIR, 'CHANGELOG.md')
        if not os.path.isfile(path):
            return []
        with io.open(path, 'r', encoding='utf-8-sig') as f:
            text = f.read()
    found = []
    for line in text.lstrip(u'\ufeff').splitlines():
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


def _block(text, size=12, colour='muted', bold=False, margin=(0, 0, 0, 0)):
    """A wrapped line; **words** are bold and `words` lose their backticks."""
    block = TextBlock()
    block.TextWrapping = TextWrapping.Wrap
    block.FontSize = size
    block.Foreground = pybim_theme.brush(colour)
    block.Margin = Thickness(*margin)
    if bold:
        block.FontWeight = FontWeights.SemiBold
    for index, part in enumerate(text.replace('`', '').split('**')):
        if part:
            run = Run(part)
            if index % 2:
                run.FontWeight = FontWeights.SemiBold
                run.Foreground = pybim_theme.brush('text')
            block.Inlines.Add(run)
    return block


def _fill(panel, lines):
    for kind, text in lines:
        if kind == 'head':
            panel.Children.Add(_block(text, 12.5, 'text', True, (0, 8, 0, 4)))
        elif kind == 'item':
            row = DockPanel()
            row.Margin = Thickness(2, 2, 0, 2)
            dot = _block(u'\u2022', 12, 'accent', True, (0, 0, 8, 0))
            DockPanel.SetDock(dot, Dock.Left)
            row.Children.Add(dot)
            row.Children.Add(_block(text))
            panel.Children.Add(row)
        else:
            panel.Children.Add(_block(text, margin=(0, 4, 0, 0)))


class NotesWindow(forms.WPFWindow):
    def __init__(self, status, good, offer_reload, offer_again, newer=None):
        pybim_theme.load(self, os.path.join(LIB_DIR, 'pybim_notes.xaml'))
        self.reload_wanted = False
        self.again_wanted = False
        self.update_wanted = False
        # newer: the CHANGELOG of a version that is not installed yet
        all_releases = releases(newer)
        self.subtitle.Text = u'Installed version {}'.format(current_version())

        if status:
            self.banner.Visibility = Visibility.Visible
            self.banner.Background = pybim_theme.brush('oksoft' if good else 'dangersoft')
            self.bannerText.Foreground = pybim_theme.brush('ok' if good else 'danger')
            self.bannerText.Text = status
        if offer_reload:
            self.btnReload.Visibility = Visibility.Visible

        if all_releases:
            version, lines = all_releases[0]
            self.current.Children.Add(_block(u"What's new in v{}".format(version), 15, 'text', True))
            _fill(self.current, lines)
        else:
            self.current.Children.Add(_block(u'No release notes were found.'))

        for version, lines in all_releases[1:]:
            body = StackPanel()
            _fill(body, lines)
            expander = Expander()
            expander.Style = self.FindResource('VersionExpander')
            # The first heading of a version says what it was about.
            topics = [text for kind, text in lines if kind == 'head']
            title = u'v{}'.format(version)
            if topics:
                title += u'   ' + topics[0]
            expander.Header = _block(title, 12.5, 'text', True)
            expander.Content = body
            self.previous.Children.Add(expander)
        if len(all_releases) < 2:
            self.previousLabel.Visibility = Visibility.Collapsed

        self.btnClose.Click += self._close
        self.btnX.Click += self._close
        self.btnReload.Click += self._reload
        if offer_again:
            self.btnAgain.Visibility = Visibility.Visible
        self.btnAgain.Click += self._again
        if newer:
            self.btnUpdate.Visibility = Visibility.Visible
        self.btnUpdate.Click += self._update
        self.titlebar.MouseLeftButtonDown += self._drag

    def _close(self, sender, args):
        self.Close()

    def _reload(self, sender, args):
        self.reload_wanted = True
        self.Close()

    def _again(self, sender, args):
        self.again_wanted = True
        self.Close()

    def _update(self, sender, args):
        self.update_wanted = True
        self.Close()

    def _drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass                            # the button was already released


def show(status=None, good=True, offer_reload=False, offer_again=False, newer=None):
    """Show the window. Returns 'update', 'reload', 'again' or None, for the button used."""
    window = NotesWindow(status, good, offer_reload, offer_again, newer)
    window.show_dialog()
    if window.update_wanted:
        return 'update'
    if window.reload_wanted:
        return 'reload'
    return 'again' if window.again_wanted else None
