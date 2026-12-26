"""Per-session busy-input overrides for messaging sessions.

``display.busy_input_mode`` (and its per-profile multiplex snapshot) is a
process/profile-wide default: every messaging session on a profile shares
it. A chat that is really a dedicated lane -- a Telegram DM topic used
strictly to forward receipts, say -- needs the opposite: its follow-ups
queue behind the running turn while every other session keeps
interrupting.

The local-session machinery already carries such an override:
``LiveSession.busy_input_mode``, set by ``/busy`` on a local session and by
the ``config.set busy`` control verb (``session_busy_controls``), read back
by ``session_busy_mode``. The messaging busy paths never consulted it --
they resolve the mode from the profile snapshot alone
(``_effective_busy_input_mode(source)``), and messaging ``/busy`` persisted
the choice globally instead of scoping it to the session.

This module closes that gap without touching the global default:

- :func:`session_busy_override` reads the override off the messaging
  session's ``LiveSession`` (resolved from its session key through the
  active authority, falling back to a route scan across authorities).
  With no live override it falls back to the persisted routing-entry
  copy (``SessionEntry.busy_input_mode``), so a lane survives a gateway
  restart and takes effect on the first busy decision after boot, before
  the session is even mounted. :func:`set_session_busy_mode` writes the
  durable copy first (persist-before-publish, like ``/model`` and
  ``/yolo``), then the live one; a persistence failure refuses the change
  instead of silently keeping an ephemeral one.
- :func:`effective_busy_input_mode` / :func:`effective_busy_text_mode`
  layer the override over the profile snapshot; with no override they
  return exactly what the snapshot resolves today.

The durable copy is keyed by the lane's routing key (``SessionEntry``),
not by physical session id: a gateway restart keeps the same entry, a
``/new``/reset publishes a fresh entry without the preference (the lane
returns to the profile default until ``/busy`` is run again), and a
compression rotation keeps the same entry. Clearing is ``/busy
interrupt`` or ``/busy steer`` -- any explicit mode is the preference, so
there is no separate unset verb.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

BUSY_MODES = ("interrupt", "steer", "queue")


def live_for_session_key(runner: Any, session_key: Optional[str]) -> Any:
    """The ``LiveSession`` owning *session_key*, else None.

    The active authority answers first (the ingress paths run inside its
    profile scope); the route scan over every authority covers a
    multiplexed secondary whose turn this scope is not currently serving.
    Any lookup failure reads as "no override", never as an error.
    """
    if not session_key:
        return None
    try:
        from gateway.session_authorities import active_authority, all_authorities

        authority = active_authority(runner)
        if authority is not None:
            sid = authority.logical_owner(
                runner.session_store.peek_session_id(session_key)
            )
            if sid and (live := authority.sessions.get(sid)) is not None:
                return live
        for authority in all_authorities(runner):
            for live in list(getattr(authority, "sessions", {}).values()):
                if getattr(live, "route", None) == session_key:
                    return live
    except Exception:
        logger.debug("busy override: session lookup failed", exc_info=True)
    return None


def _valid(value: Any) -> Optional[str]:
    return value if value in BUSY_MODES else None


def _persisted_busy_override(runner: Any, session_key: str) -> Optional[str]:
    """The persisted routing-entry preference for *session_key*, else None.

    Read through the store's own getter where it has one (the real
    ``SessionStore``), else off a looked-up entry's field (test doubles and
    older stores). Any failure reads as "no preference": the busy decision
    must never fail because a preference lookup did.
    """
    store = getattr(runner, "session_store", None)
    if store is None or not session_key:
        return None
    try:
        getter = getattr(store, "get_session_busy_mode", None)
        if getter is not None:
            return _valid(getter(session_key))
        lookup = getattr(store, "lookup_by_session_key", None)
        if lookup is not None:
            entry = lookup(session_key)
            return _valid(getattr(entry, "busy_input_mode", None))
    except Exception:
        logger.debug("busy override: persisted lookup failed", exc_info=True)
    return None


def session_busy_override(
    runner: Any, source: Any, session_key: Optional[str] = None
) -> Optional[str]:
    """The session-scoped ``busy_input_mode`` for *source*'s session, else None.

    The live ``LiveSession`` value wins (it is what a just-run ``/busy``
    set); with no live session -- e.g. the first busy decision after a
    restart, before this lane's turn mounts it -- the persisted
    routing-entry copy answers instead.
    """
    if session_key is None:
        key_for = getattr(runner, "_session_key_for_source", None)
        if key_for is None:
            return None
        try:
            session_key = key_for(source)
        except Exception:
            logger.debug("busy override: session key lookup failed", exc_info=True)
            return None
    live = live_for_session_key(runner, session_key)
    override = (
        _valid(getattr(live, "busy_input_mode", None)) if live is not None else None
    )
    return (
        override
        if override is not None
        else _persisted_busy_override(runner, session_key)
    )


def effective_busy_input_mode(
    runner: Any, source: Any, session_key: Optional[str] = None
) -> str:
    """Busy input mode for *source*: its session override, else the profile snapshot.

    The fallback reads the snapshot primitive (``_effective_busy_mode``)
    directly: the public ``runner._effective_busy_input_mode`` delegates
    back into this module, so calling it here would recurse.
    """
    override = session_busy_override(runner, source, session_key)
    if override is not None:
        return override
    return runner._effective_busy_mode(source, "_busy_input_mode")


def effective_busy_text_mode(
    runner: Any, source: Any, session_key: Optional[str] = None
) -> str:
    """Busy TEXT mode for *source*, derived from the same session override.

    With an override the text mode follows it (``queue`` only when the
    override queues; a steering session folds text into the run, an
    interrupting one redirects it). Without one, the profile snapshot's
    text mode is returned unchanged, preserving a legacy explicit
    ``busy_text_mode: queue`` setup.
    """
    override = session_busy_override(runner, source, session_key)
    if override is not None:
        return "queue" if override == "queue" else "interrupt"
    return runner._effective_busy_mode(source, "_busy_text_mode")


def set_session_busy_mode(
    runner: Any, source: Any, mode: str, session_key: Optional[str] = None
) -> bool:
    """Persist *mode* for *source*'s lane, then publish it on its live session.

    Session-scoped only: no config write, no process-wide fallback change.
    The durable routing-entry copy is written first (persist-before-publish,
    as ``/model``/``/yolo``); if it cannot be written the change is refused
    (False) rather than kept as a silently ephemeral in-memory value, so
    callers fall back to their previous global behaviour. A store without
    the setter (a bare test double) skips the durable write and publishes
    live-only, which is exactly the pre-durability contract those doubles
    were written against. False also when there is no live session and no
    persisted entry to write.
    """
    if mode not in BUSY_MODES:
        return False
    if session_key is None:
        key_for = getattr(runner, "_session_key_for_source", None)
        if key_for is None:
            return False
        try:
            session_key = key_for(source)
        except Exception:
            logger.debug("busy override: session key lookup failed", exc_info=True)
            return False
    store = getattr(runner, "session_store", None)
    setter = (
        getattr(store, "set_session_busy_mode", None) if store is not None else None
    )
    persisted = None
    if setter is not None:
        try:
            persisted = setter(session_key, mode)
        except Exception:
            logger.warning(
                "busy override: failed to persist session busy mode", exc_info=True
            )
            return False
        if not persisted:
            # False means either "no routing entry to write" or "already that mode"
            # (a no-op save). Only the read-back tells them apart; a stub setter that
            # answers None lands here too.
            persisted = _persisted_busy_override(runner, session_key) == mode
    live = live_for_session_key(runner, session_key)
    if live is not None:
        live.busy_input_mode = mode
        return True
    # No live session mounts this lane right now: the persisted copy alone is a
    # durable, honest success (the next busy decision reads it). Without a
    # store setter there is nowhere durable to record it.
    return bool(persisted)
