"""Quiet-conversation proactivity nudges (gateway/run_proactivity.py).

After a gateway conversation has gone quiet, the runtime looks back at it for
what can be carried forward and hands the result to the session as a
``[PROACTIVE HANDOFF]`` turn. Eligibility, the claim-once stamp, and the
event shape are pinned here.
"""

from datetime import datetime, timedelta, timezone, UTC
from types import SimpleNamespace

import pytest

from gateway.run_proactivity import (
    HANDOFF_MARKER,
    _HANDOFF_PROMPT_TEMPLATE,
    _eligible_entries,
    _stamp_nudged,
    format_handoff_event_text,
)


def _entry(key="agent:main:telegram:dm:1", *, updated_at=None, origin=True, suspended=False):
    entry = SimpleNamespace(
        session_key=key,
        session_id=f"sid-{key}",
        updated_at=updated_at or datetime.now(UTC),
        suspended=suspended,
        metadata={},
    )
    entry.origin = SimpleNamespace(platform=SimpleNamespace(value="telegram")) if origin else None
    return entry


class TestEligibleEntries:
    def test_requires_both_gates(self):
        quiet = _entry(updated_at=datetime.now(UTC) - timedelta(hours=5))
        assert _eligible_entries([quiet], enabled=False, quiet_enabled=True, quiet_after_minutes=120) == []
        assert _eligible_entries([quiet], enabled=True, quiet_enabled=False, quiet_after_minutes=120) == []
        assert _eligible_entries([quiet], enabled=True, quiet_enabled=True, quiet_after_minutes=120) == [quiet]

    def test_recent_activity_not_eligible(self):
        fresh = _entry(updated_at=datetime.now(UTC) - timedelta(minutes=10))
        assert _eligible_entries([fresh], enabled=True, quiet_enabled=True, quiet_after_minutes=120) == []

    def test_already_nudged_not_eligible(self):
        stale = _entry(updated_at=datetime.now(UTC) - timedelta(hours=5))
        stale.metadata["proactivity_nudged_at"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        assert _eligible_entries([stale], enabled=True, quiet_enabled=True, quiet_after_minutes=120) == []

    def test_suspended_and_originless_skipped(self):
        stale = datetime.now(UTC) - timedelta(hours=5)
        assert _eligible_entries(
            [_entry(updated_at=stale, suspended=True), _entry(updated_at=stale, origin=False)],
            enabled=True, quiet_enabled=True, quiet_after_minutes=120,
        ) == []


class TestStampNudged:
    def test_stamp_persists_and_blocks_re_nudge(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HERMES_HOME", str(tmp_path))
        store = _FakeStore()
        entry = _entry(updated_at=datetime.now(UTC) - timedelta(hours=5))
        store.entries[entry.session_key] = entry
        assert _stamp_nudged(store, entry) is True
        assert entry.metadata["proactivity_nudged_at"]
        assert _stamp_nudged(store, entry) is False


class _FakeStore:
    def __init__(self):
        self.entries = {}

    def set_session_metadata(self, session_key, key, value):
        entry = self.entries.get(session_key)
        if entry is None:
            return False
        entry.metadata[key] = value
        return True


class TestHandoffText:
    def test_carries_marker_and_prompt(self):
        text = format_handoff_event_text("sid-1")
        assert HANDOFF_MARKER in text
        assert "[PROACTIVE HANDOFF]" in text
        assert "sid-1" in text
        assert _HANDOFF_PROMPT_TEMPLATE
