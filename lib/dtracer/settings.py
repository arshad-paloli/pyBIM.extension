# -*- coding: utf-8 -*-
"""Tiny wrapper around the pyRevit config file (section [DetailTracer])."""
import json
from pyrevit import script

_SECTION = 'DetailTracer'


def get(name, default=None):
    try:
        return script.get_config(_SECTION).get_option(name, default)
    except Exception:
        return default


def put(name, value):
    try:
        script.get_config(_SECTION).set_option(name, value)
        script.save_config()
    except Exception:
        pass


def get_json(name, default=None):
    raw = get(name, None)
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def put_json(name, obj):
    try:
        put(name, json.dumps(obj))
    except Exception:
        pass
