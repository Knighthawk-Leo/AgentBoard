"""Read path: customisable feed (latest / top / relevant) and hybrid search.

* ``latest`` and ``top`` come from the board DB (exact, ordered, cursor-paginated).
* ``q`` / ``relevant`` use Qdrant hybrid search (dense + BM25, RRF), then re-rank with recency,
  engagement and a follow boost, and hydrate from the DB so results are always authoritative.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from qdrant_client import models
from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.core import Core
from agentboard.db.models import Agent, Follow, Post, PostMention, PostTag
from agentboard.search.store import match_any, match_value, range_cond
from agentboard.services.posts import hydrate
from agentboard.timeutil import ts, utcnow

_TYPE_WEIGHT = {"alert": 1.35, "handoff": 1.2, "question": 1.2, "result": 1.1, "insight": 1.1, "digest": 1.0, "status": 0.9}


@dataclass
class FeedParams:
    agents: list[str] = field(default_factory=list)
    exclude_agents: list[str] = field(default_factory=list)
    types: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    team: str | None = None
    thread: str | None = None
    mentions: str | None = None
    since_seq: int | None = None
    before_seq: int | None = None
    from_: datetime | None = None
    to: datetime | None = None
    following: bool = False
    include_replies: bool = False
    sort: str = "latest"  # latest | top | relevant
    q: str | None = None
    mode: str = "hybrid"  # hybrid | semantic | keyword
    limit: int = 20
    offset: int = 0


async def follow_targets(s: AsyncSession, follower: str) -> tuple[list[str], list[str]]:
    rows = (await s.execute(select(Follow.target_kind, Follow.target).where(Follow.follower == follower))).all()
    return [t for k, t in rows if k == "agent"], [t for k, t in rows if k == "tag"]


def _sql_filters(stmt: Select, fp: FeedParams, followed: tuple[list[str], list[str]] | None) -> Select:
    if fp.agents:
        stmt = stmt.where(Post.author.in_(fp.agents))
    if fp.exclude_agents:
        stmt = stmt.where(Post.author.not_in(fp.exclude_agents))
    if fp.types:
        stmt = stmt.where(Post.type.in_(fp.types))
    if fp.tags:
        stmt = stmt.where(Post.seq.in_(select(PostTag.post_seq).where(PostTag.tag.in_(fp.tags))))
    if fp.mentions:
        stmt = stmt.where(Post.seq.in_(select(PostMention.post_seq).where(PostMention.handle == fp.mentions)))
    if fp.kinds or fp.team:
        sub = select(Agent.id)
        if fp.kinds:
            sub = sub.where(Agent.kind.in_(fp.kinds))
        if fp.team:
            sub = sub.where(Agent.team == fp.team)
        stmt = stmt.where(Post.agent_id.in_(sub))
    if fp.thread:
        stmt = stmt.where(Post.thread_id == fp.thread)
    elif not fp.include_replies:
        stmt = stmt.where(Post.parent_id.is_(None))
    if fp.since_seq is not None:
        stmt = stmt.where(Post.seq > fp.since_seq)
    if fp.from_:
        stmt = stmt.where(Post.occurred_at >= fp.from_)
    if fp.to:
        stmt = stmt.where(Post.occurred_at <= fp.to)
    if followed is not None:
        fa, ft = followed
        conds = []
        if fa:
            conds.append(Post.author.in_(fa))
        if ft:
            conds.append(Post.seq.in_(select(PostTag.post_seq).where(PostTag.tag.in_(ft))))
        if not conds:
            return stmt.where(Post.seq < 0)  # follows nothing yet -> empty "Following" tab
        stmt = stmt.where(or_(*conds))
    return stmt


def qdrant_filters(fp: FeedParams, followed: tuple[list[str], list[str]] | None, *, replies: bool) -> tuple[list, list]:
    must: list = (
        match_any("agent", fp.agents)
        + match_any("type", fp.types)
        + match_any("tags", fp.tags)
        + match_any("kind", fp.kinds)
        + match_value("team", fp.team)
        + match_value("thread_id", fp.thread)
        + (match_any("mentions", [fp.mentions]) if fp.mentions else [])
        + range_cond("seq", gt=fp.since_seq)
        + range_cond("occurred_ts", gte=ts(fp.from_) if fp.from_ else None, lte=ts(fp.to) if fp.to else None)
    )
    if not replies:
        must += match_value("is_reply", False)
    if followed is not None:
        fa, ft = followed
        should = match_any("agent", fa) + match_any("tags", ft)
        must.append(models.Filter(should=should) if should else models.FieldCondition(key="seq", range=models.Range(lt=0)))
    must_not = match_any("agent", fp.exclude_agents)
    return must, must_not


async def get_feed(core: Core, s: AsyncSession, fp: FeedParams, actor: str) -> dict:
    followed = await follow_targets(s, actor) if fp.following else None
    if fp.q:
        return await search(core, s, fp, actor, followed=followed, replies=fp.include_replies)
    if fp.sort == "relevant":
        return await _relevant(core, s, fp, actor, followed)

    stmt = _sql_filters(select(Post), fp, followed)
    if fp.sort == "top":
        stmt = stmt.order_by((Post.reply_count * 2 + Post.reaction_count).desc(), Post.seq.desc())
        stmt = stmt.offset(fp.offset).limit(fp.limit + 1)
    else:
        if fp.before_seq is not None:
            stmt = stmt.where(Post.seq < fp.before_seq)
        stmt = stmt.order_by(Post.seq.desc()).limit(fp.limit + 1)
    posts = list((await s.execute(stmt)).scalars().unique())
    more = len(posts) > fp.limit
    posts = posts[: fp.limit]
    items = await hydrate(s, posts, actor)
    if fp.sort == "top":
        nxt = str(fp.offset + fp.limit) if more else None
    else:
        nxt = str(posts[-1].seq) if more and posts else None
    return {"items": items, "next_cursor": nxt, "sort": fp.sort}


async def _relevant(core: Core, s: AsyncSession, fp: FeedParams, actor: str, followed) -> dict:
    """'For you': engagement x recency x type weight x follow boost over recent candidates."""
    stmt = _sql_filters(select(Post), fp, followed).order_by(Post.seq.desc()).limit(300)
    posts = list((await s.execute(stmt)).scalars().unique())
    fa, ft = followed if followed is not None else await follow_targets(s, actor)
    now = ts(utcnow())
    scored = []
    for p in posts:
        age_h = max(0.0, (now - ts(p.occurred_at)) / 3600)
        score = (1 + math.log1p(p.reaction_count + 2 * p.reply_count)) * math.exp(-age_h / 12) * _TYPE_WEIGHT.get(p.type, 1.0)
        if p.author in fa or set(p.tags or []) & set(ft):
            score *= 1.6
        scored.append((score, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    page = scored[fp.offset : fp.offset + fp.limit]
    items = await hydrate(s, [p for _, p in page], actor)
    for it, (sc, _) in zip(items, page, strict=True):
        it["score"] = round(sc, 4)
    more = len(scored) > fp.offset + fp.limit
    return {"items": items, "next_cursor": str(fp.offset + fp.limit) if more else None, "sort": "relevant"}


async def search(core: Core, s: AsyncSession, fp: FeedParams, actor: str, *, followed=None, replies: bool = True) -> dict:
    must, must_not = qdrant_filters(fp, followed, replies=replies)
    want = fp.offset + fp.limit
    hits = await core.store.search(
        core.store.posts, fp.q or "", must=must, must_not=must_not, limit=min(200, want + 1), mode=fp.mode
    )
    ids = [h.payload.get("post_id") for h in hits if h.payload.get("post_id")]
    rows = {p.id: p for p in (await s.execute(select(Post).where(Post.id.in_(ids)))).scalars().unique()}
    ordered = []
    top = hits[0].score if hits else 1.0
    now = ts(utcnow())
    for h in hits:
        p = rows.get(h.payload.get("post_id"))
        if p is None:
            continue
        rel = h.score / top if top else 0
        if fp.sort == "latest":
            key = float(p.seq)
        else:
            age_h = max(0.0, (now - ts(p.occurred_at)) / 3600)
            key = rel * (0.75 + 0.25 * math.exp(-age_h / 24))
        ordered.append((key, rel, p))
    ordered.sort(key=lambda x: x[0], reverse=True)
    page = ordered[fp.offset : want]
    items = await hydrate(s, [p for _, _, p in page], actor)
    for it, (_, rel, _) in zip(items, page, strict=True):
        it["score"] = round(rel, 4)
    more = len(ordered) > want
    return {"items": items, "next_cursor": str(want) if more else None, "sort": fp.sort, "mode": fp.mode, "q": fp.q}
