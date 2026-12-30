# -*- coding: utf-8 -*-
"""
Optional AI assist: reads the LETTERING of a drawing with a vision model
(Claude, ChatGPT or Gemini) and returns text + where it sits.

The AI is NOT used for geometry (vision models are poor at exact coordinates).
It only answers "what text is written where?" - the tracer then
  * removes that lettering (and the marks around it) from the line tracing, and
  * creates real Revit text notes from it.

Setup (the key never goes through chat):
  environment variable  ANTHROPIC_API_KEY | OPENAI_API_KEY | GEMINI_API_KEY (or GOOGLE_API_KEY)
  or a file  %APPDATA%\\DetailTracer\\ai.json :
      {"provider": "anthropic", "api_key": "...", "model": "..."}     (model optional)

Uses only the standard library (urllib), no extra packages.
"""
import base64
import json
import os
import re
import urllib.error
import urllib.request

DEFAULT_MODELS = {
    'anthropic': 'claude-sonnet-4-5',
    'openai': 'gpt-4o',
    'gemini': 'gemini-2.0-flash',
}
ENV_KEYS = [('anthropic', 'ANTHROPIC_API_KEY'), ('openai', 'OPENAI_API_KEY'),
            ('gemini', 'GEMINI_API_KEY'), ('gemini', 'GOOGLE_API_KEY')]

PROMPT = (
    'This is an architectural / construction detail drawing. List EVERY piece of text '
    'written on it (notes, labels, dimensions, titles) exactly as written. '
    'Reply with ONLY a JSON array, no commentary. Each item: '
    '{"t": "<text, line breaks as \\n>", "box": [x0, y0, x1, y1]} where box is the '
    'text\'s bounding box as FRACTIONS of the image width/height (0..1), origin top-left, '
    'x0<x1, y0<y1. Group the lines of one note into one item. Do not include drawing lines.'
)


class AIError(Exception):
    pass


def load_config(provider=None):
    """Returns {'provider','api_key','model'} or None.

    `provider` (from the dialog) wins over the one stored in ai.json. Keys live per
    provider in ai.json  {"keys": {"anthropic": "...", "openai": "..."}}  (the old
    single "api_key" form still works), then in the environment variables."""
    path = os.path.join(os.environ.get('APPDATA', ''), 'DetailTracer', 'ai.json')
    cfg = {}
    if os.path.exists(path):
        try:
            with open(path, 'rb') as f:
                cfg = json.loads(f.read().decode('utf-8'))
        except Exception:
            raise AIError('Could not read %s (invalid JSON).' % path)
    provider = (provider or cfg.get('provider') or '').lower() or None
    if provider is not None and provider not in DEFAULT_MODELS:
        raise AIError('Unknown AI provider "%s" (use anthropic, openai or gemini).' % provider)
    stored = cfg.get('provider')
    key = (cfg.get('keys') or {}).get(provider) if provider else None
    if not key and cfg.get('api_key') and (provider is None or stored in (None, '', provider)):
        key = cfg['api_key']
        provider = provider or (stored or '').lower() or None
    if not key:
        for prov, env in ENV_KEYS:
            if os.environ.get(env) and (provider in (None, prov)):
                provider, key = prov, os.environ[env]
                break
    if not key:
        return None
    if provider not in DEFAULT_MODELS:
        raise AIError('Unknown AI provider "%s" (use anthropic, openai or gemini).' % provider)
    return {'provider': provider, 'api_key': key, 'model': cfg.get('model') or DEFAULT_MODELS[provider]}


def _post(url, headers, body, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'),
                                 headers=dict(headers, **{'Content-Type': 'application/json'}))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', 'replace')[:400]
        raise AIError('The AI service returned HTTP %s: %s' % (e.code, detail))
    except Exception as e:
        raise AIError('Could not reach the AI service: %s' % e)


def _ask(cfg, png_bytes):
    """Send the image + prompt, return the model's text reply."""
    b64 = base64.b64encode(png_bytes).decode('ascii')
    p, key, model = cfg['provider'], cfg['api_key'], cfg['model']
    if p == 'anthropic':
        d = _post('https://api.anthropic.com/v1/messages',
                  {'x-api-key': key, 'anthropic-version': '2023-06-01'},
                  {'model': model, 'max_tokens': 4096, 'messages': [{'role': 'user', 'content': [
                      {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': b64}},
                      {'type': 'text', 'text': PROMPT}]}]})
        return ''.join(c.get('text', '') for c in d.get('content', []))
    if p == 'openai':
        d = _post('https://api.openai.com/v1/chat/completions',
                  {'Authorization': 'Bearer ' + key},
                  {'model': model, 'max_tokens': 4096, 'messages': [{'role': 'user', 'content': [
                      {'type': 'text', 'text': PROMPT},
                      {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + b64}}]}]})
        return d['choices'][0]['message']['content']
    d = _post('https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent' % model,
              {'x-goog-api-key': key},
              {'contents': [{'parts': [{'text': PROMPT},
                                       {'inline_data': {'mime_type': 'image/png', 'data': b64}}]}]})
    return ''.join(part.get('text', '') for part in d['candidates'][0]['content']['parts'])


def parse_items(reply):
    """Model reply -> [{'t': str, 'box': (x0,y0,x1,y1) fractions}]; tolerant of ``` fences."""
    s = reply.strip()
    s = re.sub(r'^```(?:json)?\s*|\s*```$', '', s, flags=re.I)
    i, j = s.find('['), s.rfind(']')
    if i < 0 or j <= i:
        raise AIError('The AI reply contained no JSON list.')
    try:
        raw = json.loads(s[i:j + 1])
    except Exception:
        raise AIError('The AI reply was not valid JSON.')
    items = []
    for it in raw:
        try:
            t = str(it['t']).strip()
            x0, y0, x1, y1 = [float(v) for v in it['box']]
        except Exception:
            continue
        x0, x1 = sorted((min(max(x0, 0.0), 1.0), min(max(x1, 0.0), 1.0)))
        y0, y1 = sorted((min(max(y0, 0.0), 1.0), min(max(y1, 0.0), 1.0)))
        if t and x1 - x0 > 0.002 and y1 - y0 > 0.002:
            items.append({'t': t, 'box': (x0, y0, x1, y1)})
    return items


def read_text(png_bytes, cfg=None, provider=None):
    """Main entry. Returns (items, info_string)."""
    cfg = cfg or load_config(provider)
    if cfg is None:
        raise AIError('No AI key found for %s. Open the Trace dialog, choose the AI provider '
                      'and click "Save key" (each person needs their own key).'
                      % (provider or 'the chosen provider'))
    reply = _ask(cfg, png_bytes)
    items = parse_items(reply)
    return items, '%s / %s: %d text items' % (cfg['provider'], cfg['model'], len(items))
