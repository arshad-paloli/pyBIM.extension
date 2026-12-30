# -*- coding: utf-8 -*-
"""
The pyBIM look. Every pyBIM window goes through here, so one setting
(pyBIM > pyBIM Info > Settings) changes all of them: light, dark or follow Revit.

In a new tool:

    import pybim_theme

    class MyWindow(forms.WPFWindow):
        def __init__(self):
            pybim_theme.load(self, script.get_bundle_file('ui.xaml'))

Write the XAML with any light colours; load() swaps them for the current theme.
Colours set from Python should use pybim_theme.brush('text') and the like.
"""
import io
import os
import re

PALETTES = {
    'light': {
        'bg': '#F6F7F9', 'surface': '#FFFFFF', 'soft': '#F2F4F7', 'line': '#E4E7EC',
        'text': '#101828', 'muted': '#667085', 'faint': '#98A2B3',
        'accent': '#2F5BEA', 'accentsoft': '#EDF2FF',
        'danger': '#C8452F', 'dangersoft': '#FDF0EE', 'ok': '#067647', 'oksoft': '#ECFDF3',
    },
    # sampled from Revit's own dark theme
    'dark': {
        'bg': '#2C3440', 'surface': '#3B4453', 'soft': '#434D5E', 'line': '#556073',
        'text': '#F5F5F5', 'muted': '#C8CFD9', 'faint': '#9DA7B6',
        'accent': '#0696D7', 'accentsoft': '#1F5573',
        'danger': '#FF9C8A', 'dangersoft': '#5A3C3F', 'ok': '#7FE3B0', 'oksoft': '#2E4C47',
    },
}
CHOICES = ('light', 'dark', 'revit')
SETTING = os.path.join(os.getenv('APPDATA', ''), 'pyBIM', 'theme.txt')


# ---------------------------------------------------------------- setting

def setting():
    """What the user chose: 'light', 'dark' or 'revit'."""
    try:
        with io.open(SETTING, 'r', encoding='utf-8') as f:
            value = f.read().strip().lower()
        if value in CHOICES:
            return value
    except (IOError, OSError):
        pass                                    # never saved
    return 'light'


def save(choice):
    folder = os.path.dirname(SETTING)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    with io.open(SETTING, 'w', encoding='utf-8') as f:
        f.write(u'{}'.format(choice))


def revit_theme():
    try:
        from Autodesk.Revit.UI import UIThemeManager, UITheme
        return 'dark' if UIThemeManager.CurrentTheme == UITheme.Dark else 'light'
    except Exception:
        return 'light'                          # Revit 2023 and older have no dark theme


def current():
    """'light' or 'dark', after following Revit if that was chosen."""
    choice = setting()
    return revit_theme() if choice == 'revit' else choice


def color(name, theme=None):
    return PALETTES[theme or current()][name]


def brush(name, theme=None):
    from System.Windows.Media import BrushConverter
    return BrushConverter().ConvertFromString(color(name, theme))


# ---------------------------------------------------------------- colour swapping

_NAMED = {'White': 'FFFFFF', 'Black': '000000', 'Gray': '808080',
          'LightGray': 'D3D3D3', 'DarkGray': 'A9A9A9', 'WhiteSmoke': 'F5F5F5'}
_TEXT = ('Foreground', 'Stroke', 'CaretBrush')
_LINE = ('BorderBrush', 'HorizontalGridLinesBrush', 'VerticalGridLinesBrush')
_PROPS = (r'Background|Foreground|BorderBrush|Fill|Stroke|CaretBrush|RowBackground|'
          r'AlternatingRowBackground|HorizontalGridLinesBrush|VerticalGridLinesBrush')
_VALUE = r'(#[0-9A-Fa-f]{8}|#[0-9A-Fa-f]{6}|White|Black|Gray|LightGray|DarkGray|WhiteSmoke)'


def _role(prop, value):
    """The palette name a colour stands for, or None to keep it as written."""
    digits = _NAMED.get(value, value[1:])[-6:]
    r, g, b = [int(digits[i:i + 2], 16) for i in (0, 2, 4)]
    light = 0.299 * r + 0.587 * g + 0.114 * b
    text = prop in _TEXT

    if max(r, g, b) - min(r, g, b) > 60:        # a real colour, not a grey
        if r > g + 40 and r > b + 40 and g < 140:
            return 'danger'
        if r > 200 and light > 200 and abs(g - b) < 30:   # pink, not yellow
            return 'dangersoft'
        if b > r + 60:
            return 'accent' if light < 190 else 'accentsoft'
        if g > r + 40 and g > b:
            return 'ok'
        return None
    if light > 200 and r > 240 and r - g > 8:   # pale red hover
        return 'dangersoft'

    if text:
        if light < 100:
            return 'text'
        if light < 140:
            return 'muted'
        return 'faint' if light < 235 else None  # white text sits on a coloured button
    if prop in _LINE:
        return 'line' if light > 120 else None
    # backgrounds and fills
    if light > 236:
        return 'surface'
    if light > 225:
        return 'soft'
    return 'line' if light > 170 else None


def themed_xaml(xaml, theme=None):
    """The XAML text with its colours swapped and the soft shadows removed."""
    palette = PALETTES[theme or current()]

    def swap(prop, value):
        role = _role(prop, value)
        return palette[role] if role else value

    xaml = re.sub(r'(Property="(%s)"\s+Value=")%s(")' % (_PROPS, _VALUE),
                  lambda m: m.group(1) + swap(m.group(2), m.group(3)) + m.group(4), xaml)
    xaml = re.sub(r'\b(%s)="%s"' % (_PROPS, _VALUE),
                  lambda m: u'{}="{}"'.format(m.group(1), swap(m.group(1), m.group(2))), xaml)

    # named brushes: <SolidColorBrush x:Key="TextDarkBrush" Color="#2D3748"/>
    def brush_tag(m):
        key = m.group(2)
        if re.search(r'Text|Icon|Fg|Foreground', key):
            prop = 'Foreground'
        elif re.search(r'Border|Separator|Line', key):
            prop = 'BorderBrush'
        else:
            prop = 'Background'
        return m.group(1) + swap(prop, m.group(3)) + m.group(4)

    xaml = re.sub(r'(<SolidColorBrush\s+x:Key="(\w+)"\s+Color=")%s(")' % _VALUE, brush_tag, xaml)

    def flat(match):
        tag = re.sub(r'\s+Opacity="[^"]*"', '', match.group(0))
        return tag.replace('<DropShadowEffect', '<DropShadowEffect Opacity="0"', 1)

    return re.sub(r'<DropShadowEffect\b[^>]*>', flat, xaml)


# ---------------------------------------------------------------- controls without their own style

def _control_styles(theme):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pybim_controls.xaml')
    with io.open(path, 'r', encoding='utf-8-sig') as f:
        xaml = f.read()
    for name, value in PALETTES[theme].items():
        xaml = xaml.replace(u'"@' + name + u'"', u'"' + value + u'"')
    from System.Windows.Markup import XamlReader
    return XamlReader.Parse(xaml)


def _system_colours(window, theme):
    """Windows' own control styles (grids, lists) take their text colour from these."""
    from System.Windows import SystemColors
    for key, name in ((SystemColors.ControlTextBrushKey, 'text'),
                      (SystemColors.WindowTextBrushKey, 'text'),
                      (SystemColors.ControlBrushKey, 'surface'),
                      (SystemColors.WindowBrushKey, 'surface'),
                      (SystemColors.GrayTextBrushKey, 'faint'),
                      (SystemColors.HighlightBrushKey, 'accentsoft'),
                      (SystemColors.HighlightTextBrushKey, 'text'),
                      (SystemColors.InactiveSelectionHighlightBrushKey, 'accentsoft'),
                      (SystemColors.InactiveSelectionHighlightTextBrushKey, 'text')):
        window.Resources[key] = brush(name, theme)


def _pyrevit_colours(window, theme):
    """pyRevit gives its windows a light palette and picks text colours from it."""
    for key in list(window.Resources.Keys):
        name = u'{}'.format(key)
        if not (name.startswith('pyRevit') and name.endswith('Brush')):
            continue
        if 'Foreground' in name or 'Text' in name:
            role = 'text'
        elif 'Border' in name:
            role = 'line'
        elif 'Accent' in name:
            role = 'accent'
        elif 'Hover' in name or 'Select' in name:
            role = 'accentsoft'
        elif 'Background' in name:
            role = 'surface'
        else:
            continue
        window.Resources[key] = brush(role, theme)
    # undo the text colours pyRevit chose against its light palette
    managed = getattr(window, '_contrast_managed', None) or {}
    for element, contrast_style in list(managed.items()):
        if element.Style is contrast_style:
            element.Style = contrast_style.BasedOn
    managed.clear()


def _title_bar(window, theme):
    """Colour the Windows title bar of an ordinary window to match the theme."""
    def apply(*_):
        try:
            from System.Windows.Interop import WindowInteropHelper
            from pyrevit.labs import Common

            def colorref(name):
                value = PALETTES[theme][name].lstrip('#')
                return int(value[4:6] + value[2:4] + value[0:2], 16)

            hwnd = WindowInteropHelper(window).EnsureHandle()
            Common.DwmApi.SetImmersiveDarkMode(hwnd, theme == 'dark')
            Common.DwmApi.SetTitleBarColors(hwnd, colorref('bg'), colorref('text'))
        except Exception:
            pass    # older pyRevit or Windows: the title bar simply stays as it is
    apply()
    window.Loaded += apply


def style(window, theme=None):
    """Themed default controls and text colour for a window that is already loaded."""
    theme = theme or current()
    _system_colours(window, theme)
    if theme == 'dark':
        _pyrevit_colours(window, theme)
    window.Resources.MergedDictionaries.Add(_control_styles(theme))
    window.Foreground = brush('text', theme)
    if not window.AllowsTransparency:          # an ordinary window with a title bar
        window.Background = brush('bg', theme)
        _title_bar(window, theme)

def load(window, source, literal_string=False, **kwargs):
    """Use in place of forms.WPFWindow.__init__(window, source)."""
    from pyrevit import forms
    if not literal_string:
        if not os.path.isabs(source):
            from pyrevit import script
            source = script.get_bundle_file(source) or source
        with io.open(source, 'r', encoding='utf-8-sig') as f:
            source = f.read()
    theme = current()
    source = re.sub(r'^\s*<\?xml[^>]*\?>', '', source)
    forms.WPFWindow.__init__(window, themed_xaml(source, theme), literal_string=True, **kwargs)
    style(window, theme)
