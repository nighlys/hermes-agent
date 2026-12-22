"""Tests for tools/create_options_tool.py — muse.create_options quick approvals.

The tool is the approval surface for proactive work that needs the user's yes
(speaking for them, signing up, spending, deleting): the agent does the hard
work first, then presents one-tap options via the clarify callback bridge.
"""

import json

from tools.create_options_tool import create_options_tool


def _ask(callback, prompt, options):
    return json.loads(create_options_tool(prompt, options, callback=callback))


def _reply(value, outcome="submitted"):
    return {"answers": {"q0": value}, "outcome": outcome}


class TestCreateOptionsBasics:
    def test_no_callback_returns_error(self):
        result = json.loads(create_options_tool("Approve?", ["Yes"]))
        assert "error" in result
        assert "responses" not in result

    def test_one_tap_pick_returns_user_response(self):
        def mock_callback(questions):
            assert questions[0]["question"] == "Send this email?"
            assert questions[0]["choices"] == ["Send it (Recommended)", "Not now"]
            return _reply("Send it")

        result = _ask(mock_callback, "Send this email?", ["Send it", "Not now"])
        response = result["responses"][0]
        assert response["status"] == "answered"
        assert response["user_response"] == "Send it"
        assert result["outcome"] == "submitted"

    def test_callbacks_receive_single_question_form(self):
        seen = []

        def mock_callback(questions):
            seen.append(questions)
            return _reply("Yes")

        _ask(mock_callback, "Pay $12?", ["Yes", "No"])
        assert len(seen) == 1
        assert len(seen[0]) == 1
        assert seen[0][0]["multi_select"] is False


class TestCreateOptionsValidation:
    def test_empty_options_rejected(self):
        result = json.loads(create_options_tool("Approve?", [], callback=lambda q: _reply("x")))
        assert "error" in result

    def test_blank_prompt_rejected(self):
        result = json.loads(create_options_tool("  ", ["Yes"], callback=lambda q: _reply("x")))
        assert "error" in result

    def test_non_string_options_rejected(self):
        result = json.loads(create_options_tool("Approve?", [1, 2], callback=lambda q: _reply("x")))
        assert "error" in result

    def test_options_trimmed_to_four(self):
        seen = []

        def mock_callback(questions):
            seen.extend(questions[0]["choices_offered"] or [])
            return _reply("a")

        _ask(mock_callback, "Pick", ["a", "b", "c", "d", "e", "f"])
        assert seen == ["a", "b", "c", "d"]


class TestCreateOptionsRegistered:
    def test_tool_registered_in_core(self):
        from tools.registry import registry

        entry = registry.get_entry("muse.create_options")
        assert entry is not None
        assert entry.toolset == "clarify"

    def test_tool_in_core_toolset(self):
        from tools.toolsets import TOOLSETS

        assert "muse.create_options" in TOOLSETS["clarify"]["tools"]
