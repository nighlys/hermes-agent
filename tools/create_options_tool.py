"""``muse.create_options``: one-tap quick approvals for proactive work.

The proactivity contract (``agent/AGENTS.md`` § Proactivity): do the hard work
first yourself, and ask first — as quick options ready for one tap — before
speaking for the user to other people, signing them up, spending their money,
or deleting/cancelling something of theirs. This tool is that surface: a
single question with 2-4 tappable options, rendered by the same surface
callback bridge ``clarify`` uses (CLI / gateway / TUI), so the answer comes
back as a tool result the agent can act on immediately.

Thin by design: validation and defaults live here, rendering lives in
``tools.clarify_tool``. Registered (not plugin): ``agent/AGENTS.md`` names the
tool by its dotted name, and the core toolset is the only way the name
reaches every surface.
"""

from typing import Callable, Optional

from tools.clarify_tool import clarify_tool
from tools.registry import registry, tool_error

# The clarify surface caps choices at 4 (MAX_CHOICES in tools.clarify_tool);
# one-tap approvals need at least 2.
MIN_OPTIONS = 2
MAX_OPTIONS = 4
_UNAVAILABLE = "muse.create_options is not available in this execution context."


def create_options_tool(prompt, options, callback: Optional[Callable] = None) -> str:
    """Present ``prompt`` with tappable ``options``; return the clarify result JSON.

    ``callback(questions) -> {"answers", "outcome", "notice"?}`` is the
    platform-injected clarify bridge (cli.py / gateway / tui_gateway). The
    first option is marked recommended by the clarify layer.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        return tool_error("prompt must be non-empty text.")
    if not isinstance(options, list) or not all(isinstance(o, str) for o in options):
        return tool_error("options must be a list of strings.")
    cleaned = [o.strip() for o in options if o.strip()][:MAX_OPTIONS]
    if len(cleaned) < MIN_OPTIONS:
        return tool_error(
            f"options needs at least {MIN_OPTIONS} non-blank entries "
            f"(got {len(cleaned)}); one-tap approvals are a choice, not a statement."
        )
    if callback is None:
        return tool_error(_UNAVAILABLE)
    return clarify_tool(
        [{"question": prompt.strip(), "choices": cleaned, "multi_select": False}],
        callback=callback,
    )


def check_create_options_requirements() -> bool:
    """No external requirements — same posture as clarify."""
    return True


CREATE_OPTIONS_SCHEMA = {
    "name": "muse.create_options",
    "description": (
        "Present quick one-tap options when proactive work needs the user's yes before it "
        "can finish — speaking for them to other people, signing them up for something, "
        "spending their money, or deleting/cancelling something of theirs. Put the "
        "recommended option FIRST (the UI marks it). 2-4 options; the user taps one and "
        "the answer returns as this tool's result — then act on it in the same turn. "
        "Do the hard work before calling: the options are the finish line, not the "
        "starting point. For open-ended questions or decisions with more than a yes/no "
        "shape, use clarify instead."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "prompt": {
                "type": "string",
                "description": "The approval question, in the user's words. One short sentence.",
            },
            "options": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": MIN_OPTIONS,
                "maxItems": MAX_OPTIONS,
                "description": (
                    "Tappable options, recommended first. Each entry is the exact action "
                    "label the user confirms (e.g. 'Send it', 'Not now')."
                ),
            },
        },
        "required": ["prompt", "options"],
    },
}


# --- Registry ---
registry.register(
    name="muse.create_options",
    toolset="clarify",
    schema=CREATE_OPTIONS_SCHEMA,
    handler=lambda args, **kw: create_options_tool(
        args.get("prompt"), args.get("options"), callback=kw.get("callback")
    ),
    check_fn=check_create_options_requirements,
    emoji="✅",
    self_checked_args=("prompt", "options"),
)
