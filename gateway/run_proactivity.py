"""Quiet-conversation proactivity nudges for GatewayRunner.

After a gateway conversation has gone quiet, the runtime looks back at it for
what can be carried forward and hands the result to that session as a
``[PROACTIVE HANDOFF]`` turn — the same shape scheduled proactive cron runs
deliver through (``cron/scheduler_prompt.py``). The receiving agent checks
the handoff against its current context and decides whether it goes out to
the user; answering ``[SILENT]`` makes the turn a no-op (the gateway's
intentional-silence lane already suppresses bare markers).

Gating is fail-closed in ``agent.proactivity.resolve_proactivity_settings``:
unless ``proactivity.enabled`` *and* ``quiet_nudge_enabled`` are literally
true, the watcher sleeps forever and never scans. Eligibility per session:
a routing entry with an origin, not suspended, quiet for at least
``quiet_after_minutes``, and not already nudged since its last activity —
the stamp lives in the entry's persisted metadata, so a nudge fires once
per quiet spell and survives restarts. Busy sessions are left alone (the
tick stays due until the user turn drains, like every other wakeup).

``_proactivity_housekeeping_tick`` also seeds the scheduled proactive cron
jobs (``cron.proactivity_jobs.ensure_proactive_jobs``); it runs from the
gateway housekeeping loop under each served profile's scope.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, UTC
from typing import Any

logger = logging.getLogger("gateway.run")

HANDOFF_MARKER = "[PROACTIVE HANDOFF]"
_HANDOFF_PROMPT_TEMPLATE = (
    f"{HANDOFF_MARKER} Proactive nudge: this conversation (session {{session_id}}) "
    "has gone quiet. Look back at it for what you can carry forward — an open "
    "loop to close, a promise you made, something the user would want done, a "
    "connection they have not put together yet. Do the hard work yourself "
    "(computer, browser, tools, connected services) and prepare the thing "
    "itself, ready so only the user's yes is missing; bring approvals that "
    "need a yes as muse.create_options. Check against your current context: "
    "the user may have handled something elsewhere or offline, and a missing "
    "record does not by itself mean work remains undone. If there is "
    "genuinely nothing worth carrying forward, answer with exactly "
    "[SILENT] and nothing more."
)
_NUDGE_METADATA_KEY = "proactivity_nudged_at"


def format_handoff_event_text(session_id: str) -> str:
    """The injected handoff turn text for one quiet session."""
    return _HANDOFF_PROMPT_TEMPLATE.format(session_id=session_id)


def _eligible_entries(entries, *, enabled: bool, quiet_enabled: bool, quiet_after_minutes: int, now=None):
    """Routing entries due for a quiet nudge, newest-quiet first.

    Both gates must be on. An entry is due when it has an origin (there is a
    chat to answer in), is not suspended, has been quiet for at least
    ``quiet_after_minutes``, and was not already nudged at or after its last
    activity (one nudge per quiet spell).
    """
    if not (enabled and quiet_enabled):
        return []
    cutoff = (now or datetime.now(UTC)).timestamp() - quiet_after_minutes * 60
    due = []
    for entry in entries or []:
        if getattr(entry, "origin", None) is None or getattr(entry, "suspended", False):
            continue
        updated = getattr(entry, "updated_at", None)
        if updated is None:
            continue
        try:
            updated_ts = updated.timestamp()
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
        if updated_ts > cutoff:
            continue
        nudged_at = (getattr(entry, "metadata", None) or {}).get(_NUDGE_METADATA_KEY)
        if nudged_at:
            try:
                if datetime.fromisoformat(str(nudged_at)).timestamp() >= updated_ts:
                    continue
            except (TypeError, ValueError):
                pass  # malformed stamp: treat as not nudged
        due.append(entry)
    due.sort(key=lambda e: e.updated_at.timestamp())
    return due


def _stamp_nudged(store: Any, entry: Any) -> bool:
    """Claim this quiet spell's nudge; True only when this call claimed it.

    Check-then-set against the entry's persisted metadata (the store's
    ``set_session_metadata`` persists without advancing ``updated_at``, so
    the entry stays quiet while the nudge is spent). A second call for the
    same quiet spell — a racing scan or a retry — finds the stamp and backs
    off instead of firing twice.
    """
    if store is None:
        return False
    nudged_at = (getattr(entry, "metadata", None) or {}).get(_NUDGE_METADATA_KEY)
    updated = getattr(entry, "updated_at", None)
    if nudged_at and updated is not None:
        try:
            if datetime.fromisoformat(str(nudged_at)).timestamp() >= updated.timestamp():
                return False
        except (TypeError, ValueError):
            pass  # malformed stamp: treat as not nudged
    stamp = datetime.now(UTC).isoformat()
    try:
        claimed = bool(store.set_session_metadata(entry.session_key, _NUDGE_METADATA_KEY, stamp))
    except Exception as exc:  # health: allow BLE001 -- a failed stamp must never crash the scan; the nudge just stays unclaimed
        logger.debug("proactivity nudge: stamp failed for %s: %s", entry.session_key, exc)
        return False
    if claimed:
        metadata = getattr(entry, "metadata", None)
        if isinstance(metadata, dict):
            metadata[_NUDGE_METADATA_KEY] = stamp
    return claimed


class GatewayProactivityMixin:
    """Quiet-conversation nudge watcher + proactive seeding tick for GatewayRunner."""

    async def _proactivity_watcher(self, interval: float = 60.0) -> None:
        """Poll quiet gateway sessions and inject one handoff turn per quiet spell."""
        await asyncio.sleep(10)  # let platforms connect before injecting turns
        while self._running:
            try:
                from agent.proactivity import resolve_proactivity_settings
                from hermes_cli.config import load_config_readonly

                settings = resolve_proactivity_settings(
                    await asyncio.to_thread(load_config_readonly))
                if settings.enabled and settings.quiet_nudge_enabled:
                    await self._proactivity_scan(settings)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # health: allow BLE001 -- a watcher tick must never kill the poll loop
                logger.debug("proactivity watcher tick error: %s", exc)
            await asyncio.sleep(interval)

    async def _proactivity_scan(self, settings) -> None:
        """One pass over the launch profile's routing entries."""
        store = getattr(self, "session_store", None)
        if store is None:
            return
        try:
            entries = store.list_sessions()
        except Exception as exc:  # health: allow BLE001 -- a failed listing only skips this tick; the next scan retries
            logger.debug("proactivity scan: list_sessions failed: %s", exc)
            return
        due = _eligible_entries(
            entries,
            enabled=settings.enabled,
            quiet_enabled=settings.quiet_nudge_enabled,
            quiet_after_minutes=settings.quiet_after_minutes,
        )
        for entry in due:
            await self._proactivity_fire_one(entry)

    async def _proactivity_fire_one(self, entry: Any) -> None:
        """Inject the handoff turn for one quiet session, after claiming it."""
        from agent.estop import check_paused

        # Internal turns bypass the inbound estop gate; never fire while paused.
        if check_paused("proactivity", logger):
            return
        session_key = getattr(entry, "session_key", "")
        if self._is_session_running(session_key):
            return  # user work in flight: leave the nudge due for a later scan
        source = self._restored_source(entry)
        if source is None:
            return
        adapter = self._delivery_adapter_for(source)
        if adapter is None:
            return
        if not (getattr(adapter, "_message_handler", None) or _is_local_adapter(adapter)):
            return
        session_id = getattr(entry, "session_id", "")
        # Claim before dispatch: the stamp is the once-per-quiet-spell guard,
        # and set_session_metadata deliberately does not advance updated_at,
        # so the entry stays quiet while the nudge is spent.
        store = getattr(self, "session_store", None)
        if not _stamp_nudged(store, entry):
            return
        self._prime_revived_route(adapter, source)
        event = self._synthetic_prompt_event(
            source, format_handoff_event_text(session_id), internal=True,
        )
        event.metadata = {**(getattr(event, "metadata", None) or {}),
                          "gateway_session_key": session_key,
                          "proactivity_handoff": True}
        event._proactivity_session_id = session_id
        logger.info(
            "proactivity: injecting quiet-conversation handoff for session %s (%s)",
            session_id, session_key,
        )
        try:
            await adapter.handle_message(event)
        except Exception as exc:  # health: allow BLE001 -- injection failure is logged; the stamp already claimed this spell
            logger.warning("proactivity handoff injection failed for %s: %s", session_id, exc)


def _is_local_adapter(adapter: Any) -> bool:
    from gateway.session_local import LocalSessionAdapter

    return isinstance(adapter, LocalSessionAdapter)


def _proactivity_housekeeping_tick() -> None:
    """Seed/remove the scheduled proactive cron jobs for the scoped profile.

    Runs from the gateway housekeeping loop (profile-scoped, so each served
    profile seeds its own jobs). Fail-closed and cheap when disabled:
    ``ensure_proactive_jobs`` creates nothing and removes stale seeded jobs
    once, then every later tick is a no-op scan.
    """
    try:
        from cron.proactivity_jobs import ensure_proactive_jobs
        from hermes_cli.config import load_config_readonly

        ensure_proactive_jobs(load_config_readonly())
    except Exception as exc:  # health: allow BLE001 -- housekeeping chores are best-effort; a failed seeding tick retries next tick
        logger.debug("proactivity housekeeping tick failed: %s", exc)
