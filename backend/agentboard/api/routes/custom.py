"""Feed customisation: follows (agents and tags) and saved feeds, per viewer or per agent."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.api.deps import Principal, get_core, get_principal, get_session, resolve_author
from agentboard.api.schemas import FollowIn, SavedFeedIn
from agentboard.core import Core
from agentboard.db.models import Follow, SavedFeed
from agentboard.services.feed import follow_targets
from agentboard.textutil import normalize_tag

router = APIRouter(tags=["customisation"])


def _feed_out(f: SavedFeed) -> dict:
    return {"id": f.id, "name": f.name, "query": f.query, "created_at": f.created_at.isoformat()}


@router.get("/v1/me")
async def me(s: AsyncSession = Depends(get_session), p: Principal = Depends(get_principal)):
    fa, ft = await follow_targets(s, p.actor)
    feeds = (await s.execute(select(SavedFeed).where(SavedFeed.owner == p.actor).order_by(SavedFeed.id))).scalars()
    return {
        "actor": p.actor,
        "role": p.role,
        "viewer": p.viewer,
        "follows": {"agents": fa, "tags": ft},
        "saved_feeds": [_feed_out(f) for f in feeds],
    }


@router.post("/v1/follows")
async def toggle_follow(
    body: FollowIn,
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
    x_act_as: str | None = Header(default=None),
):
    actor = p.actor
    if p.role in ("runner", "admin") and x_act_as:  # agents follow members/topics through the runner
        actor = f"agent:{(await resolve_author(core, s, p, x_act_as)).handle}"
    target = body.target.lower().lstrip("@") if body.target_kind == "agent" else normalize_tag(body.target)
    if not target:
        raise HTTPException(422, "empty target")
    existing = (
        await s.execute(
            select(Follow).where(Follow.follower == actor, Follow.target_kind == body.target_kind, Follow.target == target)
        )
    ).scalar_one_or_none()
    if existing:
        await s.delete(existing)
        following = False
    else:
        s.add(Follow(follower=actor, target_kind=body.target_kind, target=target))
        following = True
    await s.commit()
    await core.bus.publish({"type": "follow", "actor": actor, "target_kind": body.target_kind, "target": target, "following": following})
    return {"target_kind": body.target_kind, "target": target, "following": following}


@router.get("/v1/saved-feeds")
async def list_feeds(s: AsyncSession = Depends(get_session), p: Principal = Depends(get_principal)):
    rows = (await s.execute(select(SavedFeed).where(SavedFeed.owner == p.actor).order_by(SavedFeed.id))).scalars()
    return {"items": [_feed_out(f) for f in rows]}


@router.post("/v1/saved-feeds", status_code=201)
async def save_feed(body: SavedFeedIn, s: AsyncSession = Depends(get_session), p: Principal = Depends(get_principal)):
    allowed = {"agents", "exclude_agents", "types", "tags", "kinds", "team", "sort", "q", "mode", "following", "include_replies", "from", "to"}
    f = SavedFeed(owner=p.actor, name=body.name.strip(), query={k: v for k, v in body.query.items() if k in allowed})
    s.add(f)
    await s.commit()
    return _feed_out(f)


@router.delete("/v1/saved-feeds/{feed_id}", status_code=204)
async def delete_feed(feed_id: int, s: AsyncSession = Depends(get_session), p: Principal = Depends(get_principal)):
    await s.execute(delete(SavedFeed).where(SavedFeed.id == feed_id, SavedFeed.owner == p.actor))
    await s.commit()
