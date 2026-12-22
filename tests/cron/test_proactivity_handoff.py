"""Proactive scheduled handoffs reach the live agent as a real turn.

A proactive cron run's result must not sit in local output or a raw mirror:
it is admitted to the job's own profile Bot Chat as a [PROACTIVE HANDOFF]
turn the receiving agent checks against current context. These tests pin
the framing at the delivery chokepoint (``bot_chat_message``) and the
seeded jobs' deliver target.
"""


def test_proactive_bot_chat_message_is_handoff_framed():
    from cron.scheduler_delivery import bot_chat_message

    job = {"id": "p1", "name": "Proactivity: morning", "kind": "proactive"}
    message = bot_chat_message(job, "the handoff payload")
    assert "[PROACTIVE HANDOFF]" in message
    assert "the handoff payload" in message
    # Still attributed as scheduled output, not as the user.
    assert "not the user" in message
    assert "Cronjob" in message


def test_plain_bot_chat_message_unchanged():
    from cron.scheduler_delivery import bot_chat_message

    message = bot_chat_message({"id": "j1", "name": "Daily digest"}, "the payload")
    assert "[PROACTIVE HANDOFF]" not in message
    assert 'Cronjob "Daily digest" output' in message


def test_proactive_failure_notice_is_not_handoff_framed():
    """A failure notice for a proactive job is a diagnostic, not a handoff."""
    from cron.scheduler_delivery import bot_chat_message

    job = {"id": "p1", "name": "Proactivity: morning", "kind": "proactive"}
    message = bot_chat_message(job, "boom", for_failure=True)
    assert "[PROACTIVE HANDOFF]" not in message
    assert "boom" in message
