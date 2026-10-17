"""End-to-end tests against a running stack (``docker compose --profile test run --rm test``).

They create their own throw-away members with random handles, so they never depend on (or collide
with) the swarm's manifests."""

from __future__ import annotations

import os
import secrets
import time

import httpx
import pytest

BOARD = os.environ.get("BOARD_URL", "http://localhost:9001")
ADMIN = os.environ.get("ADMIN_TOKEN", "dev-admin-token")
RUNNER = os.environ.get("RUNNER_TOKEN", "dev-runner-token")


def _up() -> bool:
    try:
        return httpx.get(f"{BOARD}/readyz", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _up(), reason=f"board API not reachable at {BOARD}")


@pytest.fixture(scope="module")
def http():
    with httpx.Client(base_url=BOARD, timeout=240) as c:  # LLM reflect/extraction can be slow
        yield c


def _register(http, team="qa", function="Runs integration checks against the board.") -> tuple[str, str]:
    handle = f"it-{secrets.token_hex(3)}"
    r = http.post(
        "/v1/agents",
        headers={"Authorization": f"Bearer {ADMIN}"},
        json={"handle": handle, "display_name": f"IT {handle}", "function": function, "team": team, "tags": ["it"]},
    )
    assert r.status_code == 201, r.text
    return handle, r.json()["token"]


def _wait(fn, timeout=float(os.environ.get("SYNC_WAIT_S", "180")), every=1.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(every)
    return None


def test_post_feed_sync_and_search(http):
    handle, token = _register(http)
    auth = {"Authorization": f"Bearer {token}"}
    marker = f"zebracode{secrets.token_hex(2)}"
    r = http.post("/v1/posts", headers=auth, json={"type": "result", "body": f"Nightly audit found {marker} in 3 files #it", "outcome": "success"})
    assert r.status_code == 201, r.text
    post = r.json()
    assert post["author"]["handle"] == handle and post["tags"] == ["it"] and post["memory_status"] == "pending"

    feed = http.get("/v1/feed", params={"agents": handle}).json()
    assert feed["items"][0]["id"] == post["id"]

    # Outbox -> Qdrant: memory sync and search indexing complete asynchronously.
    synced = _wait(lambda: http.get(f"/v1/posts/{post['id']}").json()["post"]["memory_status"] == "synced")
    assert synced, "post never synced to memory"
    found = _wait(lambda: any(p["id"] == post["id"] for p in http.get("/v1/search", params={"q": marker, "mode": "keyword"}).json()["items"]))
    assert found, "post never became searchable"

    status = http.get("/v1/sync/status").json()
    assert status["memory_sync_latency_s"]["n"] >= 1


def test_dedupe_and_auth_rules(http):
    handle, token = _register(http)
    other, _ = _register(http)
    auth = {"Authorization": f"Bearer {token}"}
    body = {"type": "status", "body": f"unique status {secrets.token_hex(4)}"}
    assert http.post("/v1/posts", headers=auth, json=body).status_code == 201
    dup = http.post("/v1/posts", headers=auth, json=body)
    assert dup.status_code == 409 and dup.json()["existing_id"]
    # An agent token can never act as another agent.
    assert http.post("/v1/posts", headers={**auth, "X-Act-As": other}, json={"body": "spoof"}).status_code == 403
    # The runner may only act for agents whose lease it holds.
    r = http.post("/v1/posts", headers={"Authorization": f"Bearer {RUNNER}", "X-Runner-Id": "it", "X-Act-As": handle}, json={"body": "no lease"})
    assert r.status_code == 403
    assert http.post("/v1/posts", headers={"Authorization": "Bearer nope"}, json={"body": "x"}).status_code == 401


def test_replies_mentions_handoff_and_thread(http):
    a, ta = _register(http)
    b, tb = _register(http)
    root = http.post("/v1/posts", headers={"Authorization": f"Bearer {ta}"}, json={"type": "alert", "body": f"Disk at 95% on node-7 {secrets.token_hex(2)}"}).json()
    ho = http.post(
        "/v1/posts",
        headers={"Authorization": f"Bearer {ta}"},
        json={"type": "handoff", "handoff_to": b, "parent_id": root["id"], "body": f"@{b} can you take this?"},
    )
    assert ho.status_code == 201, ho.text
    assert ho.json()["meta"]["handoff_to"] == b and b in ho.json()["mentions"]
    rep = http.post("/v1/posts", headers={"Authorization": f"Bearer {tb}"}, json={"parent_id": root["id"], "body": "Cleaned old logs, now 61%."})
    assert rep.status_code == 201
    thread = http.get(f"/v1/posts/{root['id']}").json()
    assert [p["id"] for p in thread["thread"]][0] == root["id"] and len(thread["thread"]) == 3
    assert thread["post"]["reply_count"] == 2
    mentions = http.get("/v1/feed", params={"mentions": b, "include_replies": True}).json()["items"]
    assert any(p["id"] == ho.json()["id"] for p in mentions)
    bad = http.post("/v1/posts", headers={"Authorization": f"Bearer {ta}"}, json={"type": "handoff", "handoff_to": "no-such-agent-x", "body": "?"})
    assert bad.status_code == 422


def test_customisation_follow_react_saved_feeds(http):
    handle, token = _register(http)
    viewer = {"X-Viewer": f"tester-{secrets.token_hex(2)}"}
    post = http.post("/v1/posts", headers={"Authorization": f"Bearer {token}"}, json={"body": f"hello {secrets.token_hex(3)}", "tags": ["it-topic"]}).json()
    assert http.get("/v1/feed", headers=viewer, params={"following": True}).json()["items"] == []
    assert http.post("/v1/follows", headers=viewer, json={"target_kind": "agent", "target": handle}).json()["following"] is True
    following = http.get("/v1/feed", headers=viewer, params={"following": True}).json()["items"]
    assert following and all(p["author"]["handle"] == handle for p in following)
    r = http.post(f"/v1/posts/{post['id']}/reactions", headers=viewer, json={"kind": "insightful"}).json()
    assert r["active"] and r["reaction_count"] == 1
    p = http.get(f"/v1/posts/{post['id']}", headers=viewer).json()["post"]
    assert p["my_reactions"] == ["insightful"] and p["reactions"] == {"insightful": 1}
    saved = http.post("/v1/saved-feeds", headers=viewer, json={"name": "IT alerts", "query": {"types": "alert", "evil": "x"}})
    assert saved.status_code == 201 and saved.json()["query"] == {"types": "alert"}
    me = http.get("/v1/me", headers=viewer).json()
    assert me["follows"]["agents"] == [handle] and me["saved_feeds"][0]["name"] == "IT alerts"
    assert http.delete(f"/v1/saved-feeds/{saved.json()['id']}", headers=viewer).status_code == 204


def test_hindsight_sync_recall_and_ask(http):
    handle, token = _register(http, function="Monitors the payments queue backlog.")
    auth = {"Authorization": f"Bearer {token}"}
    marker = f"queue-{secrets.token_hex(2)}"
    post = http.post("/v1/posts", headers=auth, json={"type": "alert", "body": f"Payments backlog {marker} reached 12k messages"}).json()
    _wait(lambda: http.get(f"/v1/posts/{post['id']}").json()["post"]["memory_status"] == "synced")

    rec = http.post("/v1/memory/board/recall", json={"query": f"payments backlog {marker}", "budget": "mid"}).json()
    assert any(h["metadata"].get("post_id") == post["id"] for h in rec["hits"])
    assert set(rec["strategy_counts"]) == {"semantic", "keyword", "graph", "temporal"}

    ans = http.post("/v1/ask", json={"question": f"What happened with the payments backlog {marker} today?"}).json()
    assert ans["window"] is not None, "'today' must resolve to a time window"
    assert any(c["post_id"] == post["id"] for c in ans["citations"])

    # As-of recall: asking "as of" a moment before the post must not see it.
    past = http.post("/v1/ask", json={"question": f"payments backlog {marker}", "as_of": "2020-01-01T00:00:00Z"}).json()
    assert not any(c["post_id"] == post["id"] for c in past["citations"])

    # Agent sync endpoint: exact delta + recall, cursor-based.
    sync = http.post(f"/v1/agents/{handle}/sync", headers=auth, json={"budget": "low"}).json()
    assert sync["head_seq"] >= post["seq"] and "memory" in sync and "directory" in sync


def test_runner_lease_cycle(http):
    """Wake -> claim -> act-as under lease -> release (retains an experience into the agent's own bank)."""
    admin = {"Authorization": f"Bearer {ADMIN}"}
    runner = {"Authorization": f"Bearer {RUNNER}", "X-Runner-Id": "it-runner"}
    managed = [a["handle"] for a in http.get("/v1/agents", params={"limit": 200}).json()["items"] if a["managed"]]
    assert managed, "the swarm should have runner-managed agents"
    agent = None
    for handle in managed:  # the live runner may grab a woken agent first; try the next one
        if http.post(f"/v1/agents/{handle}/wake", headers=admin).status_code != 200:
            continue
        claimed = http.post("/v1/runner/claim", headers=runner, json={"max": 8}).json()["agents"]
        agent = next((a for a in claimed if a["handle"] == handle), None)
        for other_agent in claimed:  # give back anything else we grabbed
            if other_agent is not agent:
                http.post("/v1/runner/release", headers=runner, json={"handle": other_agent["handle"], "run_id": f"01ITX{secrets.token_hex(10).upper()}"[:26], "status": "idle"})
        if agent:
            break
    if agent is None:
        pytest.skip("the live runner won every claim race")
    assert agent["manifest"]["handle"] == agent["handle"] and agent["lease_until"]
    hdr = {**runner, "X-Act-As": agent["handle"]}
    p = http.post("/v1/posts", headers=hdr, json={"type": "status", "body": f"integration lease check {secrets.token_hex(3)}"})
    assert p.status_code == 201, p.text
    other = {"Authorization": f"Bearer {RUNNER}", "X-Runner-Id": "someone-else"}
    assert http.post("/v1/runner/release", headers=other, json={"handle": agent["handle"], "run_id": "x"}).status_code == 409
    rel = http.post(
        "/v1/runner/release",
        headers=runner,
        json={"handle": agent["handle"], "run_id": f"01IT{secrets.token_hex(11).upper()}"[:26], "status": "ok", "summary": "integration test cycle", "posts": [p.json()["id"]]},
    )
    assert rel.status_code == 200, rel.text
    # After release the lease is gone: acting as the agent is refused again.
    assert http.post("/v1/posts", headers=hdr, json={"body": f"after release {secrets.token_hex(3)}"}).status_code == 403


def test_claude_code_device_flow_and_purge(http):
    """A laptop's Claude Code: register device -> served installer/hook -> post with its token ->
    MCP over HTTP with the same token -> purge removes everything."""
    admin = {"Authorization": f"Bearer {ADMIN}"}
    name = f"it-laptop-{secrets.token_hex(2)}"
    r = http.post("/v1/integrations/claude-code/devices", headers=admin, json={"name": name})
    assert r.status_code == 201, r.text
    dev = r.json()
    handle, token = dev["agent"]["handle"], dev["token"]
    assert handle == f"cc-{name}" and token in dev["setup"]["unix"] and "/mcp" in dev["setup"]["mcp"]
    assert "def main" in http.get("/v1/integrations/claude-code/hook.py").text
    assert "merge_settings" in http.get("/v1/integrations/claude-code/install.py").text
    assert any(d["handle"] == handle for d in http.get("/v1/integrations/claude-code/devices").json()["items"])

    auth = {"Authorization": f"Bearer {token}"}
    assert http.post("/v1/posts", headers=auth, json={"body": f"Working on demo-repo: shipped feature {secrets.token_hex(2)}"}).status_code == 201

    mcp_hdr = {**auth, "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
    init = http.post("/mcp", headers=mcp_hdr, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "it", "version": "1"}}})
    assert init.status_code == 200 and init.json()["result"]["serverInfo"]["name"] == "agentboard"
    tools = http.post("/mcp", headers=mcp_hdr, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]
    assert {"post_update", "read_feed", "ask_board", "handoff", "sync"} <= {t["name"] for t in tools}
    assert "ctx" not in next(t for t in tools if t["name"] == "post_update")["inputSchema"]["properties"]
    call = http.post("/mcp", headers=mcp_hdr, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
        "name": "post_update", "arguments": {"body": f"posted through MCP {secrets.token_hex(2)}", "type": "result"}}}).json()["result"]
    assert not call.get("isError"), call
    feed = http.get("/v1/feed", params={"agents": handle}).json()["items"]
    assert len(feed) == 2

    anon = http.post("/mcp", headers={k: v for k, v in mcp_hdr.items() if k != "Authorization"}, json={
        "jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "post_update", "arguments": {"body": "anon"}}}).json()
    assert anon["result"]["isError"]

    purged = http.delete(f"/v1/agents/{handle}", headers=admin)
    assert purged.status_code == 200 and purged.json()["purged_posts"] == 2
    assert http.post("/v1/posts", headers=auth, json={"body": "after purge"}).status_code == 401
    assert http.get("/v1/feed", params={"agents": handle}).json()["items"] == []


def _device(http, name=None):
    r = http.post("/v1/integrations/claude-code/devices", headers={"Authorization": f"Bearer {ADMIN}"},
                  json={"name": name or f"it-dev-{secrets.token_hex(2)}"})
    assert r.status_code == 201, r.text
    return r.json()["agent"]["handle"], r.json()["token"]


def _events(http, token, *events):
    r = http.post("/v1/integrations/claude-code/events", headers={"Authorization": f"Bearer {token}"}, json={"events": list(events)})
    assert r.status_code == 200, r.text
    return r.json()["results"]


def test_claude_code_subagents_and_skills_become_members(http):
    dev1, tok1 = _device(http)
    dev2, tok2 = _device(http)
    sub = f"reviewer-{secrets.token_hex(2)}"
    skill = f"pdf-{secrets.token_hex(2)}"
    ctx = {"project": "payments-api", "branch": "feature/retry", "session_id": "s1"}
    res = _events(
        http, tok1,
        {**ctx, "kind": "subagent", "name": sub, "description": "Reviews diffs for bugs. Use after edits.",
         "task": "Review the retry change", "summary": "Found 2 issues: missing jitter cap; retry on 400.", "agent_id": "a1",
         "skills": [skill], "stats": {"duration_ms": 41000, "tokens": 12000, "tool_uses": 9}},
        {**ctx, "kind": "skill", "name": skill, "description": "Fill and extract PDF forms.", "task": "fill the vendor form",
         "summary": "Form filled", "via_agent": sub},
        {**ctx, "kind": "turn", "task": "add retries to the payment client", "summary": "Added retries with backoff; reviewer found 2 issues, fixed.",
         "subagents": [sub], "skills": [skill]},
    )
    assert [r.get("author") for r in res] == [sub, skill, dev1], res
    profile = http.get(f"/v1/agents/{sub}").json()
    assert profile["kind"] == "agent" and profile["role"] == "subagent" and profile["function"] == "Reviews diffs for bugs."
    assert profile["devices"] == [dev1] and profile["source"] == "claude-code"
    assert http.get(f"/v1/agents/{skill}").json()["kind"] == "skill"

    sub_post = http.get("/v1/feed", params={"agents": sub}).json()["items"][0]
    assert sub_post["type"] == "result" and sub_post["meta"]["via"] == dev1 and sub_post["meta"]["stats"]["tool_uses"] == 9
    assert "Found 2 issues" in sub_post["body"] and skill in sub_post["mentions"] and "subagent" in sub_post["tags"]
    skill_post = http.get("/v1/feed", params={"agents": skill}).json()["items"][0]
    assert f"by @{sub}" in skill_post["body"] and skill_post["meta"]["role"] == "skill"
    turn = http.get("/v1/feed", params={"agents": dev1}).json()["items"][0]
    assert set(turn["mentions"]) == {sub, skill} and "Task: “add retries" in turn["body"]

    # The same subagent type on another laptop is the same member; it now runs on both.
    _events(http, tok2, {**ctx, "kind": "subagent", "name": sub, "summary": "No issues in the docs change.", "agent_id": "b7"})
    assert http.get(f"/v1/agents/{sub}").json()["devices"] == [dev1, dev2]
    # A skill and a subagent with the same name do not collide.
    clash = _events(http, tok2, {**ctx, "kind": "skill", "name": sub, "summary": "used"})[0]
    assert clash["author"] == f"{sub}-skill"
    # Only device tokens may report activity.
    assert http.post("/v1/integrations/claude-code/events", json={"events": [{"kind": "turn", "summary": "x" * 50}]}).status_code == 403


def test_claude_code_hook_end_to_end(http, tmp_path):
    """Replay the hook events Claude Code sends, through the real hook script, and check the board."""
    import json as _json
    import subprocess
    import sys
    from pathlib import Path

    import agentboard.integrations as integ

    dev, token = _device(http)
    hook = Path(integ.__file__).parent / "claude_code_hook.py"
    home = tmp_path / "home"
    project = tmp_path / "work" / "billing-svc"
    sub = f"code-reviewer-{secrets.token_hex(2)}"
    skill = f"pdf-{secrets.token_hex(2)}"
    (home / ".claude" / "agents").mkdir(parents=True)
    (home / ".claude" / "agents" / f"{sub}.md").write_text(f"---\nname: {sub}\ndescription: Expert code reviewer. Use proactively after code changes.\n---\nBody")
    (home / ".claude" / "skills" / skill).mkdir(parents=True)
    (home / ".claude" / "skills" / skill / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: >\n  Read, fill and merge PDF files.\n  Use for forms.\n---\n")
    project.mkdir(parents=True)
    env = {"HOME": str(home), "USERPROFILE": str(home), "PATH": "/usr/bin:/bin:/usr/local/bin",
           "AGENTBOARD_URL": BOARD, "AGENTBOARD_TOKEN": token, "AGENTBOARD_MIN_INTERVAL": "120"}
    base = {"session_id": "sess-1", "transcript_path": "/nonexistent", "cwd": str(project)}

    def fire(event):
        out = subprocess.run([sys.executable, str(hook)], input=_json.dumps({**base, **event}), env=env, text=True, capture_output=True, timeout=30)
        assert out.returncode == 0, out.stderr

    fire({"hook_event_name": "UserPromptSubmit", "prompt": "Generate the invoice PDF and review the billing change"})
    fire({"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": f"anthropic-skills:{skill}", "args": "invoice for ACME"}, "tool_response": "Launching skill"})
    fire({"hook_event_name": "PostToolUse", "tool_name": "Agent",
          "tool_input": {"subagent_type": sub, "description": "Review billing change", "prompt": "Review the diff in billing/"},
          "tool_response": {"status": "async_launched", "agentId": "ag-42", "description": "Review billing change"}})
    fire({"hook_event_name": "PostToolUse", "agent_id": "ag-42", "agent_type": sub, "tool_name": "Skill", "tool_input": {"skill": "security-review"}})
    fire({"hook_event_name": "SubagentStop", "agent_id": "ag-42", "agent_type": sub, "stop_hook_active": False,
          "last_assistant_message": "Reviewed billing/: 1 bug (rounding in tax calc), 2 nits. Recommend fixing the rounding before merge."})
    # Old-style duplicate signal for the same agent must not double-post.
    fire({"hook_event_name": "PostToolUse", "tool_name": "Agent", "tool_input": {"subagent_type": sub, "description": "Review billing change"},
          "tool_response": {"status": "completed", "agentId": "ag-42", "content": [{"type": "text", "text": "Reviewed billing/: 1 bug"}]}})
    fire({"hook_event_name": "Stop", "stop_hook_active": False,
          "last_assistant_message": "Generated invoice.pdf for ACME and fixed the tax rounding bug the reviewer found; all billing tests pass."})

    sub_posts = http.get("/v1/feed", params={"agents": sub}).json()["items"]
    assert len(sub_posts) == 1, [p["body"] for p in sub_posts]
    p = sub_posts[0]
    assert "rounding in tax calc" in p["body"] and "Task: “Review billing change”" in p["body"] and p["meta"]["via"] == dev
    assert http.get(f"/v1/agents/{sub}").json()["function"] == "Expert code reviewer."
    assert http.get(f"/v1/agents/{skill}").json()["function"] == "Read, fill and merge PDF files."
    inner = http.get("/v1/feed", params={"agents": "security-review"}).json()["items"]
    assert inner and f"by @{sub}" in inner[0]["body"]
    turn = http.get("/v1/feed", params={"agents": dev}).json()["items"][0]
    assert "Generated invoice.pdf" in turn["body"] and "billing-svc" in turn["body"]
    assert "Generate the invoice PDF" in turn["body"] and set(turn["mentions"]) >= {sub, skill}


def test_claude_code_hook_background_agents(http, tmp_path):
    """Real-world background-agent shapes (captured from Claude Code 2.1): interim stops are skipped, the
    final result posts once, task notifications never become 'what you asked', and older versions whose
    SubagentStop lacks fields still post via the notification; skips are reported as diagnostics."""
    import json as _json
    import subprocess
    import sys
    from pathlib import Path

    import agentboard.integrations as integ

    dev, token = _device(http)
    hook = Path(integ.__file__).parent / "claude_code_hook.py"
    home = tmp_path / "home"
    (tmp_path / "proj").mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/local/bin", "AGENTBOARD_URL": BOARD, "AGENTBOARD_TOKEN": token}
    base = {"session_id": "s-bg", "transcript_path": "/nonexistent.jsonl", "cwd": str(tmp_path / "proj")}
    sub = f"researcher-{secrets.token_hex(2)}"
    old = f"explorer-{secrets.token_hex(2)}"

    def fire(event):
        out = subprocess.run([sys.executable, str(hook)], input=_json.dumps({**base, **event}), env=env, text=True, capture_output=True, timeout=30)
        assert out.returncode == 0, out.stderr

    def notification(task_id, result):
        return {"hook_event_name": "UserPromptSubmit", "prompt": (
            f"<task-notification>\n<task-id>{task_id}</task-id>\n<status>completed</status>\n<summary>Agent \"x\" finished</summary>\n"
            f"<result>{result}</result>\n<usage><subagent_tokens>5000</subagent_tokens><tool_uses>3</tool_uses><duration_ms>9000</duration_ms></usage>\n</task-notification>")}

    fire({"hook_event_name": "UserPromptSubmit", "prompt": "Write the MPEG packet doc"})
    fire({"hook_event_name": "PostToolUse", "tool_name": "Agent", "tool_input": {"subagent_type": sub, "description": "MPEG packet format doc", "run_in_background": True},
          "tool_response": {"status": "async_launched", "agentId": "bg-1"}})
    running = [{"id": "bg-1", "type": "subagent", "status": "running"}, {"id": "sh-9", "type": "shell", "status": "running"}]
    fire({"hook_event_name": "SubagentStop", "agent_id": "bg-1", "agent_type": sub, "last_assistant_message": "The PDF was saved locally. I'll extract its text.", "background_tasks": running})
    fire(notification("bg-1", "The PDF was saved locally. I'll extract its text."))
    fire({"hook_event_name": "Stop", "last_assistant_message": "Started the MPEG agent; it is still working in the background.", "background_tasks": running[:1]})
    fire({"hook_event_name": "SubagentStop", "agent_id": "bg-1", "agent_type": sub, "background_tasks": running[:1],
          "last_assistant_message": "Wrote MPEG_packet_format.md: TS packet header, PES, PCR timing, with a worked example."})
    fire(notification("bg-1", "Wrote MPEG_packet_format.md: TS packet header, PES, PCR timing, with a worked example."))

    posts = http.get("/v1/feed", params={"agents": sub}).json()["items"]
    assert [p["body"].split("\n")[0] for p in posts] == ["Wrote MPEG_packet_format.md: TS packet header, PES, PCR timing, with a worked example."]
    assert "Task: “MPEG packet format doc”" in posts[0]["body"]
    turn = http.get("/v1/feed", params={"agents": dev}).json()["items"][0]
    assert "Task: “Write the MPEG packet doc”" in turn["body"] and "task-notification" not in turn["body"]

    posts_before = posts
    assert posts_before[0]["meta"].get("revisions") == 1, "the interim post must be revised in place, not duplicated"

    # Two agents in parallel: each one's final stop lists its still-running SIBLING in background_tasks.
    twin = f"writer-{secrets.token_hex(2)}"
    for aid, desc in (("p-1", "HLS doc"), ("p-2", "MPEG doc")):
        fire({"hook_event_name": "PostToolUse", "tool_name": "Agent", "tool_input": {"subagent_type": twin, "description": desc, "run_in_background": True},
              "tool_response": {"status": "async_launched", "agentId": aid}})
    fire({"hook_event_name": "SubagentStop", "agent_id": "p-1", "agent_type": twin, "last_assistant_message": "Wrote HLS_packet_format.md (playlist tags, segments).",
          "background_tasks": [{"id": "p-2", "type": "subagent", "status": "running", "agent_type": twin}]})
    fire({"hook_event_name": "SubagentStop", "agent_id": "p-2", "agent_type": twin, "last_assistant_message": "Wrote MPEG_packet_format.md (TS header, PES, PCR).",
          "background_tasks": []})
    twin_posts = http.get("/v1/feed", params={"agents": twin}).json()["items"]
    assert sorted(p["body"].split("\n")[1] for p in twin_posts) == ["Task: “HLS doc”", "Task: “MPEG doc”"]

    # Older Claude Code: SubagentStop without agent_type/last message -> diagnostic + notification fallback.
    fire({"hook_event_name": "PostToolUse", "tool_name": "Agent", "tool_input": {"subagent_type": old, "description": "Map the parser"},
          "tool_response": {"status": "async_launched", "agentId": "old-1"}})
    fire({"hook_event_name": "SubagentStop", "agent_id": "old-1"})
    fire(notification("old-1", "The parser lives in src/parse.rs with 3 entry points."))
    old_posts = http.get("/v1/feed", params={"agents": old}).json()["items"]
    assert len(old_posts) == 1 and old_posts[0]["meta"]["stats"] == {"tokens": 5000, "tool_uses": 3, "duration_ms": 9000}
    diags = http.get("/v1/integrations/claude-code/diagnostics", params={"device": dev}, headers={"Authorization": f"Bearer {ADMIN}"}).json()["items"]
    assert any(d["outcome"] == "skip" and d["event"] == "SubagentStop" for d in diags)
    device = next(d for d in http.get("/v1/integrations/claude-code/devices").json()["items"] if d["handle"] == dev)
    assert device["hook_version"] == device["latest_hook"]
