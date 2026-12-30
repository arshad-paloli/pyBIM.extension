# -*- coding: utf-8 -*-
"""
Per-user storage of AI keys (Claude / ChatGPT / Gemini) for the optional AI step.

The key is saved in  %APPDATA%\\DetailTracer\\ai.json  - a folder of the CURRENT
Windows user, outside the extension. Sharing or copying the extension therefore
never shares a key; every team member signs up for and saves their own.

File format (engine/ai_assist.py reads the same file):
    {"provider": "anthropic", "keys": {"anthropic": "...", "openai": "..."}}

Plain Python 2/3 (runs in pyRevit's IronPython and in the test CPython).
"""
import json
import os

# (id, label shown in the dialog, page where a person creates an account / API key)
PROVIDERS = [
    ('anthropic', 'Claude (Anthropic)',  'https://platform.claude.com/settings/keys'),
    ('openai',    'ChatGPT (OpenAI)',    'https://platform.openai.com/api-keys'),
    ('gemini',    'Gemini (Google)',     'https://aistudio.google.com/app/apikey'),
]
ENV_VARS = {'anthropic': ('ANTHROPIC_API_KEY',),
            'openai': ('OPENAI_API_KEY',),
            'gemini': ('GEMINI_API_KEY', 'GOOGLE_API_KEY')}


def path():
    return os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'DetailTracer', 'ai.json')


def _read():
    try:
        with open(path(), 'rb') as f:
            d = json.loads(f.read().decode('utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write(d):
    p = path()
    folder = os.path.dirname(p)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    data = json.dumps(d, indent=2)
    if not isinstance(data, bytes):
        data = data.encode('utf-8')
    with open(p, 'wb') as f:
        f.write(data)


def status(provider):
    """'saved' (in ai.json), 'env' (environment variable) or 'none'."""
    d = _read()
    if (d.get('keys') or {}).get(provider):
        return 'saved'
    if d.get('api_key') and (d.get('provider') or '').lower() == provider:
        return 'saved'                                   # older single-key file
    for var in ENV_VARS.get(provider, ()):
        if os.environ.get(var):
            return 'env'
    return 'none'


def save_key(provider, key):
    """Store `key` for `provider` and make that provider the default. Other keys are kept."""
    key = (key or '').strip()
    if provider not in ENV_VARS or not key:
        raise ValueError('Choose a provider and paste a key first.')
    d = _read()
    keys = dict(d.get('keys') or {})
    if d.get('api_key') and (d.get('provider') or '').lower() in ENV_VARS:   # migrate old form
        keys.setdefault(d['provider'].lower(), d['api_key'])
    d.pop('api_key', None)
    keys[provider] = key
    d['keys'] = keys
    d['provider'] = provider
    _write(d)


def remove_key(provider):
    d = _read()
    keys = dict(d.get('keys') or {})
    keys.pop(provider, None)
    d['keys'] = keys
    if d.get('provider') == provider:
        d.pop('api_key', None)
    _write(d)
