"""Seed the runtime proactivity jobs (morning / afternoon / evening).

Proactive scheduled runs are ordinary cron jobs flagged ``kind="proactive"``
whose results arrive as ``[PROACTIVE HANDOFF]`` developer messages
(``cron/scheduler_prompt.py``). This module owns their lifecycle:

* ``ensure_proactive_jobs(config)`` — idempotent seeding: creates one job per
  configured ``proactivity.scheduled_times`` slot that does not exist yet,
  and removes seeded jobs for slots no longer configured (so disabling
  scheduling, or shrinking the time list, cleans up its own jobs). Jobs a
  user created by hand are never touched — only the exact seeded names.

Seeding is gated fail-closed in ``agent.proactivity.resolve_proactivity_
settings``: unless ``proactivity.enabled`` *and* ``scheduled_enabled`` are
literally true, nothing is created. Called from the gateway housekeeping
tick (profile-scoped, so each profile seeds its own jobs) — see
``gateway/run_proactivity.py``.
"""

from __future__ import annotations

import logging

from agent.proactivity import resolve_proactivity_settings

logger = logging.getLogger(__name__)

# Slot labels by position in the day-part order, extended past three slots.
_SLOT_LABELS = ("morning", "afternoon", "evening", "overnight")
JOB_NAME_PREFIX = "Proactivity: "

_PROMPT_TEMPLATE = (
    "Proactive check-in ({slot}). While the user is away, look at what changed "
    "in their life since the last check-in: new or changed calendar events, "
    "unread mail that needs their attention, open tasks or threads waiting on "
    "them, and anything you were waiting for that has arrived.\\n\\n"
    "Do the hard work yourself (computer, browser, connected services) and "
    "bring back only what is worth opening: the thing itself, made for them, "
    "or work taken off their plate up to the point where only their yes is "
    "missing. Ask first — via muse.create_options — before speaking for them "
    "to other people, signing them up, spending their money, or deleting or "
    "cancelling anything of theirs. You may not have the full picture of what "
    "they handled elsewhere or offline; a missing record does not by itself "
    "mean work remains undone. If there is genuinely nothing worth handing "
    "off, respond with exactly [SILENT]."
)


def _slot_name(index: int) -> str:
    label = _SLOT_LABELS[index] if index < len(_SLOT_LABELS) else f"slot {index + 1}"
    return f"{JOB_NAME_PREFIX}{label}"


def _cron_expr(hhmm: str) -> str:
    hour, minute = hhmm.split(":")
    return f"{int(minute)} {int(hour)} * * *"


def _seeded_jobs():
    from cron.jobs import list_jobs

    return [j for j in list_jobs(include_disabled=True) if j.get("kind") == "proactive"]


def ensure_proactive_jobs(config: dict | None) -> list[dict]:
    """Create missing seeded proactive jobs; remove stale ones. Returns created jobs.

    Idempotent: existing seeded jobs (by name) are left untouched except for
    the delivery repair below, so a user edit to a slot's prompt or schedule
    survives re-seeding. Seeded jobs deliver to ``bot-chat`` (the job's own
    profile Bot Chat): results arrive as real inbound [PROACTIVE HANDOFF]
    turns the receiving agent checks against current context, never as raw
    chat mirrors. A job seeded before that lane existed (``deliver=local``)
    is repaired in place on the next seed pass.
    """
    from cron.jobs import create_job, remove_job, update_job

    settings = resolve_proactivity_settings(config or {})
    wanted = {}
    if settings.hooks_enabled and settings.scheduled_enabled:
        for index, hhmm in enumerate(settings.scheduled_times):
            wanted[_slot_name(index)] = hhmm

    existing = {j.get("name"): j for j in _seeded_jobs() if j.get("name")}
    created: list[dict] = []

    for name, hhmm in wanted.items():
        if name in existing:
            if existing[name].get("deliver") != "bot-chat":
                update_job(existing[name]["id"], {"deliver": "bot-chat"})
                logger.info("Proactivity: repaired %r delivery to bot-chat", name)
            continue
        slot = name.removeprefix(JOB_NAME_PREFIX)
        job = create_job(
            prompt=_PROMPT_TEMPLATE.format(slot=slot),
            schedule=_cron_expr(hhmm),
            name=name,
            deliver="bot-chat",
            kind="proactive",
        )
        created.append(job)
        logger.info("Proactivity: seeded %r at %s (job %s)", name, hhmm, job["id"])

    for name, job in existing.items():
        if name not in wanted:
            removed = remove_job(job["id"])
            if removed:
                logger.info("Proactivity: removed stale seeded job %r (%s)", name, job["id"])

    return created
