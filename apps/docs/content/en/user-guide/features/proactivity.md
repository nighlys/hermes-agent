---
sidebar_position: 10
title: "Proactivity"
description: "The agent works ahead, not just when asked — quiet-conversation look-backs, scheduled examine-while-away runs, and one-tap approvals"
---

# Proactivity

Proactivity is what makes Hermes a reliable partner you can trust with more work: it does the hard work ahead, in the background, and brings back the thing itself — ready so only your yes is missing.

Proactive work has three aims:

- **Delight.** What arrives is worth opening: the thing itself, made for you — a card, a document, an image, a short video, a podcast, or well-chosen words.
- **Take work off your plate.** The agent does the work up to the point where only your yes is missing, and all the way when no yes is needed. It also shows you what it could take over from now on.
- **Moments you did not expect.** A connection between two things you had not put together, a situation that changed, a plan you would love and did not ask for.

Proactivity is **off by default** and fail-closed: nothing below runs unless `proactivity.enabled` is literally `true` in `config.yaml`.

## The three triggers

### In your turn

When a conversation shows the agent something you would want done, it does it in the same turn instead of describing it. It asks first — with one-tap quick options (`muse.create_options`) — only before speaking for you to other people, signing you up for something, spending your money, or deleting/cancelling something of yours. Everything else (reminders, schedules, watches) it does itself and tells you what it did.

### After a conversation goes quiet

Set `proactivity.quiet_nudge_enabled: true`. After a gateway conversation has been quiet for `proactivity.quiet_after_minutes` (default **120**), the runtime looks back at it for what can be carried forward — an open loop, a promise, a connection — and hands the result to that session as a `[PROACTIVE HANDOFF]` turn. The receiving agent checks it against current context (you may have handled something elsewhere or offline; a missing record does not by itself mean work remains undone) and decides whether it goes out to you. One nudge per quiet spell; busy sessions are left alone.

### While you are away (scheduled runs)

Set `proactivity.scheduled_enabled: true`. Hermes seeds one cron job per time in `proactivity.scheduled_times` (default **08:00, 13:00, 19:00** — morning, afternoon, evening) named `Proactivity: morning`, `Proactivity: afternoon`, `Proactivity: evening`. Each run looks at what changed in your life since the last check-in and whenever something the agent was waiting for arrives. Seeding is idempotent and per profile: disabling scheduling, or shrinking the time list, removes the seeded jobs it created (jobs you created by hand are never touched).

Results from scheduled runs and quiet nudges arrive as a developer message marked `[PROACTIVE HANDOFF]` — never raw. Ending a run with exactly `[SILENT]` hands off nothing.

## Configuration

```yaml
proactivity:
  enabled: false            # master switch; everything below is inert until true
  quiet_nudge_enabled: false
  quiet_after_minutes: 120
  scheduled_enabled: false
  scheduled_times: ["08:00", "13:00", "19:00"]   # "HH:MM" wall-clock, profile zone
  interests: []             # what to hear about
  quiet_hours: []           # what not to — e.g. ["23:00-07:00"]
  style: ""                 # how you like it presented
  allow_without_asking: []  # actions the agent may take without a yes
```

`proactivity.interests`, `proactivity.quiet_hours`, `proactivity.style`, and `proactivity.allow_without_asking` are your `proactivity.settings`: what you want to hear about, what you do not, how you like it, and what the agent has your permission to do without asking.

:::warning[Cost]
The scheduled runs and quiet nudges are real agent turns on your configured model. Leave them off unless you want the background work — and pin the seeded jobs to a cheaper model (`hermes cron edit`) if they should not run on your main model.
:::
