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
- :func:`effective_busy_input_mode` / :func:`effective_busy_text_mode`
  layer the override over the profile snapshot; with no override they
  return exactly what the snapshot resolves today.

The override is in-memory only: it lives and dies with the ``LiveSession``
(a gateway restart, or the session retiring, drops it back to the profile
default). Persisting it durably would need a session-mutation record like
``/reasoning``'s; a lane like the receipt topic simply re-runs ``/busy
queue`` once after a restart, and ``/busy status`` here reports the
session's own mode either way.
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


def session_busy_override(
    runner: Any, source: Any, session_key: Optional[str] = None
) -> Optional[str]:
    """The session-scoped ``busy_input_mode`` for *source*'s session, else None."""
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
    return _valid(getattr(live, "busy_input_mode", None)) if live is not None else None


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
    """Set *mode* on *source*'s messaging ``LiveSession``; False when there is none.

    Session-scoped only: no config write, no process-wide fallback change.
    Callers fall back to their previous global behaviour on False.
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
    live = live_for_session_key(runner, session_key)
    if live is None:
        return False
    live.busy_input_mode = mode
    return True
