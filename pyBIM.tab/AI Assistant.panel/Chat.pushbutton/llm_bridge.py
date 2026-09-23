# -*- coding: utf-8 -*-
"""
Talks to the Claude API (Messages endpoint) with tool-use enabled.

Flow per user message:
  1. Send prompt + Revit context + TOOL_SCHEMA to Claude.
  2. If Claude returns tool_use blocks -> dispatch each via revit_functions.dispatch,
     send the tool_result(s) back, repeat until Claude returns a plain text reply.
  3. If Claude has no matching tool for the request, it is instructed to fall back to
     emitting a `run_generated_code` tool call instead of guessing at a function that
     doesn't exist -> that always goes through the user-confirmation UI before running.

Requires an API key. Put it in config.json next to this file:
    { "api_key": "sk-ant-..." }
Never hardcode the key in source.
"""
import os
import json
import clr

clr.AddReference("System.Net.Http")
from System.Net.Http import HttpClient, StringContent
from System.Text import Encoding

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-sonnet-4-6"
ANTHROPIC_VERSION = "2023-06-01"

HERE = os.path.dirname(__file__)
CONFIG_PATH = os.path.join(HERE, "config.json")

SYSTEM_PROMPT = """You are pyBIM's in-Revit AI assistant. You help the user modify a live \
Revit model by calling the tools provided. Rules:
- Prefer an existing tool function whenever one fits the request.
- Only call run_generated_code when no existing tool can do what's asked. Keep generated \
code minimal, safe, and scoped to the Revit API objects `doc` and `uidoc` (already available) \
-- never scan the whole filesystem, never make network calls, never touch other applications.
- Use the supplied Revit context (levels, wall types, current selection, active view) to fill \
in arguments instead of asking the user for things you can infer.
- After tool results come back, reply to the user in plain, brief language describing what \
happened (or what went wrong).
"""

TOOL_SCHEMA = [
    {
        "name": "create_wall",
        "description": "Create a single straight wall between two points on a level.",
        "input_schema": {
            "type": "object",
            "properties": {
                "start": {"type": "object", "properties": {
                    "x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}}},
                "end": {"type": "object", "properties": {
                    "x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}}},
                "level_name": {"type": "string"},
                "wall_type_name": {"type": "string"},
                "height": {"type": "number"},
            },
            "required": ["start", "end"],
        },
    },
    {
        "name": "move_element",
        "description": "Move a single element by a vector, in feet.",
        "input_schema": {
            "type": "object",
            "properties": {
                "element_id": {"type": "integer"},
                "vector": {"type": "object", "properties": {
                    "x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}}},
            },
            "required": ["element_id", "vector"],
        },
    },
    {
        "name": "copy_element",
        "description": "Copy an element one or more times along a repeated offset vector.",
        "input_schema": {
            "type": "object",
            "properties": {
                "element_id": {"type": "integer"},
                "offset": {"type": "object", "properties": {
                    "x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}}},
                "count": {"type": "integer"},
            },
            "required": ["element_id", "offset"],
        },
    },
    {
        "name": "get_selection",
        "description": "Get the elements currently selected in Revit.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_elements_by_category",
        "description": "List elements in the model by BuiltInCategory name, e.g. OST_Walls.",
        "input_schema": {
            "type": "object",
            "properties": {"category_name": {"type": "string"}},
            "required": ["category_name"],
        },
    },
    {
        "name": "run_generated_code",
        "description": (
            "Fallback ONLY: run a short Python snippet against the live Revit API when no "
            "other tool fits. Always shown to the user for confirmation before it executes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "explanation": {"type": "string",
                                 "description": "One sentence on what this code does, for the confirmation prompt."},
            },
            "required": ["code", "explanation"],
        },
    },
]


def _load_api_key():
    if not os.path.exists(CONFIG_PATH):
        raise RuntimeError(
            "Missing config.json next to this tool. Create it with: {\"api_key\": \"sk-ant-...\"}")
    with open(CONFIG_PATH, "r") as f:
        cfg = json.load(f)
    key = cfg.get("api_key")
    if not key:
        raise RuntimeError("config.json is missing an 'api_key' value.")
    return key


_client = None


def _get_client():
    global _client
    if _client is None:
        _client = HttpClient()
    return _client


def _post(messages):
    api_key = _load_api_key()
    body = {
        "model": MODEL,
        "max_tokens": 1024,
        "system": SYSTEM_PROMPT,
        "tools": TOOL_SCHEMA,
        "messages": messages,
    }
    payload = json.dumps(body)

    client = _get_client()
    content = StringContent(payload, Encoding.UTF8, "application/json")
    content.Headers.Add("x-api-key", api_key)
    content.Headers.Add("anthropic-version", ANTHROPIC_VERSION)
    # Content-Type header is set by StringContent already.

    response = client.PostAsync(API_URL, content).Result
    response_text = response.Content.ReadAsStringAsync().Result

    if not response.IsSuccessStatusCode:
        raise RuntimeError("Claude API error ({}): {}".format(
            int(response.StatusCode), response_text))

    return json.loads(response_text)


def send_turn(user_text, revit_context, history, dispatcher):
    """
    user_text: the new chat message from the user
    revit_context: dict from context.build_context()
    history: list of prior {"role": ..., "content": ...} messages (Anthropic format)
    dispatcher: REQUIRED callable(name, kwargs) -> dict result. This is called for
                every tool the model invokes, including run_generated_code. The caller
                (script.py) is responsible for routing this onto Revit's API thread via
                ExternalEvent (a modeless WPF window's button handler runs on the WPF
                thread, not Revit's) and for showing the confirmation UI when
                name == "run_generated_code".

    Returns (final_text, updated_history)
    """
    context_note = "Current Revit context:\n" + json.dumps(revit_context)
    messages = list(history)
    messages.append({"role": "user", "content": user_text + "\n\n" + context_note})

    for _ in range(6):  # hard cap on tool-call round-trips per turn
        result = _post(messages)
        content_blocks = result.get("content", [])
        messages.append({"role": "assistant", "content": content_blocks})

        tool_uses = [b for b in content_blocks if b.get("type") == "tool_use"]
        if not tool_uses:
            text = "".join(b.get("text", "") for b in content_blocks if b.get("type") == "text")
            return text, messages

        tool_results = []
        for tu in tool_uses:
            name = tu["name"]
            args = tu.get("input", {})
            tool_use_id = tu["id"]

            outcome = dispatcher(name, args)

            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": json.dumps(outcome),
                "is_error": not outcome.get("ok", False),
            })

        messages.append({"role": "user", "content": tool_results})

    return "Stopped after several tool calls without a final answer — please rephrase.", messages
