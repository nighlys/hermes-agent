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
- The choice persists on the routing entry (``SessionEntry.busy_input_mode``):
  a fresh store + fresh live session after a simulated restart still
  resolves the topic's queue (and only the topic's), the global snapshot is
  untouched, and a reset clears it.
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
    async def test_busy_queue_session_flag_scopes_to_session_only(self, monkeypatch):
        runner = _make_runner(busy_mode="interrupt")
        live = _live(TOPIC_KEY)
        _wire_authority(runner, {"s1": live}, {TOPIC_KEY: "s1"})
        saves = []
        monkeypatch.setattr(
            "cli.save_config_value", lambda k, v: saves.append((k, v)) or True
        )
        event = _make_event("/busy queue --session")
        result = await runner._handle_busy_command(event)
        assert "queue" in str(result).lower()
        assert live.busy_input_mode == "queue"
        # Nothing global moved.
        assert saves == []
        assert runner._busy_input_mode == "interrupt"
        assert runner._busy_text_mode == "interrupt"

    @pytest.mark.asyncio
    async def test_plain_busy_queue_is_global_even_with_live_session(
        self, monkeypatch
    ):
        """Plain /busy = the original global behaviour, live session or not."""
        import gateway.run as gateway_run

        runner = _make_runner(busy_mode="interrupt")
        runner._busy_text_mode = "interrupt"
        live = _live(TOPIC_KEY)
        _wire_authority(runner, {"s1": live}, {TOPIC_KEY: "s1"})
        saves = []
        monkeypatch.setattr(
            "cli.save_config_value", lambda k, v: saves.append((k, v)) or True
        )
        monkeypatch.setattr(
            gateway_run,
            "_load_gateway_config",
            lambda: {"display": {"busy_input_mode": "queue"}},
        )
        monkeypatch.delenv("HERMES_GATEWAY_BUSY_TEXT_MODE", raising=False)
        monkeypatch.delenv("HERMES_GATEWAY_BUSY_INPUT_MODE", raising=False)
        result = await runner._handle_busy_command(_make_event("/busy queue"))
        assert "queue" in str(result).lower()
        assert saves == [("display.busy_input_mode", "queue")]
        assert runner._busy_input_mode == "queue"
        assert runner._busy_text_mode == "queue"
        # The session override was NOT set: the global path owns this change.
        assert getattr(live, "busy_input_mode", None) is None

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

    @pytest.mark.asyncio
    async def test_busy_session_flag_on_local_session_is_live_only(self, monkeypatch):
        """Local lane + --session: live value only, never the global config."""
        from gateway.session import SessionSource as _Source

        runner = _make_runner(busy_mode="interrupt")
        source = _Source(
            platform=Platform.LOCAL, user_id="u1", chat_id="local-x", chat_type="dm"
        )
        live = SimpleNamespace(route="agent:main:local:dm:local-x", source=source)
        runner.session_authority = SimpleNamespace(sessions={"local-x": live})
        saves = []
        monkeypatch.setattr(
            "cli.save_config_value", lambda k, v: saves.append((k, v)) or True
        )
        event = MessageEvent(text="/busy queue --session", source=source)
        result = await runner._handle_busy_command(event)
        assert "queue" in str(result).lower()
        assert live.busy_input_mode == "queue"
        assert saves == []
        assert runner._busy_input_mode == "interrupt"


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


def _store_factory(tmp_path, monkeypatch):
    """SessionStores over a shared dir, without SQLite (JSONL routing index)."""

    def _raise(*args, **kwargs):
        raise RuntimeError("SQLite disabled in test")

    import persistence_assembly

    monkeypatch.setattr(persistence_assembly, "open_persistence", _raise)

    def _make():
        from gateway.config import GatewayConfig
        from gateway.session import SessionStore

        store = SessionStore(sessions_dir=tmp_path, config=GatewayConfig())
        assert store.persistence is None
        return store

    return _make


def _topic_source(thread_id="4242"):
    source = _make_event("x").source
    source.thread_id = thread_id
    return source


class TestBusyModePersistence:
    """The persisted copy must survive a simulated gateway restart."""

    def test_persisted_busy_mode_survives_restart(self, tmp_path, monkeypatch):
        from gateway.session import SessionEntry

        make = _store_factory(tmp_path, monkeypatch)
        store = make()
        entry = store.get_or_create_session(_topic_source())
        key = entry.session_key
        assert store.set_session_busy_mode(key, "queue") is True
        assert store.get_session_busy_mode(key) == "queue"

        # Simulated restart: brand-new store over the same dir.
        store2 = make()
        assert store2.get_session_busy_mode(key) == "queue"
        # The routing entry itself carries it verbatim through to_dict/from_dict.
        data = store2.lookup_by_session_key(key).to_dict()
        assert data["busy_input_mode"] == "queue"
        assert SessionEntry.from_dict(data).busy_input_mode == "queue"
        # Invalid stored values never revive as a mode.
        data["busy_input_mode"] = "bogus"
        assert SessionEntry.from_dict(data).busy_input_mode is None

    def test_persisted_override_resolves_without_live_session(
        self, tmp_path, monkeypatch
    ):
        make = _store_factory(tmp_path, monkeypatch)
        store = make()
        entry = store.get_or_create_session(_topic_source())
        key = entry.session_key
        assert store.set_session_busy_mode(key, "queue") is True

        # Fresh runner + fresh store, and NO live session for the lane: the
        # first busy decision after a restart must still see queue, from the
        # persisted copy alone. The root lane (no entry) keeps the snapshot.
        runner = _make_runner(busy_mode="interrupt")
        runner.session_store = make()
        runner.session_authority = SimpleNamespace(
            sessions={}, logical_owner=lambda sid: sid
        )
        source = _topic_source()
        assert runner._effective_busy_input_mode(source, key) == "queue"
        assert runner._effective_busy_text_mode(source, key) == "queue"
        assert runner._effective_busy_input_mode(source, ROOT_KEY) == "interrupt"
        assert runner._busy_input_mode == "interrupt"

    def test_busy_command_persists_then_publishes_live(self, tmp_path, monkeypatch):
        import asyncio

        make = _store_factory(tmp_path, monkeypatch)
        store = make()
        entry = store.get_or_create_session(_topic_source())
        key = entry.session_key
        live = _live(key)
        runner = _make_runner(busy_mode="interrupt")
        runner.session_store = store
        runner.session_authority = SimpleNamespace(
            sessions={entry.session_id: live}, logical_owner=lambda sid: sid
        )
        runner.session_store.peek_session_id = lambda k: {key: entry.session_id}.get(k)
        runner._session_key_for_source = lambda source: key

        async def run():
            result = await runner._handle_busy_command(
                _make_event("/busy queue --session")
            )
            assert "queue" in str(result).lower()
            assert live.busy_input_mode == "queue"
            # Durable copy written, global untouched.
            assert store.get_session_busy_mode(key) == "queue"
            assert runner._busy_input_mode == "interrupt"
            assert runner._busy_text_mode == "interrupt"
            # Persisted copy survives a fresh store (the restart), and a live-less
            # fresh runner resolves it for the topic key only.
            fresh = _make_runner(busy_mode="interrupt")
            fresh.session_store = make()
            fresh.session_authority = SimpleNamespace(
                sessions={}, logical_owner=lambda sid: sid
            )
            assert fresh._effective_busy_input_mode(_topic_source(), key) == "queue"
            assert (
                fresh._effective_busy_input_mode(_topic_source(), ROOT_KEY)
                == "interrupt"
            )

        asyncio.run(run())

    def test_reset_clears_persisted_busy_mode(self, tmp_path, monkeypatch):
        make = _store_factory(tmp_path, monkeypatch)
        store = make()
        entry = store.get_or_create_session(_topic_source())
        key = entry.session_key
        assert store.set_session_busy_mode(key, "queue") is True
        store.reset_session(key)
        assert store.get_session_busy_mode(key) is None
        assert make().get_session_busy_mode(key) is None

    def test_set_busy_mode_without_entry_is_false_and_clearable(
        self, tmp_path, monkeypatch
    ):
        make = _store_factory(tmp_path, monkeypatch)
        store = make()
        assert store.set_session_busy_mode(TOPIC_KEY, "queue") is False
        entry = store.get_or_create_session(_topic_source())
        key = entry.session_key
        assert store.set_session_busy_mode(key, "queue") is True
        # Re-setting the same mode is a no-op False, but still readable back.
        assert store.set_session_busy_mode(key, "queue") is False
        assert store.get_session_busy_mode(key) == "queue"
        assert store.set_session_busy_mode(key, None) is True
        assert store.get_session_busy_mode(key) is None
        # An invalid mode clears rather than persisting garbage.
        assert store.set_session_busy_mode(key, "queue") is True
        store.set_session_busy_mode(key, "bogus")
        assert store.get_session_busy_mode(key) is None

    def test_first_message_busy_command_materializes_entry(self, tmp_path, monkeypatch):
        """A command-only first /busy --session (no entry, no live) must still scope.

        Regression: without materialization the scoped write refused (no routing
        entry) and the handler silently flipped the GLOBAL busy mode -- every
        chat queued, not just the topic. The handler must create the entry from
        the normalized source first (the /yolo pattern) and never write config.
        """
        import asyncio

        make = _store_factory(tmp_path, monkeypatch)
        store = make()  # NOTE: no get_or_create_session call -- no entry yet.
        runner = _make_runner(busy_mode="interrupt")
        runner.session_store = store
        runner.session_authority = SimpleNamespace(
            sessions={}, logical_owner=lambda sid: sid
        )
        runner._session_key_for_source = (
            lambda source: store._generate_session_key(source)
        )
        saves = []
        monkeypatch.setattr(
            "cli.save_config_value", lambda k, v: saves.append((k, v)) or True
        )

        async def run():
            source = _topic_source()
            event = _make_event("/busy queue --session")
            event.source = source
            result = await runner._handle_busy_command(event)
            assert "queue" in str(result).lower()
            key = runner._session_key_for_source(source)
            # Entry materialized, preference persisted, global untouched.
            assert store.lookup_by_session_key(key) is not None
            assert store.get_session_busy_mode(key) == "queue"
            assert saves == []
            assert runner._busy_input_mode == "interrupt"
            assert runner._busy_text_mode == "interrupt"
            # And it resolves for the topic key only, from a fresh store.
            fresh = _make_runner(busy_mode="interrupt")
            fresh.session_store = make()
            fresh.session_authority = SimpleNamespace(
                sessions={}, logical_owner=lambda sid: sid
            )
            assert fresh._effective_busy_input_mode(source, key) == "queue"
            assert fresh._effective_busy_input_mode(source, ROOT_KEY) == "interrupt"

        asyncio.run(run())
