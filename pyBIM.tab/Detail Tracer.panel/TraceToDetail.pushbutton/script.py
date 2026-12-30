# -*- coding: utf-8 -*-
__title__ = 'Trace to\nDetail'
__author__ = 'Detail Tracer'
__doc__ = """Create a Drafting View from a PDF, image or sketch.

Vector PDFs are read exactly (no tracing needed). Pictures and sketches are
traced into clean detail lines. Adds a NEW drafting view and detail lines -
nothing existing in the model is changed.

Run "Setup Engine" once before first use."""

import os
import sys
import shutil
import tempfile

from pyrevit import revit, DB, forms, script
import pybim_theme
from System.Windows import FontWeights

from dtracer import builder, engine_client, settings, ai_keys

doc = revit.doc
uidoc = revit.uidoc
class _QuietOutput(object):
    """The results window is not shown any more; messages are kept and only the ones
    that need attention are shown in a small message at the end."""
    def __init__(self):
        self.lines = []

    def print_md(self, text):
        self.lines.append(text)


output = _QuietOutput()

SRC_FILTER = ('Drawings (*.pdf;*.png;*.jpg;*.jpeg;*.bmp;*.tif;*.tiff)|'
              '*.pdf;*.png;*.jpg;*.jpeg;*.bmp;*.tif;*.tiff')
DEFAULT_STYLE = '<default>'
MODES = [('auto',   'Auto (vector PDF if possible, else trace)'),
         ('vector', 'Vector PDF only (exact)'),
         ('raster', 'Trace picture / sketch')]

AUTO_MODES = [('detailed', 'Automatic - Detailed (keeps most detail)'),
              ('balanced', 'Automatic - Balanced (recommended)'),
              ('clean',    'Automatic - Clean (fewest, longest lines)'),
              ('off',      'Manual (use the values above)')]

DEFAULTS = {
    'view_scale': '5', 'src_scale': '1', 'dpi': '200', 'page': '1', 'mode': 'auto',
    'simplify_mm': '0.2', 'min_length_mm': '1.0', 'ortho_deg': '2', 'threshold': 'otsu',
    'gap_mm': '1.5', 'straight': '1.2', 'auto': 'balanced', 'preview': False, 'ai': False, 'ai_provider': 'anthropic', 'hatch': True, 'dims': True, 'photo': False, 'sketch': False, 'grid_mm': '5', 'ignore_text': True, 'dashes': True,
    'weights': True, 'text': True, 'regions': True, 'underlay': False, 'calibrate': False,
}


class OptionsWindow(forms.WPFWindow):
    def __init__(self, xaml_path, src_path, style_names, guesses, last):
        pybim_theme.load(self, xaml_path)
        try:                                # never taller than the screen's work area
            import System.Windows
            self.MaxHeight = System.Windows.SystemParameters.WorkAreaHeight
        except Exception:
            pass
        self.result = None
        self._ready = False
        self.src_path = src_path
        self.crop = None                    # (x0, y0, x1, y1) fractions of the picture, or None

        v = dict(DEFAULTS)
        v.update(last or {})
        if not src_path.lower().endswith('.pdf'):
            v['calibrate'] = True          # pictures have no known scale -> default to calibrating

        self.lbl_file.Text = os.path.basename(src_path)
        self.tb_view_name.Text = os.path.splitext(os.path.basename(src_path))[0]
        for s in ('1', '2', '5', '10', '20', '50'):
            self.cb_view_scale.Items.Add(s)
        self.cb_view_scale.Text = str(v['view_scale'])
        self.tb_page.Text = str(v['page'])
        self.tb_page.IsEnabled = src_path.lower().endswith('.pdf')

        self.tb_src_scale.Text = str(v['src_scale'])
        self.tb_dpi.Text = str(v['dpi'])
        self.rb_scale.IsChecked = not v['calibrate']
        self.rb_calib.IsChecked = bool(v['calibrate'])

        for key, label in MODES:
            self.cb_mode.Items.Add(label)
        self.cb_mode.SelectedIndex = [k for k, _ in MODES].index(v['mode']) \
            if v['mode'] in [k for k, _ in MODES] else 0
        self.tb_simplify.Text = str(v['simplify_mm'])
        self.tb_minlen.Text = str(v['min_length_mm'])
        self.tb_ortho.Text = str(v['ortho_deg'])
        self.cb_threshold.Items.Add('otsu')
        self.cb_threshold.Items.Add('adaptive')
        self.cb_threshold.SelectedIndex = 1 if v['threshold'] == 'adaptive' else 0

        self.tb_gap.Text = str(v['gap_mm'])
        self.tb_straight.Text = str(v['straight'])
        for key, label in AUTO_MODES:
            self.cb_auto.Items.Add(label)
        self.cb_auto.SelectedIndex = [k for k, _ in AUTO_MODES].index(v['auto']) \
            if v['auto'] in [k for k, _ in AUTO_MODES] else 1
        self.chk_ignore_text.IsChecked = bool(v['ignore_text'])
        self.chk_dashes.IsChecked = bool(v['dashes'])
        self.chk_weights.IsChecked = bool(v['weights'])
        self.chk_text.IsChecked = bool(v['text'])
        self.chk_regions.IsChecked = bool(v['regions'])
        self.chk_hatch.IsChecked = bool(v['hatch'])
        self.chk_dims.IsChecked = bool(v['dims'])
        self.chk_underlay.IsChecked = bool(v['underlay'])
        self.chk_preview.IsChecked = bool(v['preview'])
        self.chk_ai.IsChecked = bool(v['ai'])
        self.chk_photo.IsChecked = bool(v['photo'])
        self.chk_sketch.IsChecked = bool(v['sketch'])
        self.tb_grid.Text = str(v['grid_mm'])
        self.pnl_ai.IsEnabled = bool(v['ai'])
        ids = [p[0] for p in ai_keys.PROVIDERS]
        for pid, label, _url in ai_keys.PROVIDERS:
            self.cb_ai_provider.Items.Add(label)
        self.cb_ai_provider.SelectedIndex = ids.index(v['ai_provider']) \
            if v.get('ai_provider') in ids else 0

        for combo, key in ((self.cb_thin, 'thin'), (self.cb_medium, 'medium'),
                           (self.cb_wide, 'wide'), (self.cb_dash, 'dashed')):
            combo.Items.Add(DEFAULT_STYLE)
            for n in style_names:
                combo.Items.Add(n)
            want = v.get('style_' + key) or guesses.get(key) or DEFAULT_STYLE
            combo.SelectedItem = want if want in style_names else DEFAULT_STYLE
        self._ready = True
        self.on_size_mode(None, None)
        self._refresh_ai_status()

    # --- area selection --------------------------------------------------
    def _update_area_button(self):
        self.btn_area.Content = 'Area selected (change)' if self.crop else 'Select area...'
        self.btn_area.FontWeight = FontWeights.SemiBold if self.crop else FontWeights.Normal

    def on_select_area(self, sender, args):
        """Let the user drag a rectangle on the picture; only that area is traced."""
        try:
            dpi = float(self.tb_dpi.Text)
            page = int(float(self.tb_page.Text))
        except Exception:
            dpi, page = 200.0, 1
        work = tempfile.mkdtemp(prefix='dtracer_area_')
        try:
            res = engine_client.pick_area(work, self.src_path, page, dpi,
                                          bool(self.chk_photo.IsChecked), self.crop)
        except engine_client.EngineError as e:
            forms.alert(str(e), title='Select area')
            return
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if res.get('cancelled'):
            return
        c = res.get('crop')
        self.crop = tuple(c) if c else None
        self._update_area_button()

    # --- AI on / off -----------------------------------------------------
    def on_ai_toggle(self, sender, args):
        """The AI settings only work when the AI option is ticked."""
        if hasattr(self, 'pnl_ai'):
            self.pnl_ai.IsEnabled = bool(self.chk_ai.IsChecked)

    # --- AI key handling -------------------------------------------------
    def _provider(self):
        i = self.cb_ai_provider.SelectedIndex
        return ai_keys.PROVIDERS[i if i >= 0 else 0]

    def _refresh_ai_status(self):
        pid, label, _url = self._provider()
        st = ai_keys.status(pid)
        if st == 'saved':
            self.lbl_ai_status.Text = u'Key saved on this PC for %s.' % label
        elif st == 'env':
            self.lbl_ai_status.Text = u'Using the key from your Windows environment variable.'
        else:
            self.lbl_ai_status.Text = u'No key yet for %s - sign up, then paste and save it.' % label

    def on_ai_provider(self, sender, args):
        if getattr(self, '_ready', False):
            self.pb_ai_key.Password = ''
            self._refresh_ai_status()

    def on_ai_signup(self, sender, args):
        """Open the provider's page where each person creates their own account / key."""
        url = self._provider()[2]
        try:
            os.startfile(url)
        except Exception:
            try:
                psi = engine_client.ProcessStartInfo(url)
                psi.UseShellExecute = True
                engine_client.Process.Start(psi)
            except Exception:
                forms.alert('Open this page in your browser:\n\n' + url, title='Sign up')

    def _save_typed_key(self):
        """Save what is in the key box (if anything). Returns True when a key was saved."""
        key = self.pb_ai_key.Password
        if not key or not key.strip():
            return False
        ai_keys.save_key(self._provider()[0], key)
        self.pb_ai_key.Password = ''
        self._refresh_ai_status()
        return True

    def on_ai_save(self, sender, args):
        try:
            if not self._save_typed_key():
                forms.alert('Paste your API key into the box first.', title='AI key')
                return
            self.chk_ai.IsChecked = True
        except Exception as e:
            forms.alert('Could not save the key: %s' % e, title='AI key')

    def on_ai_remove(self, sender, args):
        try:
            ai_keys.remove_key(self._provider()[0])
        except Exception as e:
            forms.alert('Could not remove the key: %s' % e, title='AI key')
        self._refresh_ai_status()

    # --- events ----------------------------------------------------------
    def on_size_mode(self, sender, args):
        if not getattr(self, '_ready', False):
            return
        self.tb_src_scale.IsEnabled = bool(self.rb_scale.IsChecked)

    def on_cancel(self, sender, args):
        self.result = None
        self.Close()

    def on_ok(self, sender, args):
        try:
            self._save_typed_key()                # a key typed but not yet saved is saved now
        except Exception as e:
            forms.alert('Could not save the key: %s' % e, title='AI key')
            return
        if self.chk_ai.IsChecked and ai_keys.status(self._provider()[0]) == 'none':
            forms.alert('The AI option is ticked but there is no key for %s yet.\n\n'
                        'Click "Sign up / get a key...", create your key, paste it and click '
                        '"Save key" - or untick the AI option.' % self._provider()[1],
                        title='AI key')
            return
        try:
            o = {
                'view_name': self.tb_view_name.Text.strip(),
                'view_scale': int(float(self.cb_view_scale.Text)),
                'page': int(float(self.tb_page.Text)),
                'calibrate': bool(self.rb_calib.IsChecked),
                'src_scale': float(self.tb_src_scale.Text),
                'dpi': float(self.tb_dpi.Text),
                'mode': MODES[self.cb_mode.SelectedIndex][0],
                'simplify_mm': float(self.tb_simplify.Text),
                'min_length_mm': float(self.tb_minlen.Text),
                'ortho_deg': float(self.tb_ortho.Text),
                'snap_mm': 0.5,
                'gap_mm': float(self.tb_gap.Text),
                'straight': float(self.tb_straight.Text),
                'auto': AUTO_MODES[self.cb_auto.SelectedIndex][0],
                'ignore_text': bool(self.chk_ignore_text.IsChecked),
                'dashes': bool(self.chk_dashes.IsChecked),
                'threshold': str(self.cb_threshold.SelectedItem),
                'weights': bool(self.chk_weights.IsChecked),
                'text': bool(self.chk_text.IsChecked),
                'regions': bool(self.chk_regions.IsChecked),
                'hatch': bool(self.chk_hatch.IsChecked),
                'dims': bool(self.chk_dims.IsChecked),
                'underlay': bool(self.chk_underlay.IsChecked),
                'preview': bool(self.chk_preview.IsChecked),
                'ai': bool(self.chk_ai.IsChecked),
                'photo': bool(self.chk_photo.IsChecked),
                'sketch': bool(self.chk_sketch.IsChecked),
                'grid_mm': max(0.0, float(self.tb_grid.Text or 0)),
                'crop': self.crop,
                'ai_provider': self._provider()[0],
                'style_thin': str(self.cb_thin.SelectedItem),
                'style_medium': str(self.cb_medium.SelectedItem),
                'style_wide': str(self.cb_wide.SelectedItem),
                'style_dashed': str(self.cb_dash.SelectedItem),
            }
            if o['view_scale'] < 1 or o['page'] < 1 or o['dpi'] < 20 or o['src_scale'] <= 0:
                raise ValueError('range')
        except Exception:
            forms.alert('Please check the numbers: view scale, page, DPI and source scale '
                        'must be positive numbers.', title='Trace to Detail')
            return
        self.result = o
        self.Close()


class _NoGroup(object):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _group(name):
    """One undo step for the whole job (falls back to nothing if unavailable)."""
    try:
        return revit.TransactionGroup(name)
    except Exception:
        return _NoGroup()


def _style_obj(styles, name):
    return None if (not name or name == DEFAULT_STYLE) else styles.get(name)


def main():
    if not engine_client.get_python():
        forms.alert('The tracing engine is not installed yet.\n\n'
                    'Click "Setup Engine" on this tab once, then try again.',
                    title='Trace to Detail', exitscript=True)

    src = forms.pick_file(files_filter=SRC_FILTER)
    if not src:
        return

    styles = builder.get_line_styles(doc)
    names = sorted(styles)
    guesses = {
        'thin': builder.guess_style(styles, ('thin',)),
        'medium': builder.guess_style(styles, ('medium',)),
        'wide': builder.guess_style(styles, ('wide',)),
        'dashed': builder.guess_style(styles, ('hidden',), ('dash',)),
    }
    last = settings.get_json('last_options', {})
    win = OptionsWindow(os.path.join(os.path.dirname(__file__), 'options.xaml'),
                        src, names, guesses, last)
    win.ShowDialog()
    o = win.result
    if not o:
        return
    saved = dict(o)
    saved.pop('view_name', None)
    saved.pop('crop', None)                  # the area belongs to this picture only
    settings.put_json('last_options', saved)

    work = tempfile.mkdtemp(prefix='dtracer_')
    try:
        # ---- 1. calibration (optional) ---------------------------------
        if o['calibrate']:
            res = engine_client.pick(work, src, o['page'], o['dpi'], o.get('photo'))
            if res.get('cancelled'):
                return
            paper_mm = res['px_distance'] * 25.4 / o['dpi']
            real = forms.ask_for_string(
                default='1000',
                prompt='The two points are %.1f mm apart on the page.\n'
                       'What is the REAL distance between them (mm)?' % paper_mm,
                title='Calibrate')
            try:
                real = float(real)
                assert real > 0
            except Exception:
                forms.alert('That is not a valid distance. Nothing was created.')
                return
            o['source_scale'] = real / paper_mm
        else:
            o['source_scale'] = o['src_scale']

        # ---- 2. trace (external engine) --------------------------------
        output.print_md('### Tracing `%s` ...' % os.path.basename(src))
        output.print_md('Source scale used: **1 : %.3f**' % o['source_scale'])
        try:
            data = engine_client.trace(work, src, o)
        except engine_client.EngineError as e:
            forms.alert(str(e), title='Tracing failed')
            return

        if data.get('cancelled'):
            return
        st = data.get('stats', {})
        output.print_md('Method: **%s** | lines: **%d** | arcs: **%d** | filled regions: **%d** | text: **%d**' % (
            data['mode_used'], len(data['lines']), len(data.get('arcs', [])),
            len(data['regions']), len(data['texts'])))
        if st.get('vertical') is not None:
            output.print_md('Made exactly straight: **%d** vertical and **%d** horizontal lines '
                            '(within %.0f deg of true).' % (st['vertical'], st['horizontal'],
                                                            o['ortho_deg'] + 1.0))
        if st.get('ai'):
            output.print_md('AI: %s' % st['ai'])
        dims = data.get('dimensions', [])
        if st.get('hatch_regions') or dims:
            output.print_md('Recognised: **%d** hatched region(s), **%d** dimension string(s) (%d values).'
                            % (st.get('hatch_regions', 0), len(dims), st.get('dim_values', 0)))
        if st.get('dim_note'):
            output.print_md('**Check the scale:** ' + st['dim_note'])
        if not data['lines'] and not data.get('arcs') and not data['regions'] and not data['texts'] and not dims:
            forms.alert('Nothing was found to trace.\n\nTips: raise the DPI, try the '
                        '"adaptive" threshold, or lower "Ignore lines shorter".',
                        title='Trace to Detail')
            return
        if len(data['lines']) > 15000:
            if not forms.alert('%d lines will be created. That can take a few minutes '
                               'and make the view heavy.\n\nContinue?' % len(data['lines']),
                               title='Trace to Detail', yes=True, no=True):
                return

        # ---- 3. build in Revit ----------------------------------------
        style_by_w = {0: _style_obj(styles, o['style_thin']),
                      1: _style_obj(styles, o['style_medium']),
                      2: _style_obj(styles, o['style_wide'])}
        dash_style = _style_obj(styles, o['style_dashed'])
        region_type = builder.solid_region_type(doc) if data['regions'] else None

        summary = []
        view = None
        state = {'cancelled': False}
        try:
            with forms.ProgressBar(title='Drawing detail lines ... ({value} of {max_value})',
                                   cancellable=True) as pb:
                def progress(i, total):
                    pb.update_progress(i, total)
                    if pb.cancelled:
                        state['cancelled'] = True
                    return not pb.cancelled

                grp = _group('Trace to Detail')
                grp.__enter__()
                try:
                  uinfo = []
                  inst_id = None
                  # transaction 1: the view and the (resized) picture - committed first so
                  # Revit settles the picture's real position before we measure it
                  with revit.Transaction('Trace to Detail - view', swallow_errors=True):
                    view = builder.create_drafting_view(doc, o['view_name'], o['view_scale'])
                    if o['underlay'] and data.get('underlay'):
                        try:
                            _inst, uinfo = builder.place_underlay(
                                doc, view, data['underlay'],
                                data['width_mm'], data['height_mm'])
                            inst_id = _inst.Id
                            summary.append('Source image placed as underlay.')
                        except Exception as e:
                            summary.append('Underlay skipped (%s).' % e)
                  # transaction 2: correct the picture position, then draw the geometry
                  with revit.Transaction('Trace to Detail - draw', swallow_errors=True):
                    if inst_id is not None:
                        try:
                            uinfo = uinfo + builder.fix_underlay(
                                doc, view, inst_id, data['width_mm'], data['height_mm'])
                        except Exception as e:
                            uinfo.append('fix error: %s' % e)
                        for ln in uinfo:
                            summary.append('Underlay debug - ' + ln)
                        try:                          # also keep a copy on disk
                            with open(os.path.join(tempfile.gettempdir(),
                                                   'dtracer_underlay.log'), 'w') as fh:
                                fh.write('\n'.join(uinfo))
                        except Exception:
                            pass
                    made, skipped, failed = builder.draw_lines(
                        doc, view, data['lines'], style_by_w, dash_style, progress)
                    summary.append('Detail lines: %d created, %d too short, %d failed.'
                                   % (made, skipped, failed))
                    if data.get('arcs'):
                        a_made, a_skip, a_back = builder.draw_arcs(
                            doc, view, data['arcs'], style_by_w, dash_style)
                        summary.append('Arcs: %d created, %d too small, %d drawn as 2 lines.'
                                       % (a_made, a_skip, a_back))
                    invisible = _style_obj(styles, builder.guess_style(styles, ('invisible',)))
                    if data['regions']:
                        has_hatch = any(r.get('hatch') for r in data['regions'])
                        if region_type is None and not has_hatch:
                            summary.append('Filled regions skipped: no solid FilledRegionType in project.')
                        else:
                            ok, bad = builder.draw_regions(doc, view, data['regions'], region_type, invisible)
                            summary.append('Filled regions: %d created, %d failed.' % (ok, bad))
                    texts = list(data['texts'])
                    if dims:
                        ok, failed_ch = builder.draw_dimensions(
                            doc, view, dims, invisible, ref_half_mm=1.5 * o['source_scale'],
                            text_ratio=float(o['source_scale']) / float(o['view_scale']))
                        summary.append('Dimension strings: %d created, %d fell back to lines + text.'
                                       % (ok, len(failed_ch)))
                        if invisible is None:
                            summary.append('No "Invisible lines" style found: the small dimension '
                                           'reference lines are visible.')
                        for ch in failed_ch:                 # keep the original look when Revit refuses
                            builder.draw_lines(doc, view, ch['gfx'], style_by_w, dash_style)
                            texts.extend(ch['texts'])
                    if texts:
                        ok, bad = builder.draw_texts(doc, view, texts, o['view_scale'], o['source_scale'])
                        summary.append('Text notes: %d created, %d failed.' % (ok, bad))
                except Exception:
                    grp.__exit__(*sys.exc_info())
                    raise
                else:
                    grp.__exit__(None, None, None)
        except builder.Cancelled:
            state['cancelled'] = True
        if state['cancelled'] or view is None:
            forms.alert('Cancelled - nothing was added to the model.', title='Trace to Detail')
            return

        # ---- 4. show the result ---------------------------------------
        try:
            uidoc.ActiveView = view
            for uv in uidoc.GetOpenUIViews():
                if uv.ViewId == view.Id:
                    uv.ZoomToFit()
        except Exception:
            pass
        output.print_md('---')
        for line in summary:
            output.print_md('* ' + line)
        output.print_md('View **%s** created at 1:%d.' % (view.Name, o['view_scale']))
        notes = [l.replace('**', '') for l in output.lines if l.startswith('**Check the scale')]
        if notes:                                    # the one message that really needs attention
            forms.alert('\n\n'.join(notes), title='Trace to Detail')
    finally:
        shutil.rmtree(work, ignore_errors=True)


main()
