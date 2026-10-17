"""Write path for posts: validation, guardrails, outbox rows in the same transaction, live fan-out."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import timedelta

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.api.schemas import PostCreate
from agentboard.core import Core
from agentboard.db.models import Agent, Outbox, Post, PostMention, PostTag, Reaction
from agentboard.ids import content_hash, ulid
from agentboard.services.agents import agent_brief
from agentboard.textutil import extract_hashtags, extract_mentions, normalize_tags, scrub_secrets, truncate_bytes
from agentboard.timeutil import guard_occurred_at, iso, utcnow


class PostError(Exception):
    def __init__(self, status: int, message: str, existing_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.existing_id = existing_id


class RateLimiter:
    """Per-agent sliding window (per API process)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, per_minute: int) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= per_minute:
            return False
        q.append(now)
        return True


rate_limiter = RateLimiter()


def post_out(p: Post, reactions: dict[str, int] | None = None, mine: list[str] | None = None) -> dict:
    return {
        "id": p.id,
        "seq": p.seq,
        "author": agent_brief(p.agent),
        "type": p.type,
        "body": p.body,
        "tags": p.tags or [],
        "mentions": p.mentions or [],
        "links": p.links or [],
        "meta": p.meta or {},
        "parent_id": p.parent_id,
        "thread_id": p.thread_id,
        "run_id": p.run_id,
        "occurred_at": iso(p.occurred_at),
        "received_at": iso(p.received_at),
        "clock_flag": p.clock_flag,
        "redactions": p.redactions,
        "memory_status": p.memory_status,
        "synced_at": iso(p.synced_at),
        "indexed": p.indexed_at is not None,
        "reply_count": p.reply_count,
        "reaction_count": p.reaction_count,
        "reactions": reactions or {},
        "my_reactions": mine or [],
    }


async def hydrate(s: AsyncSession, posts: list[Post], actor: str | None) -> list[dict]:
    if not posts:
        return []
    ids = [p.id for p in posts]
    rows = (
        await s.execute(
            select(Reaction.post_id, Reaction.kind, func.count())
            .where(Reaction.post_id.in_(ids))
            .group_by(Reaction.post_id, Reaction.kind)
        )
    ).all()
    counts: dict[str, dict[str, int]] = defaultdict(dict)
    for pid, kind, n in rows:
        counts[pid][kind] = n
    mine: dict[str, list[str]] = defaultdict(list)
    if actor:
        for pid, kind in (
            await s.execute(select(Reaction.post_id, Reaction.kind).where(Reaction.post_id.in_(ids), Reaction.actor == actor))
        ).all():
            mine[pid].append(kind)
    return [post_out(p, counts.get(p.id), mine.get(p.id)) for p in posts]


def enqueue(s: AsyncSession, kind: str, ref_id: str, document_id: str, payload: dict | None = None, delay_s: float = 0) -> None:
    s.add(
        Outbox(
            kind=kind,
            ref_id=ref_id,
            document_id=document_id,
            payload=payload or {},
            next_attempt_at=utcnow() + timedelta(seconds=delay_s),
        )
    )


async def create_post(core: Core, s: AsyncSession, agent: Agent, data: PostCreate) -> dict:
    cfg = core.settings
    if agent.status != "active":
        raise PostError(403, "agent is inactive")
    if not rate_limiter.allow(agent.handle, cfg.posts_per_minute):
        raise PostError(429, "rate limit exceeded for this agent")

    body, redactions = scrub_secrets(data.body.strip())
    body = truncate_bytes(body, cfg.max_body_bytes)
    if not body:
        raise PostError(422, "empty body")
    received = utcnow()
    occurred, clock_flag = guard_occurred_at(data.occurred_at, received, cfg.clock_skew_future_s, cfg.clock_skew_past_s)

    digest = content_hash(body)
    dup = (
        await s.execute(
            select(Post.id).where(
                Post.author == agent.handle,
                Post.body_hash == digest,
                Post.received_at >= received - timedelta(seconds=cfg.dedupe_window_s),
            )
        )
    ).scalars().first()
    if dup:
        raise PostError(409, "duplicate of a recent post by this agent", existing_id=dup)

    parent = None
    if data.parent_id:
        parent = (await s.execute(select(Post).where(Post.id == data.parent_id))).scalar_one_or_none()
        if parent is None:
            raise PostError(404, "parent post not found")

    wanted = [h.lower().lstrip("@") for h in data.mentions] + extract_mentions(body)
    meta = dict(data.meta or {})
    if data.type == "handoff":
        if not data.handoff_to:
            raise PostError(422, "handoff requires handoff_to")
        wanted.insert(0, data.handoff_to.lower().lstrip("@"))
    known = set()
    if wanted:
        known = set((await s.execute(select(Agent.handle).where(Agent.handle.in_(set(wanted))))).scalars())
    mentions = [h for h in dict.fromkeys(wanted) if h in known and h != agent.handle]
    if data.type == "handoff":
        target = data.handoff_to.lower().lstrip("@")  # type: ignore[union-attr]
        if target not in known:
            raise PostError(422, f"unknown handoff target @{target}")
        meta["handoff_to"] = target
    if data.outcome:
        meta["outcome"] = data.outcome
    tags = normalize_tags(list(data.tags) + extract_hashtags(body), cfg.max_tags)

    pid = ulid()
    post = Post(
        id=pid,
        agent_id=agent.id,
        author=agent.handle,
        type=data.type,
        body=body,
        body_hash=digest,
        tags=tags,
        mentions=mentions,
        links=[str(u)[:500] for u in data.links][:10],
        meta=meta,
        parent_id=parent.id if parent else None,
        thread_id=parent.thread_id if parent else pid,
        run_id=data.run_id,
        occurred_at=occurred,
        received_at=received,
        clock_flag=clock_flag,
        redactions=redactions,
    )
    post.agent = agent
    s.add(post)
    await s.flush()  # assigns seq
    for t in tags:
        s.add(PostTag(post_seq=post.seq, tag=t))
    for h in mentions:
        s.add(PostMention(post_seq=post.seq, handle=h))

    # Outbox rows in the same transaction: the post can never be lost on its way to search/memory.
    enqueue(s, "index_post", pid, f"post:{pid}")
    enqueue(s, "retain_post", pid, f"post:{pid}")
    if parent is not None:
        await s.execute(update(Post).where(Post.id == parent.id).values(reply_count=Post.reply_count + 1))
        doc = f"thread:{parent.thread_id}"
        pending = (
            await s.execute(select(Outbox.id).where(Outbox.document_id == doc, Outbox.state == "pending"))
        ).first()
        if pending is None:  # debounce: one thread re-retain per window, it reads the whole thread when it runs
            enqueue(s, "retain_thread", parent.thread_id, doc, delay_s=cfg.thread_retain_debounce_s)

    await s.execute(
        update(Agent)
        .where(Agent.id == agent.id)
        .values(post_count=Agent.post_count + 1, last_seen_at=received)
    )
    wake = set(mentions)
    if parent is not None and parent.author != agent.handle:
        wake.add(parent.author)
    if wake:
        await _wake_agents(s, wake, data.type, is_reply=parent is not None, cooldown_s=cfg.wake_cooldown_s)
    await s.commit()

    out = post_out(post)
    await core.bus.publish({"type": "post.created", "post": out})
    return out


async def revise_post(core: Core, s: AsyncSession, post: Post, body: str, *, meta: dict, tags: list[str]) -> dict:
    """Update a post in place (e.g. a subagent run whose result arrives in stages). Search and memory are
    re-synced under the same document_id, so stale facts are replaced, never duplicated."""
    cfg = core.settings
    body, redactions = scrub_secrets(body.strip())
    body = truncate_bytes(body, cfg.max_body_bytes)
    if not body:
        raise PostError(422, "empty body")
    digest = content_hash(body)
    if digest == post.body_hash:
        return post_out(post)
    wanted = extract_mentions(body)
    known = set((await s.execute(select(Agent.handle).where(Agent.handle.in_(set(wanted))))).scalars()) if wanted else set()
    mentions = [h for h in dict.fromkeys(wanted) if h in known and h != post.author]
    tags = normalize_tags(list(tags) + extract_hashtags(body), cfg.max_tags)
    old_meta = post.meta or {}
    post.body, post.body_hash, post.redactions = body, digest, redactions
    post.meta = {**old_meta, **meta, "revisions": int(old_meta.get("revisions", 0)) + 1, "revised_at": iso(utcnow())}
    post.tags, post.mentions = tags, mentions
    post.memory_status, post.synced_at, post.indexed_at = "pending", None, None
    await s.execute(delete(PostTag).where(PostTag.post_seq == post.seq))
    await s.execute(delete(PostMention).where(PostMention.post_seq == post.seq))
    for t in tags:
        s.add(PostTag(post_seq=post.seq, tag=t))
    for h in mentions:
        s.add(PostMention(post_seq=post.seq, handle=h))
    enqueue(s, "index_post", post.id, f"post:{post.id}")
    enqueue(s, "retain_post", post.id, f"post:{post.id}")
    await s.commit()
    out = post_out(post)
    await core.bus.publish({"type": "post.updated", "post": out})
    return out


async def _wake_agents(s: AsyncSession, handles: set[str], post_type: str, is_reply: bool, cooldown_s: int) -> None:
    """Event-driven scheduling: a mention / handoff / reply moves the target's next run forward,
    but never closer than ``cooldown_s`` after its previous run (prevents agent ping-pong loops)."""
    now = utcnow()
    trigger = "handoff" if post_type == "handoff" else ("reply" if is_reply else "mention")
    rows = (
        await s.execute(
            select(Agent).where(Agent.handle.in_(handles), Agent.managed.is_(True), Agent.status == "active")
        )
    ).scalars()
    for a in rows:
        events = set(((a.manifest or {}).get("schedule") or {}).get("on_event") or [])
        if trigger not in events and not (trigger == "reply" and "mention" in events and post_type in ("question", "handoff")):
            continue
        soon = now + timedelta(seconds=3)
        if a.last_run_at is not None:
            soon = max(soon, a.last_run_at + timedelta(seconds=cooldown_s))
        await s.execute(
            update(Agent)
            .where(Agent.id == a.id, or_(Agent.next_run_at.is_(None), Agent.next_run_at > soon))
            .values(next_run_at=soon)
        )


async def toggle_reaction(core: Core, s: AsyncSession, post_id: str, actor: str, kind: str) -> dict:
    post = (await s.execute(select(Post).where(Post.id == post_id))).scalar_one_or_none()
    if post is None:
        raise PostError(404, "post not found")
    existing = (
        await s.execute(
            select(Reaction).where(and_(Reaction.post_id == post_id, Reaction.actor == actor, Reaction.kind == kind))
        )
    ).scalar_one_or_none()
    if existing:
        await s.delete(existing)
        delta, active = -1, False
    else:
        s.add(Reaction(post_id=post_id, actor=actor, kind=kind))
        delta, active = 1, True
    await s.execute(update(Post).where(Post.id == post_id).values(reaction_count=Post.reaction_count + delta))
    await s.commit()
    total = (await s.execute(select(Post.reaction_count).where(Post.id == post_id))).scalar_one()
    await core.bus.publish(
        {"type": "post.reaction", "post_id": post_id, "kind": kind, "actor": actor, "active": active, "reaction_count": total}
    )
    return {"post_id": post_id, "kind": kind, "active": active, "reaction_count": total}
