"""The ``/busy`` slash command, extracted from ``slash_commands``.

Behaviour is unchanged except for one scoping rule: a messaging session
takes the mode session-scoped only (``gateway.session_busy_mode``) -- no
config write, no process-wide fallback flip -- so a dedicated-topic lane
(e.g. a receipt-forwarding Telegram DM topic) can queue follow-ups while
every other chat keeps interrupting. The choice is persisted on the
lane's routing entry (``SessionEntry.busy_input_mode``) before it is
published live, so it survives a gateway restart. A first-message
``/busy`` has no routing entry yet, so the handler materializes one from
the (topic-normalized) source first, exactly like ``/yolo`` -- without
that, the scoped write has no home and the command would silently fall
through to the global path. Local sessions and live-less runners (bare
test doubles) keep the previous global persist-then-mutate path.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from gateway.platforms.base import EphemeralReply
from gateway.platforms.event import MessageEvent
from agent.i18n import t

logger = logging.getLogger("gateway.run")

# /busy input modes -> (status-card behavior key, set-confirmation behavior key); text via t().
_BUSY_MODE_BEHAVIOR = {
    "queue": ("gateway.busy.behavior_queue_short", "gateway.busy.behavior_queue_long"),
    "steer": ("gateway.busy.behavior_steer_short", "gateway.busy.behavior_steer_long"),
    "interrupt": (
        "gateway.busy.behavior_interrupt_short",
        "gateway.busy.behavior_interrupt_long",
    ),
}


async def handle_busy_command(runner: Any, event: MessageEvent) -> str | EphemeralReply:
    """Handle /busy — control what happens when messaging while Hermes is working."""
    from gateway.session_setting_commands import local_live, session_busy_mode

    arg = event.get_command_args().strip().lower()
    live = local_live(runner, event.source)
    # Messaging lanes key their override by the topic-normalized source (Telegram
    # DM topic recovery), so a command-only first message lands under the same
    # key the next turn reads -- the /model /reasoning rule (#30479).
    source = event.source
    session_key = None
    if live is None:
        normalize = getattr(runner, "_normalize_source_for_session_key", None)
        if normalize is not None:
            try:
                source = await asyncio.to_thread(normalize, event.source)
            except Exception:
                logger.debug("busy: source normalization failed", exc_info=True)
                source = event.source
        key_for = getattr(runner, "_session_key_for_source", None)
        if key_for is not None:
            try:
                session_key = key_for(source)
            except Exception:
                logger.debug("busy: session key lookup failed", exc_info=True)
    if not arg or arg == "status":
        mode = (
            session_busy_mode(runner, live)
            if live is not None
            else runner._effective_busy_input_mode(source, session_key)
        )
        behavior = t(_BUSY_MODE_BEHAVIOR.get(mode, _BUSY_MODE_BEHAVIOR["interrupt"])[0])
        return EphemeralReply(t("gateway.busy.status", mode=mode, behavior=behavior))
    if arg not in _BUSY_MODE_BEHAVIOR:
        return EphemeralReply(t("gateway.busy.unknown_mode", arg=arg))

    # Messaging lane: session-scoped only (see module docstring). A first-message
    # /busy has no routing entry yet; materialize it (like /yolo) so the durable
    # write has a home -- otherwise set_session_busy_mode refuses and this would
    # silently fall through to the global path below.
    if live is None and getattr(runner, "session_store", None) is not None:
        from gateway.session_busy_mode import set_session_busy_mode

        store = runner.session_store
        if getattr(store, "get_session_busy_mode", None) is not None:
            # Only a store with the durable setter gets an entry materialized for it;
            # a bare double keeps the live-only contract below.
            try:
                await runner.async_session_store.get_or_create_session(source)
            except Exception:
                logger.debug("busy: routing entry materialization failed", exc_info=True)
        if set_session_busy_mode(runner, source, arg, session_key):
            return EphemeralReply(
                t("gateway.busy.set", mode=arg, behavior=t(_BUSY_MODE_BEHAVIOR[arg][1]))
            )

    # Persist before mutate (local sessions and live-less runners keep the global path)
    from cli import save_config_value

    if not save_config_value("display.busy_input_mode", arg):
        return EphemeralReply(t("gateway.busy.save_failed"))
    if live is not None:
        live.busy_input_mode = arg  # the frozen session does not re-read config.yaml
    profile_name = runner._busy_profile_name_for_source(event.source)
    if profile_name:
        from gateway.run import _load_gateway_config

        runner._snapshot_profile_busy_modes(profile_name, _load_gateway_config())
    else:
        runner._busy_input_mode = arg
        runner._busy_text_mode = (
            runner._load_busy_text_mode()
        )  # re-derive: input mode is the text source of truth

    adapter = runner._delivery_adapter_for(event.source)
    if adapter is not None:
        adapter._busy_text_mode = runner._effective_busy_text_mode(event.source)
    return EphemeralReply(
        t("gateway.busy.set", mode=arg, behavior=t(_BUSY_MODE_BEHAVIOR[arg][1]))
    )
