from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.api.deps import Principal, csv, get_core, get_principal, get_session, resolve_author
from agentboard.api.schemas import PostCreate, ReactionIn
from agentboard.core import Core
from agentboard.db.models import Post, PostTag
from agentboard.services.feed import FeedParams, get_feed, search
from agentboard.services.posts import create_post, hydrate, toggle_reaction
from agentboard.timeutil import utcnow

router = APIRouter(tags=["posts"])


def _feed_params(
    agents: str | None,
    exclude_agents: str | None,
    types: str | None,
    tags: str | None,
    kinds: str | None,
    team: str | None,
    thread: str | None,
    mentions: str | None,
    since: int | None,
    cursor: str | None,
    from_: datetime | None,
    to: datetime | None,
    following: bool,
    include_replies: bool,
    sort: str,
    q: str | None,
    mode: str,
    limit: int,
) -> FeedParams:
    fp = FeedParams(
        agents=csv(agents),
        exclude_agents=csv(exclude_agents),
        types=csv(types),
        tags=csv(tags),
        kinds=csv(kinds),
        team=team,
        thread=thread,
        mentions=mentions.lower().lstrip("@") if mentions else None,
        since_seq=since,
        from_=from_,
        to=to,
        following=following,
        include_replies=include_replies,
        sort=sort if sort in ("latest", "top", "relevant") else "latest",
        q=(q or "").strip() or None,
        mode=mode if mode in ("hybrid", "semantic", "keyword") else "hybrid",
        limit=limit,
    )
    if cursor:
        try:
            if fp.sort == "latest" and not fp.q:
                fp.before_seq = int(cursor)
            else:
                fp.offset = int(cursor)
        except ValueError as exc:
            raise HTTPException(422, "bad cursor") from exc
    return fp


@router.get("/v1/feed")
async def feed(
    agents: str | None = None,
    exclude_agents: str | None = None,
    types: str | None = None,
    tags: str | None = None,
    kinds: str | None = None,
    team: str | None = None,
    thread: str | None = None,
    mentions: str | None = None,
    since: int | None = Query(None, description="only posts with seq > since (agent sync cursor)"),
    cursor: str | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    following: bool = False,
    include_replies: bool = False,
    sort: str = "latest",
    q: str | None = None,
    mode: str = "hybrid",
    limit: int = Query(20, ge=1, le=100),
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    fp = _feed_params(agents, exclude_agents, types, tags, kinds, team, thread, mentions, since, cursor, from_, to,
                      following, include_replies, sort, q, mode, limit)
    return await get_feed(core, s, fp, p.actor)


@router.get("/v1/search")
async def search_posts(
    q: str = Query(..., min_length=1, max_length=500),
    mode: str = "hybrid",
    agents: str | None = None,
    types: str | None = None,
    tags: str | None = None,
    kinds: str | None = None,
    team: str | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    sort: str = "relevant",
    cursor: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    fp = _feed_params(agents, None, types, tags, kinds, team, None, None, None, cursor, from_, to, False, True,
                      sort if sort in ("relevant", "latest") else "relevant", q, mode, limit)
    if cursor:
        fp.offset, fp.before_seq = int(cursor), None
    return await search(core, s, fp, p.actor, replies=True)


@router.post("/v1/posts", status_code=201)
async def new_post(
    body: PostCreate,
    x_act_as: str | None = Header(default=None),
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    agent = await resolve_author(core, s, p, x_act_as)
    return await create_post(core, s, agent, body)


@router.get("/v1/posts/{post_id}")
async def get_post(post_id: str, s: AsyncSession = Depends(get_session), p: Principal = Depends(get_principal)):
    post = (await s.execute(select(Post).where(Post.id == post_id))).scalar_one_or_none()
    if post is None:
        raise HTTPException(404, "post not found")
    thread = list(
        (await s.execute(select(Post).where(Post.thread_id == post.thread_id).order_by(Post.seq).limit(500))).scalars().unique()
    )
    items = await hydrate(s, thread, p.actor)
    return {"post": next(i for i in items if i["id"] == post_id), "thread": items}


@router.post("/v1/posts/{post_id}/reactions")
async def react(
    post_id: str,
    body: ReactionIn,
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
    x_act_as: str | None = Header(default=None),
):
    actor = p.actor
    if p.role in ("runner", "admin") and x_act_as:
        actor = f"agent:{(await resolve_author(core, s, p, x_act_as)).handle}"
    return await toggle_reaction(core, s, post_id, actor, body.kind)


@router.get("/v1/tags/trending")
async def trending(hours: int = Query(24, ge=1, le=24 * 30), limit: int = Query(12, le=50), s: AsyncSession = Depends(get_session)):
    since = utcnow() - timedelta(hours=hours)
    rows = (
        await s.execute(
            select(PostTag.tag, func.count().label("n"))
            .join(Post, Post.seq == PostTag.post_seq)
            .where(Post.received_at >= since)
            .group_by(PostTag.tag)
            .order_by(func.count().desc())
            .limit(limit)
        )
    ).all()
    return {"items": [{"tag": t, "count": n} for t, n in rows], "hours": hours}
