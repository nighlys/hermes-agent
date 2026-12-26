"""Per-session busy mode for messaging sessions (``gateway.session_busy_mode``).

A dedicated-topic lane (e.g. a Telegram DM topic used strictly to forward
receipt photos) must be able to run ``/busy queue`` without flipping the
process-wide fallback every other chat inherits. These tests pin:

- ``/busy queue`` in a session with a live ``LiveSession`` sets only that
  session's override: no config write, ``runner._busy_input_mode`` and
  ``runner._busy_text_mode`` unchanged, other sessions unaffected.
- The busy resolvers (``_effective_busy_input_mode`` /
  ``_effective_busy_text_mode``) honour the override for that session key
  only, and fall back to the profile snapshot when there is none.
- ``/busy status`` in the scoped session reports the session's own mode.
- A live-less runner keeps the previous global behaviour (existing
  ``test_busy_command.py`` contract).
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import gateway.run as gateway_run
from gateway.config import Platform
from gateway.platforms.event import MessageEvent
from gateway.session import SessionSource
from gateway.session_busy_mode import (
    effective_busy_input_mode,
    effective_busy_text_mode,
    live_for_session_key,
    set_session_busy_mode,
)

TOPIC_KEY = "agent:main:telegram:dm:9025858108:receipts"
ROOT_KEY = "agent:main:telegram:dm:9025858108"


def _make_runner(busy_mode="interrupt"):
    runner = object.__new__(gateway_run.GatewayRunner)
    runner.session_store = None
    runner.config = None
    runner._busy_input_mode = busy_mode
    runner._busy_text_mode = "queue" if busy_mode == "queue" else "interrupt"
    return runner


def _make_event(text: str, chat_id: str = "9025858108") -> MessageEvent:
    source = SessionSource(
        platform=Platform.TELEGRAM,
        user_id=chat_id,
        chat_id=chat_id,
        user_name="tester",
        chat_type="dm",
    )
    return MessageEvent(text=text, source=source)


def _live(route: str, busy_input_mode=None):
    live = SimpleNamespace(route=route, source=None)
    if busy_input_mode is not None:
        live.busy_input_mode = busy_input_mode
    return live


def _wire_authority(runner, lives_by_sid, key_to_sid):
    """Give the runner a fake active authority resolving key -> sid -> live."""
    authority = SimpleNamespace(
        sessions=lives_by_sid,
        logical_owner=lambda sid: sid,
    )
    runner.session_authority = authority
    runner.session_store = SimpleNamespace(
        peek_session_id=lambda key: key_to_sid.get(key),
    )
    runner._session_key_for_source = lambda source: TOPIC_KEY
    return authority


class TestSessionBusyOverrideResolution:
    def test_live_resolved_via_authority_key(self):
        runner = _make_runner()
        live = _live(TOPIC_KEY, "queue")
        _wire_authority(runner, {"s1": live}, {TOPIC_KEY: "s1"})
        assert live_for_session_key(runner, TOPIC_KEY) is live
        assert (
            runner._effective_busy_input_mode(_make_event("x").source, TOPIC_KEY)
            == "queue"
        )
        assert (
            runner._effective_busy_text_mode(_make_event("x").source, TOPIC_KEY)
            == "queue"
        )

    def test_other_session_key_falls_back_to_snapshot(self):
        runner = _make_runner(busy_mode="interrupt")
        _wire_authority(runner, {"s1": _live(TOPIC_KEY, "queue")}, {TOPIC_KEY: "s1"})
        source = _make_event("x").source
        # Root DM session: no live, no override -> global interrupt.
        assert runner._effective_busy_input_mode(source, ROOT_KEY) == "interrupt"
        assert runner._effective_busy_text_mode(source, ROOT_KEY) == "interrupt"

    def test_no_live_no_override(self):
        runner = _make_runner(busy_mode="steer")
        source = _make_event("x").source
        assert runner._effective_busy_input_mode(source, TOPIC_KEY) == "steer"
        assert effective_busy_input_mode(runner, source, TOPIC_KEY) == "steer"
        assert effective_busy_text_mode(runner, source, TOPIC_KEY) == "interrupt"

    def test_invalid_override_value_ignored(self):
        runner = _make_runner(busy_mode="interrupt")
        _wire_authority(runner, {"s1": _live(TOPIC_KEY, "bogus")}, {TOPIC_KEY: "s1"})
        assert (
            runner._effective_busy_input_mode(_make_event("x").source, TOPIC_KEY)
            == "interrupt"
        )

    def test_route_scan_fallback_without_store_mapping(self):
        runner = _make_runner()
        live = _live(TOPIC_KEY, "queue")
        _wire_authority(
            runner, {"s1": live}, {}
        )  # peek misses; route scan must find it
        assert live_for_session_key(runner, TOPIC_KEY) is live


class TestBusyCommandSessionScoping:
    @pytest.mark.asyncio
    async def test_busy_queue_scopes_to_session_only(self, monkeypatch):
        runner = _make_runner(busy_mode="interrupt")
        live = _live(TOPIC_KEY)
        _wire_authority(runner, {"s1": live}, {TOPIC_KEY: "s1"})
        saves = []
        monkeypatch.setattr(
            "cli.save_config_value", lambda k, v: saves.append((k, v)) or True
        )
        event = _make_event("/busy queue")
        result = await runner._handle_busy_command(event)
        assert "queue" in str(result).lower()
        assert live.busy_input_mode == "queue"
        # Nothing global moved.
        assert saves == []
        assert runner._busy_input_mode == "interrupt"
        assert runner._busy_text_mode == "interrupt"

    @pytest.mark.asyncio
    async def test_busy_status_reports_session_override(self, monkeypatch):
        runner = _make_runner(busy_mode="interrupt")
        live = _live(TOPIC_KEY, "queue")
        _wire_authority(runner, {"s1": live}, {TOPIC_KEY: "s1"})
        result = await runner._handle_busy_command(_make_event("/busy status"))
        assert "queue" in str(result).lower()

    def test_set_session_busy_mode_requires_live(self):
        runner = _make_runner()
        source = _make_event("/busy queue").source
        assert set_session_busy_mode(runner, source, "queue", TOPIC_KEY) is False
        live = _live(TOPIC_KEY)
        _wire_authority(runner, {"s1": live}, {TOPIC_KEY: "s1"})
        assert set_session_busy_mode(runner, source, "queue", TOPIC_KEY) is True
        assert live.busy_input_mode == "queue"
        assert set_session_busy_mode(runner, source, "bogus", TOPIC_KEY) is False


class TestBusyPriorityPathHonoursOverride:
    """The override must drive the live busy fast-path, not just the resolver."""

    @pytest.mark.asyncio
    async def test_text_followup_queues_in_scoped_session(self, monkeypatch):
        monkeypatch.setenv("HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS", "0")
        runner = _make_runner(busy_mode="interrupt")
        runner._sessions = {}
        runner._running_agents = {}
        runner._draining = False
        runner._restart_requested = False
        runner.hooks = MagicMock()
        from unittest.mock import AsyncMock

        runner.hooks.emit = AsyncMock()
        live = _live(TOPIC_KEY, "queue")
        _wire_authority(runner, {"s1": live}, {TOPIC_KEY: "s1"})
        runner._session_key_for_source = lambda source: TOPIC_KEY

        event = _make_event("second photo follows")
        agent = MagicMock()
        agent._active_children = []
        agent._supports_active_turn_redirect = False
        runner._running_agents[TOPIC_KEY] = agent

        assert await runner._handle_message(event) is None
        agent.interrupt.assert_not_called()
        agent.steer.assert_not_called()
