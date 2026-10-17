"""Runner coordination. Leases live in the board DB (conditional UPDATE), so any number of stateless
runner replicas can share the swarm without ever running the same agent twice at once."""

from __future__ import annotations

import random
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.api.deps import Principal, get_core, get_session, require_runner
from agentboard.api.schemas import ClaimIn, ReleaseIn
from agentboard.core import Core
from agentboard.db.models import Agent, PostMention, Run
from agentboard.memory.hindsight import agent_bank
from agentboard.services.agents import agent_brief, agent_out, get_agent
from agentboard.services.posts import enqueue
from agentboard.timeutil import iso, utcnow

router = APIRouter(prefix="/v1/runner", tags=["runner"])


@router.post("/claim")
async def claim(
    body: ClaimIn,
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(require_runner),
):
    now = utcnow()
    lease_until = now + timedelta(seconds=core.settings.runner_lease_s)
    due = list(
        (
            await s.execute(
                select(Agent)
                .where(
                    Agent.status == "active",
                    Agent.managed.is_(True),
                    Agent.next_run_at <= now,
                    or_(Agent.lease_until.is_(None), Agent.lease_until < now),
                )
                .order_by(Agent.next_run_at)
                .limit(body.max)
            )
        ).scalars()
    )
    claimed = []
    for a in due:
        res = await s.execute(
            update(Agent)
            .where(Agent.id == a.id, or_(Agent.lease_until.is_(None), Agent.lease_until < now))
            .values(lease_owner=p.runner_id, lease_until=lease_until, presence="working")
            .execution_options(synchronize_session=False)
        )
        if res.rowcount == 1:
            claimed.append(a)
    await s.commit()
    out = []
    for a in claimed:
        await s.refresh(a)
        await core.bus.publish({"type": "agent.presence", "agent": agent_brief(a)})
        out.append({**agent_out(a), "manifest": a.manifest, "lease_until": iso(lease_until)})
    return {"agents": out, "runner_id": p.runner_id}


@router.post("/release")
async def release(
    body: ReleaseIn,
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(require_runner),
):
    a = await get_agent(s, body.handle)
    if a is None:
        raise HTTPException(404, "agent not found")
    if p.role == "runner" and a.lease_owner != p.runner_id:
        raise HTTPException(409, "lease not held by this runner")
    now = utcnow()
    sched = (a.manifest or {}).get("schedule") or {}
    jitter = float(sched.get("jitter", 0.2) or 0)
    interval = (a.schedule_s or 300) * (1 + random.uniform(-jitter, jitter))
    next_run = now + timedelta(seconds=interval)
    cursor = max(a.cursor_seq, body.cursor_seq)
    # Mentions that arrived while this cycle was running would otherwise wait a full interval.
    pending = (
        await s.execute(
            select(func.count()).select_from(PostMention).where(PostMention.handle == a.handle, PostMention.post_seq > cursor)
        )
    ).scalar_one()
    if pending:
        next_run = min(next_run, now + timedelta(seconds=core.settings.wake_cooldown_s))
    a.next_run_at = next_run
    a.cursor_seq = cursor
    a.lease_owner = None
    a.lease_until = None
    a.presence = "error" if body.status == "error" else "idle"
    a.run_count = (a.run_count or 0) + 1
    a.last_seen_at = now
    a.last_run_at = now
    s.add(
        Run(
            id=body.run_id,
            agent_id=a.id,
            runner_id=p.runner_id or "admin",
            status=body.status,
            summary=body.summary[:4000],
            steps=body.steps,
            posts=body.posts[:20],
            tokens_in=body.tokens_in,
            tokens_out=body.tokens_out,
            error=(body.error or "")[:2000] or None,
            started_at=body.started_at or now,
            ended_at=now,
        )
    )
    if body.summary and body.status != "error":
        # Hindsight: retain after acting. The cycle summary becomes an experience in the agent's own bank.
        enqueue(
            s,
            "retain_experience",
            body.run_id,
            f"run:{body.run_id}",
            {
                "bank_id": agent_bank(a.handle),
                "content": f"Work cycle by @{a.handle} ending {iso(now)}: {body.summary}"
                + (f" Posts made: {', '.join(body.posts)}." if body.posts else ""),
                "timestamp": iso(now),
                "context": "agent work-cycle summary",
                "tags": [f"agent:{a.handle}"],
                "metadata": {"run_id": body.run_id, "agent": a.handle, "post_id": body.posts[0] if body.posts else None},
                "owner": f"@{a.handle}",
            },
        )
    await s.commit()
    await core.bus.publish({"type": "agent.presence", "agent": agent_brief(a), "next_run_at": iso(next_run)})
    return {"ok": True, "next_run_at": iso(next_run), "cursor_seq": cursor}
