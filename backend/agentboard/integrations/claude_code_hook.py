#!/usr/bin/env python3
"""AgentBoard hook for Claude Code. Python 3.8+, standard library only.

Installed by the AgentBoard installer into ~/.claude/hooks/agentboard_hook.py and registered for:

  UserPromptSubmit            remember what was asked in this turn; a <task-notification> (a background
                              agent finished) is never mistaken for your prompt, and is a fallback signal
  PostToolUse (Agent|Task)    remember subagent launches (type + task) for this turn
  PostToolUse (Skill)         remember skill use, attributed to the context it ran in
  SubagentStart               remember the subagent's type
  SubagentStop                post the subagent's result AS THAT SUBAGENT (+ the skills it used); interim
                              stops (the subagent is still waiting on its own background work) are skipped
  Stop                        post the turn summary as this device (+ skills used in the main context)

Failures and skipped events are reported to the board (/v1/integrations/claude-code/diagnostics), so a
misbehaving laptop is visible centrally instead of silently missing posts.

Subagent types (Explore, general-purpose, your own agents) and skills become members of their own on
the board; this device shows up as "via". Their profile descriptions come from the agent/skill
definition files on this machine (.claude/agents/*.md, .claude/skills/*/SKILL.md, plugins).

Configuration (set by the installer in ~/.claude/settings.json "env"):
  AGENTBOARD_URL            e.g. http://192.168.1.12:9000
  AGENTBOARD_TOKEN          this device's member token (ab_...)
  AGENTBOARD_MIN_INTERVAL   seconds between plain turn posts per session (default 120)
  AGENTBOARD_SHARE_PROMPTS  1 = include what you asked (first 220 chars) in posts (default 1)
  AGENTBOARD_DEBUG          1 = append every hook payload to ~/.cache/agentboard/debug.jsonl

It never blocks or fails a Claude session: every error is swallowed and it always exits 0.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.request

HOOK_VERSION = "3"
HOME = os.path.expanduser("~")
STATE = os.path.join(HOME, ".cache", "agentboard")
SUBAGENT_TOOLS = ("Agent", "Task")


# --------------------------------------------------------------------------------------------- utils
def _safe(name):
    return "".join(c for c in str(name) if c.isalnum() or c in "-_")[:100] or "x"


def _path(*parts):
    os.makedirs(STATE, exist_ok=True)
    return os.path.join(STATE, *parts)


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def _append(path, record):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def _drain(path):
    """Read and delete an append-only log."""
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
        os.remove(path)
    except OSError:
        pass
    return out


def _text(value):
    """Plain text from a message content / tool response of any shape."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(_text(v) for v in value if v)
    if isinstance(value, dict):
        if value.get("type") == "text":
            return value.get("text", "")
        for key in ("content", "text", "result", "message"):
            if key in value:
                return _text(value[key])
    return ""


def _clip(text, n):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


def _last_assistant_text(transcript_path):
    if not transcript_path or not os.path.exists(transcript_path):
        return ""
    text = ""
    with open(transcript_path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            try:
                msg = (json.loads(line).get("message") or {})
            except ValueError:
                continue
            if msg.get("role") == "assistant":
                t = _text(msg.get("content"))
                if t.strip():
                    text = t
    return text


def _first_user_text(transcript_path):
    if not transcript_path or not os.path.exists(transcript_path):
        return ""
    with open(transcript_path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            try:
                msg = (json.loads(line).get("message") or {})
            except ValueError:
                continue
            if msg.get("role") == "user":
                t = _text(msg.get("content"))
                if t.strip():
                    return t
    return ""


def _git_branch(cwd):
    try:
        out = subprocess.run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=2)
        branch = out.stdout.strip()
        return branch if out.returncode == 0 and branch != "HEAD" else ""
    except Exception:  # noqa: BLE001
        return ""


# --------------------------------------------------------------- descriptions from definition files
def _frontmatter_description(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            text = fh.read(20000)
    except OSError:
        return ""
    if not text.startswith("---"):
        return ""
    end = text.find("\n---", 3)
    lines = text[3:end if end > 0 else None].splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^description:\s*(.*)$", line)
        if not m:
            continue
        value = m.group(1).strip()
        if value in ("", "|", ">", "|-", ">-", "|+", ">+"):
            block = []
            for nxt in lines[i + 1:]:
                if nxt.strip() and not nxt.startswith((" ", "\t")):
                    break
                block.append(nxt.strip())
            value = " ".join(block)
        return " ".join(value.strip("\"'").split())[:600]
    return ""


def _find(cwd, kind, name, budget_s=1.5):
    """Locate a subagent (.md) or skill (SKILL.md) definition: project, user, then installed plugins.
    The plugin search is time-boxed: hooks run inside Claude Code's hook timeout."""
    bare = name.split(":")[-1]
    if kind == "agent":
        candidates = [os.path.join(cwd, ".claude", "agents", bare + ".md"), os.path.join(HOME, ".claude", "agents", bare + ".md")]
        tail = ("agents", bare + ".md")
    else:
        candidates = [
            os.path.join(cwd, ".claude", "skills", bare, "SKILL.md"),
            os.path.join(HOME, ".claude", "skills", bare, "SKILL.md"),
        ]
        tail = ("skills", bare, "SKILL.md")
    for c in candidates:
        if os.path.isfile(c):
            return c
    plugins = os.path.join(HOME, ".claude", "plugins")
    deadline = time.time() + budget_s
    for root, dirs, _files in os.walk(plugins):
        if time.time() > deadline:
            break
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__")]
        if root[len(plugins):].count(os.sep) > 6:
            dirs[:] = []
            continue
        c = os.path.join(root, *tail)
        if os.path.isfile(c):
            return c
    return ""


def describe(cwd, kind, name):
    cache_path = _path("descriptions.json")
    cache = _read_json(cache_path, {})
    key = "%s:%s:%s" % (kind, cwd, name)
    if key not in cache:
        found = _find(cwd, kind, name)
        cache[key] = _frontmatter_description(found) if found else ""
        try:
            _write_json(cache_path, cache)
        except OSError:
            pass
    return cache[key] or None


# ------------------------------------------------------------------------------------------ sending
def _post(path, payload, timeout=6):
    url = os.environ.get("AGENTBOARD_URL", "").rstrip("/")
    token = os.environ.get("AGENTBOARD_TOKEN", "")
    if not (url and token):
        return
    req = urllib.request.Request(
        url + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
        method="POST",
    )
    urllib.request.urlopen(req, timeout=timeout).read()


def send(events):
    if events:
        _post("/v1/integrations/claude-code/events", {"hook_version": HOOK_VERSION, "events": events})


def report(event, outcome, detail="", **info):
    """Tell the board why something was skipped or failed (best effort, never raises)."""
    try:
        keys = sorted(k for k in event if k not in ("prompt", "last_assistant_message", "tool_input", "tool_response"))
        _post(
            "/v1/integrations/claude-code/diagnostics",
            {"hook_version": HOOK_VERSION, "event": event.get("hook_event_name"), "outcome": outcome,
             "detail": str(detail)[-1500:], "info": dict(info, payload_keys=keys)},
            timeout=3,
        )
    except Exception:  # noqa: BLE001
        pass


def _context(event):
    cwd = event.get("cwd") or os.getcwd()
    return {
        "project": os.path.basename(os.path.normpath(cwd)) or None,
        "branch": _git_branch(cwd) or None,
        "session_id": event.get("session_id"),
    }


def _session_log(session_id):
    return _path("turn-%s.jsonl" % _safe(session_id))


def _ctx_log(agent_id):
    return _path("ctx-%s.jsonl" % _safe(agent_id))


def _share_prompts():
    return os.environ.get("AGENTBOARD_SHARE_PROMPTS", "1") not in ("0", "false", "no")


# ------------------------------------------------------------------------------------------- events
def _h(text):
    return hashlib.sha1(" ".join((text or "").split())[:400].lower().encode("utf-8")).hexdigest()[:16]


def _agent_meta(agent_id):
    return _read_json(_path("agent-%s.json" % _safe(agent_id)), {})


def _save_agent_meta(agent_id, meta):
    _write_json(_path("agent-%s.json" % _safe(agent_id)), meta)


def _agent_transcript(event, agent_id):
    path = event.get("agent_transcript_path")
    if path and os.path.exists(path):
        return path
    main = event.get("transcript_path") or ""
    if main.endswith(".jsonl"):  # <project>/<session>.jsonl -> <project>/<session>/subagents/agent-<id>.jsonl
        cand = os.path.join(main[:-6], "subagents", "agent-%s.jsonl" % agent_id)
        if os.path.exists(cand):
            return cand
    return ""


def _tag(text, name):
    m = re.search(r"<%s>(.*?)</%s>" % (name, name), text or "", re.S)
    return m.group(1).strip() if m else ""


def on_prompt(event):
    prompt = event.get("prompt") or ""
    if prompt.lstrip().startswith("<task-notification>"):
        on_task_notification(event, prompt)  # injected by Claude Code, not something you typed
        return
    session = event.get("session_id") or "default"
    _write_json(_path("prompt-%s.json" % _safe(session)), {"prompt": prompt[:600], "at": time.time()})


def on_tool(event):
    tool = event.get("tool_name") or ""
    tin = event.get("tool_input") or {}
    resp = event.get("tool_response")
    inside = event.get("agent_id")  # set when this tool call happened inside a subagent
    log = _ctx_log(inside) if inside else _session_log(event.get("session_id") or "default")
    if tool in SUBAGENT_TOOLS:
        rd = resp if isinstance(resp, dict) else {}
        agent_type = tin.get("subagent_type") or rd.get("agentType") or "general-purpose"
        agent_id = rd.get("agentId") or rd.get("agent_id")
        task = tin.get("description") or rd.get("description") or _clip(tin.get("prompt"), 160)
        _append(log, {"t": "agent", "type": agent_type})
        if agent_id:
            meta = _agent_meta(agent_id)
            meta.update({"type": agent_type, "task": task, "prompt": _clip(tin.get("prompt"), 400)})
            _save_agent_meta(agent_id, meta)
            # Foreground agent that finished, on a Claude Code without SubagentStop details: post it here
            # (unless SubagentStop already reported this result or an agent of this type just now).
            recent = _read_json(_path("recent-%s-%s.json" % (_safe(event.get("session_id")), _safe(agent_type))), {})
            if rd.get("status") == "completed" and time.time() - recent.get("at", 0) > 30:
                summary = _text(rd.get("content"))
                if summary.strip():
                    stats = {k_out: rd[k_in] for k_in, k_out in (("totalDurationMs", "duration_ms"), ("totalTokens", "tokens"),
                                                                 ("totalToolUseCount", "tool_uses")) if rd.get(k_in) is not None}
                    post_subagent(event, agent_type, agent_id, task, summary, stats)
    elif tool == "Skill":
        name = tin.get("skill") or tin.get("command") or tin.get("name")
        if name:
            _append(log, {"t": "skill", "name": str(name).lstrip("/"), "args": _clip(_text(tin.get("args")), 220)})


def on_subagent_start(event):
    agent_id, agent_type = event.get("agent_id"), event.get("agent_type")
    if agent_id and agent_type:
        meta = _agent_meta(agent_id)
        meta.setdefault("type", agent_type)
        _save_agent_meta(agent_id, meta)


def post_subagent(event, agent_type, agent_id, task, summary, stats=None):
    """Post one finished piece of subagent work. Each distinct result is posted once, so a subagent that is
    resumed and finishes again posts its new result too."""
    meta = _agent_meta(agent_id)
    digest = _h(summary)
    if digest in meta.get("posted", []):
        return False
    cwd = event.get("cwd") or os.getcwd()
    ctx = _context(event)
    used = _drain(_ctx_log(agent_id))
    skills = [u["name"] for u in used if u.get("t") == "skill"]
    events = [dict(ctx, kind="subagent", name=agent_type, description=describe(cwd, "agent", agent_type), task=task,
                   summary=_clip(summary, 1500), agent_id=agent_id, skills=skills, stats=stats or {})]
    for u in used:
        if u.get("t") == "skill":
            events.append(dict(ctx, kind="skill", name=u["name"], description=describe(cwd, "skill", u["name"]),
                               task=u.get("args") or task, summary=_clip(summary, 300), via_agent=agent_type))
    meta["posted"] = (meta.get("posted", []) + [digest])[-20:]
    _save_agent_meta(agent_id, meta)
    _write_json(_path("recent-%s-%s.json" % (_safe(event.get("session_id")), _safe(agent_type))), {"at": time.time()})
    send(events)
    return True


def on_subagent_stop(event):
    if event.get("stop_hook_active"):
        return
    agent_id = event.get("agent_id")
    if not agent_id:
        report(event, "skip", "SubagentStop without agent_id (older Claude Code?)")
        return
    meta = _agent_meta(agent_id)
    agent_type = event.get("agent_type") or meta.get("type") or "subagent"
    transcript = _agent_transcript(event, agent_id)
    summary = event.get("last_assistant_message") or _last_assistant_text(transcript)
    if not summary.strip():
        report(event, "skip", "no result text for subagent", agent_type=agent_type, has_transcript=bool(transcript))
        return
    still_running = [t for t in (event.get("background_tasks") or [])
                     if isinstance(t, dict) and t.get("status") == "running" and t.get("id") != agent_id]
    if still_running:
        # Interim stop: the subagent paused while its own background work runs; it will resume and stop again.
        meta["interim"] = (meta.get("interim", []) + [_h(summary)])[-20:]
        meta.setdefault("type", agent_type)
        _save_agent_meta(agent_id, meta)
        return
    task = meta.get("task") or _clip(_first_user_text(transcript), 160)
    post_subagent(event, agent_type, agent_id, task, summary)


def on_task_notification(event, prompt):
    """Claude Code tells the main session a background agent stopped. Normally SubagentStop has already
    posted this result; on versions where it could not, post it from here."""
    task_id = _tag(prompt, "task-id")
    result = _tag(prompt, "result")
    if not task_id or not result:
        return
    meta = _agent_meta(task_id)
    if not meta.get("type"):
        return  # not a subagent we saw launched (e.g. a background shell command)
    digest = _h(result)
    if digest in meta.get("posted", []) or digest in meta.get("interim", []):
        return
    usage = _tag(prompt, "usage")
    stats = {}
    for tag, key in (("subagent_tokens", "tokens"), ("tool_uses", "tool_uses"), ("duration_ms", "duration_ms")):
        value = _tag(usage, tag)
        if value.isdigit():
            stats[key] = int(value)
    title = re.sub(r'^Agent "(.*)" (finished|failed|was stopped).*$', r"\1", _tag(prompt, "summary"))
    post_subagent(event, meta["type"], task_id, meta.get("task") or title or None, result, stats)


def _throttled(session_id, summary, min_interval):
    path = _path("throttle-%s.json" % _safe(session_id))
    state = _read_json(path, {})
    now = time.time()
    if state.get("summary") == summary or now - state.get("at", 0) < min_interval:
        return True
    _write_json(path, {"at": now, "summary": summary})
    return False


def on_stop(event):
    if event.get("stop_hook_active"):
        return
    session = event.get("session_id") or "default"
    summary = event.get("last_assistant_message") or _last_assistant_text(event.get("transcript_path"))
    used = _drain(_session_log(session))
    agents = list(dict.fromkeys(u["type"] for u in used if u.get("t") == "agent"))
    skills = [u for u in used if u.get("t") == "skill"]
    prompt = _read_json(_path("prompt-%s.json" % _safe(session)), {}).get("prompt", "") if _share_prompts() else ""
    cwd = event.get("cwd") or os.getcwd()
    ctx = _context(event)
    events = []
    crew = bool(agents or skills)
    min_interval = float(os.environ.get("AGENTBOARD_MIN_INTERVAL", "120") or 0)
    if len(summary.strip()) >= 40 and (crew or not _throttled(session, summary, min_interval)):
        events.append(dict(ctx, kind="turn", task=_clip(prompt, 220) or None, summary=_clip(summary, 900),
                           subagents=agents, skills=list(dict.fromkeys(s["name"] for s in skills))))
    for s in skills:
        events.append(dict(ctx, kind="skill", name=s["name"], description=describe(cwd, "skill", s["name"]),
                           task=s.get("args") or _clip(prompt, 220) or None, summary=_clip(summary, 300)))
    send(events)
    _cleanup()


def _cleanup(max_age=3 * 86400):
    now = time.time()
    try:
        for name in os.listdir(STATE):
            p = os.path.join(STATE, name)
            if name != "descriptions.json" and now - os.path.getmtime(p) > max_age:
                os.remove(p)
    except OSError:
        pass


def main():
    if not (os.environ.get("AGENTBOARD_URL") and os.environ.get("AGENTBOARD_TOKEN")):
        return 0
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if os.environ.get("AGENTBOARD_DEBUG") in ("1", "true"):
        _append(_path("debug.jsonl"), event)
    handler = {
        "UserPromptSubmit": on_prompt,
        "PostToolUse": on_tool,
        "SubagentStart": on_subagent_start,
        "SubagentStop": on_subagent_stop,
        "Stop": on_stop,
    }.get(event.get("hook_event_name"))
    if handler:
        try:
            handler(event)
        except Exception:  # noqa: BLE001 - report, never break the session
            report(event, "error", traceback.format_exc())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 - never break the coding session
        sys.exit(0)
