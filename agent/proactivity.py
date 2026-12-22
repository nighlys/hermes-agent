"""Proactivity settings: resolve the ``proactivity.*`` config section fail-closed.

Proactivity has three entry points, all gated here:

* in-turn behavior — the prompt guidance block (``PROACTIVITY_GUIDANCE`` in
  ``agent.prompt_builder``), injected when ``enabled`` is true;
* quiet-conversation nudges — after a gateway conversation goes quiet for
  ``quiet_after_minutes``, the runtime hands the agent a ``[PROACTIVE
  HANDOFF]`` turn (``gateway.run_proactivity``);
* scheduled runs — pre-seeded cron jobs in the morning / afternoon / evening
  (``cron.proactivity_jobs``) whose results arrive as ``[PROACTIVE HANDOFF]``
  developer messages.

``proactivity.settings`` in user-facing terms holds what the user wants to
hear about (``interests``), what they do not (``quiet_hours``), how they like
it (``style``), and what the agent may do without asking
(``allow_without_asking``). Everything here fails closed: a malformed section
or value degrades to the safe default with the hooks off.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DEFAULT_SCHEDULED_TIMES: tuple[str, ...] = ("08:00", "13:00", "19:00")
DEFAULT_QUIET_AFTER_MINUTES = 120
_MAX_QUIET_AFTER_MINUTES = 1440

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@dataclass(frozen=True)
class ProactivitySettings:
    """Resolved ``proactivity.*`` section. Hooks are off unless explicitly enabled."""

    enabled: bool = False
    quiet_nudge_enabled: bool = False
    scheduled_enabled: bool = False
    scheduled_times: tuple[str, ...] = DEFAULT_SCHEDULED_TIMES
    quiet_after_minutes: int = DEFAULT_QUIET_AFTER_MINUTES
    quiet_hours: tuple[str, ...] = field(default_factory=tuple)
    interests: tuple[str, ...] = field(default_factory=tuple)
    allow_without_asking: tuple[str, ...] = field(default_factory=tuple)
    style: str = ""

    @property
    def hooks_enabled(self) -> bool:
        """True when any background runtime hook (quiet nudge or scheduled) may fire."""
        return self.enabled and (self.quiet_nudge_enabled or self.scheduled_enabled)


def _str_tuple(value) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(item).strip() for item in value if str(item).strip())


def _hhmm_tuple(value) -> tuple[str, ...]:
    valid = tuple(item for item in _str_tuple(value) if _HHMM_RE.match(item))
    return valid or DEFAULT_SCHEDULED_TIMES


def _quiet_after(value) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return DEFAULT_QUIET_AFTER_MINUTES
    if minutes <= 0:
        return DEFAULT_QUIET_AFTER_MINUTES
    return min(minutes, _MAX_QUIET_AFTER_MINUTES)


def resolve_proactivity_settings(config: dict | None) -> ProactivitySettings:
    """Parse ``config["proactivity"]`` fail-closed; anything malformed → defaults."""
    if not isinstance(config, dict):
        return ProactivitySettings()
    section = config.get("proactivity")
    if not isinstance(section, dict):
        return ProactivitySettings()
    return ProactivitySettings(
        enabled=section.get("enabled") is True,
        quiet_nudge_enabled=section.get("quiet_nudge_enabled") is True,
        scheduled_enabled=section.get("scheduled_enabled") is True,
        scheduled_times=_hhmm_tuple(section.get("scheduled_times")),
        quiet_after_minutes=_quiet_after(section.get("quiet_after_minutes")),
        quiet_hours=_str_tuple(section.get("quiet_hours")),
        interests=_str_tuple(section.get("interests")),
        allow_without_asking=_str_tuple(section.get("allow_without_asking")),
        style=str(section.get("style") or "").strip(),
    )
