"""The ``/busy`` slash command, extracted from ``slash_commands``.

Plain ``/busy <mode>`` keeps its original global behaviour on every
surface (config persist, process fallback, live local session). The
per-session variant is the explicit ``/busy <mode> --session`` hook --
the ``/model`` flag convention -- for lanes that must differ from the
global default (e.g. a receipt-forwarding Telegram DM topic queuing
while every other chat interrupts). Session-scoped here means
``gateway.session_busy_mode``: no config write, no process-wide fallback
flip; the choice is persisted on the lane's routing entry
(``SessionEntry.busy_input_mode``) before it is published live, so it
survives a gateway restart. A first-message ``/busy --session`` has no
routing entry yet, so the handler materializes one from the
(topic-normalized) source first, exactly like ``/yolo``. Local sessions
take the mode live-only. Live-less runners (bare test doubles) keep the
previous global path.
"""

from __future__ import annotations

import asyncio
import logging
import re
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
    """Handle /busy — control what happens when messaging while Hermes is working.

    Plain ``/busy <mode>`` is global (the original behaviour, every
    surface). ``/busy <mode> --session`` is the per-session hook: only
    this lane takes the mode (``gateway.session_busy_mode``).
    """
    from gateway.session_setting_commands import local_live, session_busy_mode

    # Telegram/iOS auto-convert ``--`` to an em/en dash -- normalize before the
    # flag keyword, exactly as /model's flag parser does.
    raw = re.sub(r"[\u2012\u2013\u2014\u2015](session)", r"--\1", event.get_command_args())
    tokens = raw.strip().lower().split()
    session_scoped = "--session" in tokens
    arg = " ".join(tok for tok in tokens if tok != "--session").strip()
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

    # Per-session hook (--session): only this lane takes the mode. A local
    # session takes it live-only; a messaging lane persists-then-publishes
    # (materializing its routing entry first, like /yolo, so a command-only
    # first message has a durable home instead of falling through global).
    if session_scoped:
        if live is not None:
            live.busy_input_mode = arg
            return EphemeralReply(
                t("gateway.busy.set", mode=arg, behavior=t(_BUSY_MODE_BEHAVIOR[arg][1]))
            )
        if getattr(runner, "session_store", None) is not None:
            from gateway.session_busy_mode import set_session_busy_mode

            store = runner.session_store
            if getattr(store, "get_session_busy_mode", None) is not None:
                try:
                    await runner.async_session_store.get_or_create_session(source)
                except Exception:
                    logger.debug("busy: routing entry materialization failed", exc_info=True)
            if set_session_busy_mode(runner, source, arg, session_key):
                return EphemeralReply(
                    t("gateway.busy.set", mode=arg, behavior=t(_BUSY_MODE_BEHAVIOR[arg][1]))
                )
        return EphemeralReply(t("gateway.busy.save_failed"))

    # Plain /busy: the original global path, unchanged on every surface.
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
