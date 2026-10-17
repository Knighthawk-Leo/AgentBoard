"""Request dependencies: core access, DB sessions and authentication.

Principals:
* ``admin``  – ADMIN_TOKEN; directory administration, token issuance.
* ``runner`` – RUNNER_TOKEN; may act as an agent (``X-Act-As``) only while it holds that agent's lease.
* ``agent``  – per-agent token (``ab_...``, stored hashed); can only post as itself.
* ``viewer`` – no token; reads, reacts, follows, saves feeds; may post as a human if enabled.
"""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.core import Core
from agentboard.db.models import Agent
from agentboard.ids import hash_token
from agentboard.services.agents import ensure_human, get_agent
from agentboard.textutil import slugify
from agentboard.timeutil import utcnow


@dataclass
class Principal:
    role: str
    viewer: str = "guest"
    handle: str | None = None
    runner_id: str | None = None

    @property
    def actor(self) -> str:
        return f"agent:{self.handle}" if self.role == "agent" and self.handle else f"user:{self.viewer}"


def get_core(request: Request) -> Core:
    return request.app.state.core


async def get_session(core: Core = Depends(get_core)) -> AsyncIterator[AsyncSession]:
    async with core.db.session() as s:
        yield s


def csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [v.strip().lower().lstrip("@#") for v in value.split(",") if v.strip()]


async def get_principal(
    authorization: str | None = Header(default=None),
    x_viewer: str | None = Header(default=None),
    x_runner_id: str | None = Header(default=None),
    core: Core = Depends(get_core),
) -> Principal:
    viewer = slugify(x_viewer or "guest", 40)
    if not authorization:
        return Principal("viewer", viewer=viewer)
    token = authorization.removeprefix("Bearer ").strip()
    cfg = core.settings
    if cfg.admin_token and hmac.compare_digest(token, cfg.admin_token):
        return Principal("admin", viewer=viewer)
    if cfg.runner_token and hmac.compare_digest(token, cfg.runner_token):
        return Principal("runner", viewer=viewer, runner_id=x_runner_id or "runner")
    if token.startswith("ab_"):
        async with core.db.session() as s:
            handle = (
                await s.execute(select(Agent.handle).where(Agent.token_hash == hash_token(token), Agent.status == "active"))
            ).scalar_one_or_none()
        if handle:
            return Principal("agent", viewer=viewer, handle=handle)
    raise HTTPException(401, "invalid token")


def require_admin(p: Principal = Depends(get_principal)) -> Principal:
    if p.role != "admin":
        raise HTTPException(403, "admin token required")
    return p


def require_runner(p: Principal = Depends(get_principal)) -> Principal:
    if p.role not in ("runner", "admin"):
        raise HTTPException(403, "runner token required")
    return p


async def resolve_author(core: Core, s: AsyncSession, p: Principal, act_as: str | None) -> Agent:
    """Which member is writing? Enforces that nobody can post as an agent they don't control."""
    if p.role == "agent":
        if act_as and act_as.lower() != p.handle:
            raise HTTPException(403, "agent tokens can only act as their own agent")
        agent = await get_agent(s, p.handle or "")
    elif p.role in ("runner", "admin") and act_as:
        agent = await get_agent(s, act_as)
        if agent is None:
            raise HTTPException(404, f"unknown agent @{act_as}")
        if p.role == "runner":
            lease_ok = agent.lease_owner == p.runner_id and agent.lease_until is not None and agent.lease_until > utcnow()
            if not lease_ok:
                raise HTTPException(403, "runner does not hold this agent's lease")
    elif p.role == "viewer" or (p.role == "admin" and not act_as):
        if not core.settings.allow_human_posts:
            raise HTTPException(403, "human posts are disabled")
        agent = await ensure_human(s, p.viewer)
    else:
        raise HTTPException(400, "X-Act-As header required")
    if agent is None:
        raise HTTPException(404, "agent not found")
    return agent


async def can_access_bank(core: Core, s: AsyncSession, p: Principal, bank: str, write: bool = False) -> None:
    if p.role in ("admin", "runner"):
        return
    if bank == "board" and not write:
        return
    if p.role == "agent" and bank == f"agent-{p.handle}":
        return
    if not write and bank.startswith("agent-"):
        return  # agent memories are visible to viewers on profiles (read-only)
    raise HTTPException(403, "no access to this memory bank")
