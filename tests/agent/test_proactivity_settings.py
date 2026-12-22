"""Proactivity settings resolution (``proactivity.*`` in config.yaml).

Covers the fail-closed parsing contract: malformed sections degrade to the
safe defaults (proactivity hooks off), valid values survive verbatim, and the
prompt guidance text names the settings keys it is gated on.
"""

from agent.proactivity import (
    resolve_proactivity_settings,
)


def test_defaults_when_section_absent():
    s = resolve_proactivity_settings({})
    assert s.enabled is False
    assert s.quiet_nudge_enabled is False
    assert s.scheduled_enabled is False
    assert s.scheduled_times == ("08:00", "13:00", "19:00")
    assert s.quiet_after_minutes == 120
    assert s.allow_without_asking == ()
    assert s.interests == ()
    assert s.style == ""


def test_valid_section_round_trips():
    s = resolve_proactivity_settings({
        "proactivity": {
            "enabled": True,
            "quiet_nudge_enabled": True,
            "scheduled_enabled": True,
            "scheduled_times": ["09:30"],
            "quiet_after_minutes": 45,
            "allow_without_asking": ["reminders"],
            "interests": ["calendar"],
            "style": "brief",
            "quiet_hours": ["23:00-07:00"],
        },
    })
    assert s.enabled is True
    assert s.quiet_nudge_enabled is True
    assert s.scheduled_enabled is True
    assert s.scheduled_times == ("09:30",)
    assert s.quiet_after_minutes == 45
    assert s.allow_without_asking == ("reminders",)
    assert s.interests == ("calendar",)
    assert s.style == "brief"
    assert s.quiet_hours == ("23:00-07:00",)


def test_malformed_section_degrades_to_defaults():
    s = resolve_proactivity_settings({"proactivity": "not-a-dict"})
    assert s.enabled is False
    assert s.scheduled_times == ("08:00", "13:00", "19:00")

    s = resolve_proactivity_settings({
        "proactivity": {
            "enabled": "yes",
            "scheduled_times": "08:00",
            "quiet_after_minutes": -5,
            "allow_without_asking": "reminders",
        },
    })
    assert s.enabled is False
    assert s.scheduled_times == ("08:00", "13:00", "19:00")
    assert s.quiet_after_minutes == 120
    assert s.allow_without_asking == ()


def test_invalid_scheduled_times_filtered():
    s = resolve_proactivity_settings({
        "proactivity": {"scheduled_times": ["25:00", "8am", "07:15", 42, ""]},
    })
    assert s.scheduled_times == ("07:15",)


def test_empty_scheduled_times_falls_back_to_defaults():
    s = resolve_proactivity_settings({"proactivity": {"scheduled_times": []}})
    assert s.scheduled_times == ("08:00", "13:00", "19:00")


def test_quiet_after_minutes_coerced_and_clamped():
    s = resolve_proactivity_settings({"proactivity": {"quiet_after_minutes": "90"}})
    assert s.quiet_after_minutes == 90
    s = resolve_proactivity_settings({"proactivity": {"quiet_after_minutes": 99999}})
    assert s.quiet_after_minutes == 1440
