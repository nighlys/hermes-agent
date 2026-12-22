"""Proactivity prompt guidance: injected into the stable tier only when
``proactivity.enabled`` resolves true at agent init (mirrors the
tool-use-enforcement / execution-guidance gates in ``agent.system_prompt``).
"""

from types import SimpleNamespace
from unittest.mock import patch

from agent.prompt_builder import PROACTIVITY_GUIDANCE
from agent.system_prompt import build_system_prompt_parts


def _stable_prompt(**overrides):
    base = dict(
        load_soul_identity=False,
        skip_context_files=False,
        valid_tool_names=["terminal"],
        _task_completion_guidance=False,
        _tool_use_enforcement=False,
        _environment_probe=False,
        _kanban_worker_guidance="",
        _memory_store=None,
        _memory_manager=None,
        model="",
        provider="",
        platform="",
        pass_session_id=False,
        session_id="",
        _emit_status=lambda *_args, **_kwargs: None,
        _proactivity_enabled=False,
    )
    base.update(overrides)
    agent = SimpleNamespace(**base)
    with (
        patch("agent.prompt_builder.load_soul_md", return_value=""),
        patch("agent.prompt_builder.build_environment_hints", return_value=""),
        patch("agent.prompt_builder.build_context_files_prompt", return_value=""),
    ):
        return build_system_prompt_parts(agent)["stable"]


def test_guidance_present_when_enabled():
    assert PROACTIVITY_GUIDANCE in _stable_prompt(_proactivity_enabled=True)


def test_guidance_absent_when_disabled():
    assert PROACTIVITY_GUIDANCE not in _stable_prompt(_proactivity_enabled=False)


def test_guidance_absent_when_flag_missing():
    agent_kwargs = dict(_proactivity_enabled=True)
    # Build without the flag attribute at all (legacy stub agents).
    base = {
        "load_soul_identity": False,
        "skip_context_files": False,
        "valid_tool_names": ["terminal"],
        "_task_completion_guidance": False,
        "_tool_use_enforcement": False,
        "_environment_probe": False,
        "_kanban_worker_guidance": "",
        "_memory_store": None,
        "_memory_manager": None,
        "model": "",
        "provider": "",
        "platform": "",
        "pass_session_id": False,
        "session_id": "",
        "_emit_status": lambda *_a, **_k: None,
    }
    agent = SimpleNamespace(**base)
    with (
        patch("agent.prompt_builder.load_soul_md", return_value=""),
        patch("agent.prompt_builder.build_environment_hints", return_value=""),
        patch("agent.prompt_builder.build_context_files_prompt", return_value=""),
    ):
        stable = build_system_prompt_parts(agent)["stable"]
    assert PROACTIVITY_GUIDANCE not in stable
    del agent_kwargs


def test_guidance_text_covers_the_contract():
    assert "[PROACTIVE HANDOFF]" in PROACTIVITY_GUIDANCE
    assert "proactivity.settings" in PROACTIVITY_GUIDANCE
    assert "muse.create_options" in PROACTIVITY_GUIDANCE
