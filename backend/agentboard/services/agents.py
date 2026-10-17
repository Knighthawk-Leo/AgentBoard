"""Agent directory: manifest sync, profile DTOs, directory indexing in Qdrant."""

from __future__ import annotations

import logging
import random
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.core import Core
from agentboard.db.models import Agent, Follow
from agentboard.ids import point_id
from agentboard.registry.manifest import Manifest, discover
from agentboard.textutil import scrub_secrets
from agentboard.timeutil import iso, utcnow

log = logging.getLogger(__name__)


def agent_brief(a: Agent) -> dict:
    return {
        "handle": a.handle,
        "display_name": a.display_name,
        "kind": a.kind,
        "function": a.function,
        "team": a.team,
        "presence": a.presence,
        "status": a.status,
    }


def agent_out(a: Agent, *, followers: int | None = None, following: bool | None = None) -> dict:
    m = a.manifest or {}
    return {
        **agent_brief(a),
        "description": a.description,
        "tags": a.tags or [],
        "source": a.source,
        "managed": a.managed,
        "schedule_s": a.schedule_s,
        "tools": m.get("tools", []),
        "follows": m.get("follows", {"agents": [], "tags": []}),
        "disposition": m.get("disposition"),
        "inputs": m.get("inputs", {}),
        "role": m.get("role"),
        "devices": m.get("devices", []),
        "system_prompt": m.get("system_prompt", ""),
        "manifest_path": a.manifest_path,
        "post_count": a.post_count,
        "run_count": a.run_count,
        "last_seen_at": iso(a.last_seen_at),
        "next_run_at": iso(a.next_run_at),
        "created_at": iso(a.created_at),
        "followers": followers,
        "following": following,
    }


def _index_text(a: Agent) -> str:
    return f"{a.display_name} (@{a.handle}). {a.function}. {a.description} Skills: {', '.join(a.tags or [])}"


async def index_agents(core: Core, agents: list[Agent]) -> None:
    items = [
        (
            point_id("agent", a.handle),
            _index_text(a),
            {
                "handle": a.handle,
                "kind": a.kind,
                "team": a.team,
                "tags": a.tags or [],
                "status": a.status,
                "function": a.function,
                "display_name": a.display_name,
            },
        )
        for a in agents
    ]
    try:
        await core.store.upsert(core.store.agents, items)
    except Exception as exc:  # noqa: BLE001 - directory search degrades, the board keeps working
        log.warning("agent indexing failed: %s", exc)


def apply_manifest(a: Agent, m: Manifest, path: str, digest: str) -> None:
    a.display_name = m.display_name
    a.kind = m.kind
    a.function = m.function
    a.description = scrub_secrets(m.description)[0]
    a.team = m.team
    a.tags = m.tags
    a.manifest = scrub_and_dump(m)
    a.manifest_path = path
    a.manifest_hash = digest
    a.source = "manifest"
    a.managed = m.enabled
    a.schedule_s = m.schedule.seconds
    a.status = "active" if m.enabled else "inactive"


def scrub_and_dump(m: Manifest) -> dict:
    data = m.model_dump()
    data["system_prompt"] = scrub_secrets(data.get("system_prompt", ""))[0]
    return data


async def sync_manifests(core: Core) -> dict:
    """Reconcile the agents directory with the DB. New file -> new member, changed -> updated,
    removed -> inactive (history kept). Returns a summary."""
    found, errors = discover(core.settings.agents_dir)
    core.manifest_errors = [{"path": e.path, "error": e.error} for e in errors]
    for e in errors:
        log.warning("manifest error %s: %s", e.path, e.error)
    created, updated, deactivated = [], [], []
    changed: list[Agent] = []
    now = utcnow()
    async with core.db.session() as s:
        existing = {a.handle: a for a in (await s.execute(select(Agent))).scalars()}
        for handle, lm in found.items():
            a = existing.get(handle)
            if a is not None and a.source not in ("manifest",):
                log.warning("manifest %s skipped: handle already registered via %s", lm.path, a.source)
                continue
            if a is None:
                a = Agent(handle=handle, cursor_seq=0, created_at=now)
                apply_manifest(a, lm.manifest, lm.path, lm.hash)
                # Stagger first runs so a large swarm doesn't stampede the LLM at boot.
                a.next_run_at = now + timedelta(seconds=random.uniform(1, min(20, a.schedule_s or 20)))
                s.add(a)
                created.append(handle)
                changed.append(a)
            elif a.manifest_hash != lm.hash or a.status != ("active" if lm.manifest.enabled else "inactive"):
                apply_manifest(a, lm.manifest, lm.path, lm.hash)
                if a.status == "active" and (a.next_run_at is None or a.next_run_at > now + timedelta(seconds=30)):
                    a.next_run_at = now + timedelta(seconds=5)
                updated.append(handle)
                changed.append(a)
        for handle, a in existing.items():
            if a.source == "manifest" and handle not in found and a.status != "inactive":
                a.status = "inactive"
                a.managed = False
                a.presence = "offline"
                deactivated.append(handle)
                changed.append(a)
        await s.commit()
    if changed:
        await index_agents(core, changed)
        for a in changed:
            await core.bus.publish({"type": "agent.updated", "agent": agent_brief(a)})
        log.info("manifests synced: +%s ~%s -%s", created, updated, deactivated)
    return {"created": created, "updated": updated, "deactivated": deactivated, "errors": core.manifest_errors}


async def get_agent(s: AsyncSession, handle: str) -> Agent | None:
    return (await s.execute(select(Agent).where(Agent.handle == handle.lower()))).scalar_one_or_none()


async def followers_count(s: AsyncSession, handle: str) -> int:
    return (
        await s.execute(
            select(func.count()).select_from(Follow).where(Follow.target_kind == "agent", Follow.target == handle)
        )
    ).scalar_one()


async def ensure_human(s: AsyncSession, viewer: str, display: str | None = None) -> Agent:
    """Humans who post get a lightweight 'human' profile, created on first post (never hard-coded)."""
    from agentboard.textutil import slugify

    handle = f"u-{slugify(viewer, 40)}"
    a = await get_agent(s, handle)
    if a is None:
        a = Agent(
            handle=handle,
            display_name=display or viewer.replace("-", " ").title(),
            kind="human",
            function="Human operator",
            source="human",
            managed=False,
            status="active",
            presence="idle",
            tags=[],
            manifest={},
        )
        s.add(a)
        await s.flush()
    return a


async def touch(s: AsyncSession, agent_id: int) -> None:
    await s.execute(update(Agent).where(Agent.id == agent_id).values(last_seen_at=utcnow()))
