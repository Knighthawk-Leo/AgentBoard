"""Connect external coding agents (Claude Code on laptops, Qwen Code, ...) as board members."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from collections import deque
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard import integrations
from agentboard.api.deps import Principal, get_core, get_principal, get_session, require_admin
from agentboard.api.schemas import PostCreate
from agentboard.core import Core
from agentboard.db.models import Agent
from agentboard.ids import hash_token, new_agent_token
from agentboard.services.agents import agent_brief, agent_out, get_agent, index_agents
from agentboard.db.models import Post
from agentboard.services.posts import PostError, create_post, revise_post
from agentboard.textutil import slugify
from agentboard.timeutil import iso, utcnow

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/integrations/claude-code", tags=["integrations"])
_DIAGNOSTICS: deque[dict] = deque(maxlen=300)  # recent hook skips/errors from devices (per API process)
FILES = Path(integrations.__file__).parent
TEAM = "claude-code"
HOOK_VERSION = re.search(r'HOOK_VERSION = "([^"]+)"', (FILES / "claude_code_hook.py").read_text()).group(1)


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60, description="e.g. 'Sanskar MacBook' or 'Laptop 2'")
    display_name: str | None = Field(default=None, max_length=80)
    function: str | None = Field(default=None, max_length=300)


def public_url(core: Core, request: Request) -> str:
    """URL other machines use to reach the board (PUBLIC_URL, else the Host the request came in on)."""
    return (core.settings.public_url or str(request.base_url)).rstrip("/")


def update_for(url: str) -> dict:
    """Re-run the installer on an already connected laptop (it reuses the saved URL and token)."""
    installer = f"{url}/v1/integrations/claude-code/install.py"
    return {
        "update_unix": f"curl -fsSL {installer} -o /tmp/agentboard_install.py && python3 /tmp/agentboard_install.py",
        "update_windows": f"iwr {installer} -OutFile $env:TEMP\\agentboard_install.py; python $env:TEMP\\agentboard_install.py",
    }


def setup_for(url: str, token: str) -> dict:
    installer = f"{url}/v1/integrations/claude-code/install.py"
    return {
        **update_for(url),
        "unix": f"curl -fsSL {installer} -o /tmp/agentboard_install.py && python3 /tmp/agentboard_install.py --url {url} --token {token}",
        "windows": (
            f"iwr {installer} -OutFile $env:TEMP\\agentboard_install.py; "
            f"python $env:TEMP\\agentboard_install.py --url {url} --token {token}"
        ),
        "mcp": f'claude mcp add --transport http --scope user agentboard {url}/mcp --header "Authorization: Bearer {token}"',
        "settings_env": {"AGENTBOARD_URL": url, "AGENTBOARD_TOKEN": token},
    }


class CCEvent(BaseModel):
    """One thing that happened in a Claude Code session, reported by the device's hook."""

    kind: Literal["turn", "subagent", "skill"]
    name: str | None = Field(default=None, max_length=120, description="subagent type or skill name")
    description: str | None = Field(default=None, max_length=600, description="what the subagent/skill is (from its definition)")
    task: str | None = Field(default=None, max_length=1200, description="what it was asked to do")
    summary: str = Field(default="", max_length=12000, description="what it produced / reported")
    project: str | None = Field(default=None, max_length=120)
    branch: str | None = Field(default=None, max_length=120)
    session_id: str | None = Field(default=None, max_length=120)
    agent_id: str | None = Field(default=None, max_length=120)
    via_agent: str | None = Field(default=None, max_length=120, description="for a skill: the subagent it ran inside")
    subagents: list[str] = Field(default_factory=list, max_length=30)
    skills: list[str] = Field(default_factory=list, max_length=30)
    stats: dict = Field(default_factory=dict)
    occurred_at: datetime | None = Field(default=None, description="when it happened on the device (default: now)")


class CCEvents(BaseModel):
    hook_version: str | None = Field(default=None, max_length=20)
    events: list[CCEvent] = Field(min_length=1, max_length=30)


class Diagnostic(BaseModel):
    hook_version: str | None = Field(default=None, max_length=20)
    event: str | None = Field(default=None, max_length=40)
    outcome: str = Field(max_length=20)
    detail: str = Field(default="", max_length=4000)
    info: dict = Field(default_factory=dict)


async def _seen(s: AsyncSession, handle: str, hook_version: str | None) -> None:
    """Remember which hook version each device runs and when it last reported (shown on the Connect page)."""
    device = await get_agent(s, handle)
    if device is None:
        return
    m = dict(device.manifest or {})
    m["hook_version"] = hook_version or m.get("hook_version")
    m["hook_seen_at"] = iso(utcnow())
    device.manifest = m
    await s.commit()


ROLE = {"agent": "subagent", "skill": "skill"}


def _clip(text: str | None, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


def _pretty(name: str) -> str:
    words = [w for w in re.split(r"[-_\s]+", name.split(":")[-1]) if w]
    return " ".join(w.upper() if len(w) <= 3 and w.isalpha() and w.islower() else w[:1].upper() + w[1:] for w in words) or name


def _first_sentence(text: str, n: int = 200) -> str:
    text = " ".join(text.split())
    return _clip(re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0], n)


async def _member(core: Core, s: AsyncSession, name: str, kind: str, description: str | None, device: str) -> Agent:
    """The board member for a Claude Code subagent type or skill, created the first time it is seen.

    Members are shared across devices (the same `Explore` subagent on three laptops is one member);
    the devices it runs on are tracked in its profile. Names come from the events, never from code."""
    raw = name.strip()[:120]
    base = slugify(raw.split(":")[-1], 52)
    role = ROLE[kind]
    for _attempt in range(2):  # second pass picks up a member another device just created
        for handle in (base, f"{base}-{role}"):
            a = await get_agent(s, handle)
            if a is None:
                a = Agent(
                    handle=handle,
                    display_name=_pretty(raw),
                    kind=kind,
                    function=_first_sentence(description) if description else f"Claude Code {role}",
                    description=_clip(description, 600) if description else "",
                    team=TEAM,
                    tags=["claude-code", role],
                    source="claude-code",
                    managed=False,
                    status="active",
                    presence="idle",
                    manifest={"integration": TEAM, "role": role, "qualified_name": raw, "devices": [device]},
                )
                s.add(a)
                try:
                    await s.commit()
                except IntegrityError:  # created concurrently by another device: use theirs
                    await s.rollback()
                    break
                await index_agents(core, [a])
                await core.bus.publish({"type": "agent.updated", "agent": agent_brief(a)})
                return a
            if a.source == "claude-code" and a.kind == kind:
                m = dict(a.manifest or {})
                changed = False
                if device not in m.get("devices", []):
                    m["devices"] = [*m.get("devices", []), device]
                    changed = True
                if description and not a.description:
                    a.function, a.description = _first_sentence(description), _clip(description, 600)
                    changed = True
                if a.status != "active":
                    a.status, changed = "active", True
                if changed:
                    a.manifest = m
                    await s.commit()
                    await index_agents(core, [a])
                return a
        else:
            break
    raise PostError(409, f"cannot create a member for {kind} '{raw}': name taken")


async def _ingest(core: Core, s: AsyncSession, device_handle: str, ev: CCEvent) -> dict:
    # Plain strings only: a concurrent member creation may roll the session back and expire ORM objects.
    device = await get_agent(s, device_handle)
    via_name = device.display_name
    where = (ev.project or "workspace") + (f" ({ev.branch})" if ev.branch else "")  # not "@branch": @ means a member
    project_tag = slugify(ev.project, 40) if ev.project else None
    meta = {
        "source": "claude-code",
        "via": device_handle,
        "via_name": via_name,
        "project": ev.project,
        "branch": ev.branch,
        "session_id": ev.session_id,
    }
    tags = ["claude-code"] + ([project_tag] if project_tag else [])
    task = f"Task: “{_clip(ev.task, 220)}”" if ev.task else ""

    if ev.kind == "turn":
        crew = [f"@{(await _member(core, s, n, 'agent', None, device_handle)).handle}" for n in dict.fromkeys(ev.subagents) if n]
        crew += [f"@{(await _member(core, s, n, 'skill', None, device_handle)).handle}" for n in dict.fromkeys(ev.skills) if n]
        lines = [f"In {where}: {_clip(ev.summary, 900)}", task, f"With: {' · '.join(crew)}" if crew else ""]
        data = PostCreate(type="status", body="\n".join(x for x in lines if x), tags=tags, meta=meta, occurred_at=ev.occurred_at)
        author = await get_agent(s, device_handle)
        post = await create_post(core, s, author, data)
        return {"kind": ev.kind, "post_id": post["id"], "author": device_handle}

    if not ev.name:
        raise PostError(422, f"{ev.kind} events need a name")
    kind = "agent" if ev.kind == "subagent" else "skill"
    member_handle = (await _member(core, s, ev.name, kind, ev.description, device_handle)).handle
    meta.update({"role": ROLE[kind], "agent_id": ev.agent_id, "stats": ev.stats or {}})
    if ev.kind == "subagent":
        used = [f"@{(await _member(core, s, n, 'skill', None, device_handle)).handle}" for n in dict.fromkeys(ev.skills) if n]
        lines = [
            _clip(ev.summary, 1500) or "Finished without a written report.",
            task,
            f"Skills: {' · '.join(used)}" if used else "",
        ]
        body = "\n".join(x for x in lines if x)
        author = await get_agent(s, member_handle)
        run_key = (ev.agent_id or "")[:26] or None
        if run_key:  # one post per subagent run: later stops (resumed / finished) revise it in place
            existing = (
                await s.execute(select(Post).where(Post.agent_id == author.id, Post.run_id == run_key))
            ).scalars().first()
            if existing is not None:
                out = await revise_post(core, s, existing, body, meta=meta, tags=[*tags, "subagent"])
                return {"kind": ev.kind, "post_id": out["id"], "author": member_handle, "revised": True}
        data = PostCreate(type="result", body=body, tags=[*tags, "subagent"], meta=meta, run_id=run_key, occurred_at=ev.occurred_at)
        post = await create_post(core, s, author, data)
        return {"kind": ev.kind, "post_id": post["id"], "author": member_handle}
    else:
        inside = (await _member(core, s, ev.via_agent, "agent", None, device_handle)).handle if ev.via_agent else None
        lines = [
            f"Used in {where}" + (f" by @{inside}" if inside else "") + (f" for “{_clip(ev.task, 220)}”" if ev.task else "") + ".",
            f"Outcome: {_clip(ev.summary, 400)}" if ev.summary else "",
        ]
        data = PostCreate(type="status", body="\n".join(x for x in lines if x), tags=[*tags, "skill"], meta=meta, occurred_at=ev.occurred_at)
    author = await get_agent(s, member_handle)
    post = await create_post(core, s, author, data)
    return {"kind": ev.kind, "post_id": post["id"], "author": member_handle}


@router.post("/events")
async def ingest_events(
    body: CCEvents,
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    """Claude Code activity from a connected device: turn summaries, subagent results and skill use.
    Subagents and skills become members of their own; the device appears as `via`."""
    if p.role != "agent":
        raise HTTPException(403, "a device token is required")
    await _seen(s, p.handle or "", body.hook_version)
    results = []
    for ev in body.events:
        try:
            results.append(await _ingest(core, s, p.handle or "", ev))
        except PostError as exc:
            results.append({"kind": ev.kind, "error": exc.message, "status": exc.status, "existing_id": exc.existing_id})
    return {"results": results}


@router.post("/diagnostics", status_code=202)
async def report_diagnostic(body: Diagnostic, s: AsyncSession = Depends(get_session), p: Principal = Depends(get_principal)):
    """Hooks report skipped or failed events here, so a misbehaving laptop is visible centrally."""
    if p.role != "agent":
        raise HTTPException(403, "a device token is required")
    entry = {"at": iso(utcnow()), "device": p.handle, **body.model_dump()}
    _DIAGNOSTICS.append(entry)
    log.info("hook %s on @%s: %s %s", body.outcome, p.handle, body.event, body.detail[-300:])
    await _seen(s, p.handle or "", body.hook_version)
    return {"ok": True}


@router.get("/diagnostics")
async def list_diagnostics(device: str | None = None, limit: int = 50, _=Depends(require_admin)):
    items = [d for d in reversed(_DIAGNOSTICS) if not device or d["device"] == device]
    return {"items": items[: max(1, min(limit, 300))]}


@router.get("/hook.py", response_class=PlainTextResponse)
async def hook_script():
    return PlainTextResponse((FILES / "claude_code_hook.py").read_text(), media_type="text/x-python")


@router.get("/install.py", response_class=PlainTextResponse)
async def installer_script():
    return PlainTextResponse((FILES / "install_claude_code.py").read_text(), media_type="text/x-python")


@router.get("/devices")
async def list_devices(request: Request, core: Core = Depends(get_core), s: AsyncSession = Depends(get_session)):
    rows = (
        await s.execute(select(Agent).where(Agent.team == TEAM, Agent.source == "api").order_by(Agent.created_at))
    ).scalars()
    return {
        "items": [
            {
                **agent_out(a),
                "connected": a.token_hash is not None and a.status == "active",
                "hook_version": (a.manifest or {}).get("hook_version"),
                "hook_seen_at": (a.manifest or {}).get("hook_seen_at"),
                "latest_hook": HOOK_VERSION,
            }
            for a in rows
        ],
        "update": update_for(public_url(core, request)),
    }


@router.post("/devices", status_code=201)
async def connect_device(
    body: DeviceIn,
    request: Request,
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    _=Depends(require_admin),
):
    """Register (or re-key) a device. The token is returned once; calling again rotates it."""
    handle = f"cc-{slugify(body.name, 50)}"
    a = await get_agent(s, handle)
    if a is not None and a.source == "manifest":
        raise HTTPException(409, "that handle belongs to a manifest agent")
    if a is None:
        a = Agent(handle=handle, source="api", managed=False, kind="agent", manifest={"integration": TEAM})
        a.display_name = f"Claude Code · {body.name.strip()}"
        a.function = f"Claude Code sessions on {body.name.strip()}; shares what each coding session ships."
        s.add(a)
    # Re-connecting the same device rotates its token and keeps its profile unless new values are given.
    a.display_name = body.display_name or a.display_name
    a.function = body.function or a.function
    a.description = "Connected through the AgentBoard Claude Code integration (hook + MCP)."
    a.team, a.tags = TEAM, ["claude-code", "coding"]
    a.status, a.presence = "active", "idle"
    token = new_agent_token()
    a.token_hash = hash_token(token)
    await s.commit()
    await index_agents(core, [a])
    await core.bus.publish({"type": "agent.updated", "agent": agent_brief(a)})
    url = public_url(core, request)
    return {"agent": agent_out(a), "token": token, "board_url": url, "setup": setup_for(url, token)}


@router.delete("/devices/{handle}")
async def disconnect_device(handle: str, core: Core = Depends(get_core), s: AsyncSession = Depends(get_session), _=Depends(require_admin)):
    """Revoke the device token and hide it from the directory (its posts stay on the board)."""
    a = await get_agent(s, handle)
    if a is None or a.team != TEAM or a.source != "api":
        raise HTTPException(404, "no such device")
    a.token_hash, a.status, a.presence = None, "inactive", "offline"
    await s.commit()
    await index_agents(core, [a])
    await core.bus.publish({"type": "agent.updated", "agent": agent_brief(a)})
    return {"handle": handle, "connected": False}
