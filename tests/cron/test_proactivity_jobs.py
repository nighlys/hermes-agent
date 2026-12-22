"""Proactive cron jobs: kind marker, [PROACTIVE HANDOFF] framing, seeding.

A proactive scheduled run is an ordinary cron job flagged ``kind=
"proactive"``. Its result must reach the user shaped as a handoff the
receiving agent checks against current context — not as a raw mirror.
These tests pin that framing and the idempotent three-times-a-day seeding.
"""

import json

import pytest

# Import at module level (like tests/cron/test_jobs.py): the lazy import
# inside create_job walks sys.path under the install venv, whose entries pass
# the real ~/.hermes tree the home-I/O guard refuses. Importing here keeps
# that walk at collection time, outside the guarded test body.
pytest.importorskip("croniter")

from cron import jobs
from cron.jobs import create_job, list_jobs, update_job
from cron.proactivity_jobs import ensure_proactive_jobs
from cron.scheduler_prompt import _build_job_prompt


@pytest.fixture()
def cron_store(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    with jobs.use_cron_store(tmp_path / "cron"):
        yield tmp_path


def _proactive_job():
    return create_job(
        prompt="Look at what changed and report anything worth surfacing.",
        schedule="0 8 * * *",
        name="Proactivity: morning",
        deliver="bot-chat",
        kind="proactive",
    )


class TestKindMarker:
    def test_kind_persisted_on_create(self, cron_store):
        job = _proactive_job()
        assert job["kind"] == "proactive"
        loaded = [j for j in list_jobs(include_disabled=True) if j["id"] == job["id"]]
        assert loaded and loaded[0]["kind"] == "proactive"

    def test_kind_absent_on_plain_job(self, cron_store):
        job = create_job(prompt="Standup notes", schedule="0 9 * * *", name="Standup")
        assert "kind" not in job

    def test_kind_update_normalized(self, cron_store):
        job = _proactive_job()
        updated = update_job(job["id"], {"kind": "proactive"})
        assert updated["kind"] == "proactive"
        updated = update_job(job["id"], {"kind": "bogus"})
        assert "kind" not in updated


class TestHandoffFraming:
    def test_proactive_prompt_carries_handoff_frame(self, cron_store):
        job = _proactive_job()
        prompt = _build_job_prompt(job)
        assert "[PROACTIVE HANDOFF]" in prompt
        assert 'kind="proactive"' in prompt

    def test_plain_job_has_no_handoff_frame(self, cron_store):
        job = create_job(prompt="Standup notes", schedule="0 9 * * *", name="Standup")
        prompt = _build_job_prompt(job)
        assert "[PROACTIVE HANDOFF]" not in prompt


class TestSeeding:
    def test_seeds_three_slots_idempotently(self, cron_store):
        settings = {"proactivity": {"enabled": True, "scheduled_enabled": True}}
        created = ensure_proactive_jobs(settings)
        assert len(created) == 3
        names = {j["name"] for j in created}
        assert names == {
            "Proactivity: morning", "Proactivity: afternoon", "Proactivity: evening",
        }
        assert all(j["kind"] == "proactive" for j in created)
        # Scheduled results must reach the live agent as a handoff turn, not
        # sit in local output: the bot-chat lane admits a real inbound turn.
        assert all(j.get("deliver") == "bot-chat" for j in created)
        again = ensure_proactive_jobs(settings)
        assert again == []

    def test_existing_seeded_job_repaired_to_bot_chat(self, cron_store):
        """A job seeded before the handoff lane existed (deliver=local) is repaired in place."""
        stale = create_job(
            prompt="stale", schedule="0 8 * * *", name="Proactivity: morning",
            deliver="local", kind="proactive",
        )
        ensure_proactive_jobs({"proactivity": {"enabled": True, "scheduled_enabled": True}})
        repaired = [j for j in list_jobs(include_disabled=True) if j["id"] == stale["id"]]
        assert repaired and repaired[0].get("deliver") == "bot-chat"

    def test_custom_times_seed_custom_slots(self, cron_store):
        created = ensure_proactive_jobs({
            "proactivity": {
                "enabled": True,
                "scheduled_enabled": True,
                "scheduled_times": ["09:30"],
            },
        })
        assert len(created) == 1
        assert created[0]["schedule"]["kind"] == "cron"
        assert "30 9" in json.dumps(created[0]["schedule"])

    def test_disabled_seeds_nothing(self, cron_store):
        assert ensure_proactive_jobs({}) == []
        assert ensure_proactive_jobs(
            {"proactivity": {"enabled": True, "scheduled_enabled": False}}
        ) == []
        assert ensure_proactive_jobs(
            {"proactivity": {"enabled": False, "scheduled_enabled": True}}
        ) == []

    def test_stale_seeded_jobs_removed_on_disable(self, cron_store):
        settings = {"proactivity": {"enabled": True, "scheduled_enabled": True}}
        ensure_proactive_jobs(settings)
        ensure_proactive_jobs({})
        remaining = [j for j in list_jobs(include_disabled=True) if j.get("kind") == "proactive"]
        assert remaining == []
