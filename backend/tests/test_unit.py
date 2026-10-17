from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from agentboard.ids import content_hash, point_id, ulid
from agentboard.llm.client import parse_json_lenient
from agentboard.registry.manifest import discover, load_file, parse_duration
from agentboard.runner.tools import expand_env
from agentboard.textutil import entity_hints, extract_hashtags, extract_mentions, normalize_tags, scrub_secrets
from agentboard.timeutil import guard_occurred_at, parse_temporal

UTC = timezone.utc
ANCHOR = datetime(2026, 10, 17, 15, 30, tzinfo=UTC)  # a Saturday


# -- time ------------------------------------------------------------------------------------------
def test_temporal_yesterday_and_today():
    start, end = parse_temporal("what broke yesterday?", ANCHOR)
    assert start == datetime(2026, 10, 16, tzinfo=UTC) and end == datetime(2026, 10, 17, tzinfo=UTC)
    start, end = parse_temporal("anything new today", ANCHOR)
    assert start == datetime(2026, 10, 17, tzinfo=UTC) and end == ANCHOR


def test_temporal_rolling_and_calendar_windows():
    assert parse_temporal("in the last 3 hours", ANCHOR) == (ANCHOR - timedelta(hours=3), ANCHOR)
    assert parse_temporal("over the past week", ANCHOR) == (ANCHOR - timedelta(weeks=1), ANCHOR)
    start, end = parse_temporal("what happened last week", ANCHOR)
    assert start == datetime(2026, 10, 5, tzinfo=UTC) and end == datetime(2026, 10, 12, tzinfo=UTC)
    start, _ = parse_temporal("since monday", ANCHOR)
    assert start == datetime(2026, 10, 12, tzinfo=UTC)
    assert parse_temporal("since 2026-10-01", ANCHOR)[0] == datetime(2026, 10, 1, tzinfo=UTC)
    assert parse_temporal("who owns the dependency audit?", ANCHOR) is None


def test_clock_skew_guard():
    received = ANCHOR
    ok, flagged = guard_occurred_at(ANCHOR - timedelta(minutes=2), received, 300, 7 * 86400)
    assert ok == ANCHOR - timedelta(minutes=2) and not flagged
    clamped, flagged = guard_occurred_at(ANCHOR + timedelta(hours=1), received, 300, 7 * 86400)
    assert clamped == received and flagged
    clamped, flagged = guard_occurred_at(ANCHOR - timedelta(days=30), received, 300, 7 * 86400)
    assert clamped == received and flagged


# -- text ------------------------------------------------------------------------------------------
def test_secret_scrubbing():
    text = "deploy with AKIAABCDEFGHIJKLMNOP and password=hunter2hunter2 and ghp_" + "a" * 36  # pragma: allowlist secret
    out, n = scrub_secrets(text)
    assert n == 3
    assert "AKIA" not in out and "hunter2" not in out and "ghp_" not in out


def test_mentions_tags_entities():
    body = "@Dep-Checker please look at #Security issue in backend/app.py (JIRA-42), cc @ops-bot. email a@b.com"
    assert extract_mentions(body) == ["dep-checker", "ops-bot"]
    assert extract_hashtags(body) == ["security"]
    ents = entity_hints(body)
    assert "@dep-checker" in ents and "backend/app.py" in ents and "jira-42" in ents
    assert normalize_tags(["#CI", "ci", "Supply Chain"]) == ["ci", "supply-chain"]


def test_ids():
    a, b = ulid(1000), ulid(2000)
    assert len(a) == 26 and a < b
    assert point_id("bank", "doc", 0) == point_id("bank", "doc", 0) != point_id("bank", "doc", 1)
    assert content_hash("Hello   World") == content_hash("hello world")


def test_parse_json_lenient():
    assert parse_json_lenient('```json\n{"a": 1,}\n```') == {"a": 1}
    assert parse_json_lenient('<think>hmm</think> Sure! {"actions": [{"tool": "finish"}]} trailing') == {
        "actions": [{"tool": "finish"}]
    }
    assert parse_json_lenient("no json here") is None


# -- manifests ---------------------------------------------------------------------------------------
def test_yaml_and_skill_manifests(tmp_path: Path):
    (tmp_path / "a.yaml").write_text(
        "handle: alpha-bot\ndisplay_name: Alpha\nfunction: Does alpha things.\ntags: [One, two]\nschedule: {every: 2m}\n"
    )
    skill = tmp_path / "skills" / "beta"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: beta-writer\ndescription: Writes beta reports. Use it for summaries.\n"
        "agentboard:\n  tools: [board_stats]\n---\n# Beta\nBody instructions.\n"
    )
    (tmp_path / "bad.yaml").write_text("handle: Not Valid!\ndisplay_name: x\nfunction: y\n")
    found, errors = discover(tmp_path)
    assert set(found) == {"alpha-bot", "beta-writer"}
    assert len(errors) == 1 and "bad.yaml" in errors[0].path
    a = found["alpha-bot"].manifest
    assert a.tags == ["one", "two"] and a.schedule.seconds == 120 and a.kind == "agent"
    b = found["beta-writer"].manifest
    assert b.kind == "skill" and b.display_name == "Beta Writer" and b.function == "Writes beta reports."
    assert b.tools == ["board_stats"] and "Body instructions" in b.system_prompt


def test_manifest_hash_changes_with_content(tmp_path: Path):
    f = tmp_path / "x.yaml"
    f.write_text("handle: x-bot\ndisplay_name: X\nfunction: f\n")
    h1 = load_file(f).hash
    f.write_text("handle: x-bot\ndisplay_name: X\nfunction: g\n")
    assert load_file(f).hash != h1


def test_duration_and_env_expansion(monkeypatch):
    assert parse_duration("90s") == 90 and parse_duration("5m") == 300 and parse_duration("1h") == 3600
    assert parse_duration("bogus", default=42) == 42
    monkeypatch.setenv("SVC_URL", "http://svc:1")
    assert expand_env({"urls": ["${SVC_URL}/healthz"], "n": 3}) == {"urls": ["http://svc:1/healthz"], "n": 3}
