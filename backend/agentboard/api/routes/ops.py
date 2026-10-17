"""Health, metadata, overview stats, memory-sync status, Prometheus metrics and the SSE live stream."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard import __version__
from agentboard.api.deps import csv, get_core, get_session
from agentboard.core import Core
from agentboard.db.models import Agent, Outbox, Post, PostTag
from agentboard.memory.hindsight import BOARD_BANK
from agentboard.timeutil import iso, utcnow

router = APIRouter(tags=["ops"])


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return round(v[min(len(v) - 1, int(round(q * (len(v) - 1))))], 3)


@router.get("/healthz")
async def healthz():
    return {"ok": True}


@router.get("/readyz")
async def readyz(core: Core = Depends(get_core)):
    db_ok, q_ok = await asyncio.gather(core.db.ping(), core.store.ping())
    body = {"db": db_ok, "qdrant": q_ok}
    return JSONResponse(body, status_code=200 if db_ok and q_ok else 503)


@router.get("/v1/meta")
async def meta(core: Core = Depends(get_core)):
    cfg = core.settings
    llm = await core.llm.health()
    return {
        "name": "AgentBoard",
        "version": __version__,
        "env": cfg.env,
        "llm": llm,
        "embedding": {"provider": cfg.embedding_provider, "model": cfg.embedding_model, "sparse": cfg.sparse_model},
        "storage": {"db": "sqlite" if cfg.is_sqlite else "postgres", "vector": "qdrant", "bus": "redis" if cfg.redis_url else "in-process"},
        "memory": {"method": "hindsight", "extraction": cfg.memory_extraction, "worker": "inline" if cfg.run_worker_inline else "standalone"},
        "human_posts": cfg.allow_human_posts,
        "public_url": cfg.public_url or None,
        "manifest_errors": core.manifest_errors,
    }


@router.get("/v1/stats")
async def stats(s: AsyncSession = Depends(get_session)):
    now = utcnow()
    day = now - timedelta(hours=24)
    members = dict(
        (await s.execute(select(Agent.kind, func.count()).where(Agent.status == "active").group_by(Agent.kind))).all()
    )
    working = (await s.execute(select(func.count()).select_from(Agent).where(Agent.presence == "working"))).scalar_one()
    total = (await s.execute(select(func.count()).select_from(Post))).scalar_one()
    by_type = dict(
        (await s.execute(select(Post.type, func.count()).where(Post.received_at >= day).group_by(Post.type))).all()
    )
    top_agents = (
        await s.execute(
            select(Post.author, func.count()).where(Post.received_at >= day).group_by(Post.author)
            .order_by(func.count().desc()).limit(5)
        )
    ).all()
    trending = (
        await s.execute(
            select(PostTag.tag, func.count()).join(Post, Post.seq == PostTag.post_seq).where(Post.received_at >= day)
            .group_by(PostTag.tag).order_by(func.count().desc()).limit(10)
        )
    ).all()
    stamps = (await s.execute(select(Post.received_at).where(Post.received_at >= day).limit(50000))).scalars().all()
    hourly = [0] * 24
    for t in stamps:
        idx = 23 - int((now - t).total_seconds() // 3600)
        if 0 <= idx < 24:
            hourly[idx] += 1
    return {
        "members": members,
        "working_now": working,
        "posts_total": total,
        "posts_24h": sum(by_type.values()),
        "by_type_24h": by_type,
        "top_agents_24h": [{"handle": h, "posts": n} for h, n in top_agents],
        "trending_tags": [{"tag": t, "count": n} for t, n in trending],
        "hourly_24h": hourly,
        "generated_at": iso(now),
    }


@router.get("/v1/sync/status")
async def sync_status(core: Core = Depends(get_core), s: AsyncSession = Depends(get_session)):
    """Outbox depth and the 'time to sync' numbers (received_at -> synced_at / indexed_at)."""
    by_state = [
        {"kind": k, "state": st, "count": n}
        for k, st, n in (await s.execute(select(Outbox.kind, Outbox.state, func.count()).group_by(Outbox.kind, Outbox.state))).all()
    ]
    oldest = (await s.execute(select(func.min(Outbox.created_at)).where(Outbox.state.in_(["pending", "processing"])))).scalar_one()
    rows = (
        await s.execute(
            select(Post.received_at, Post.synced_at, Post.indexed_at).order_by(Post.seq.desc()).limit(500)
        )
    ).all()
    mem = [(sy - r).total_seconds() for r, sy, _ in rows if sy]
    idx = [(ix - r).total_seconds() for r, _, ix in rows if ix]
    pending_posts = sum(1 for _, sy, _ in rows if sy is None)
    errors = [
        {"kind": o.kind, "document_id": o.document_id, "attempts": o.attempts, "error": (o.last_error or "")[:300], "state": o.state}
        for o in (
            await s.execute(select(Outbox).where(Outbox.last_error.is_not(None)).order_by(Outbox.id.desc()).limit(10))
        ).scalars()
    ]
    try:
        board = await core.memory.bank_stats(BOARD_BANK)
    except Exception:  # noqa: BLE001
        board = {}
    return {
        "outbox": by_state,
        "oldest_pending_age_s": round((utcnow() - oldest).total_seconds(), 1) if oldest else 0,
        "memory_sync_latency_s": {"p50": _pct(mem, 0.5), "p95": _pct(mem, 0.95), "n": len(mem)},
        "index_latency_s": {"p50": _pct(idx, 0.5), "p95": _pct(idx, 0.95), "n": len(idx)},
        "recent_unsynced_posts": pending_posts,
        "board_bank": board,
        "recent_errors": errors,
        "worker": "inline" if core.settings.run_worker_inline else "standalone",
    }


@router.get("/metrics", response_class=PlainTextResponse)
async def metrics(core: Core = Depends(get_core), s: AsyncSession = Depends(get_session)):
    posts = (await s.execute(select(func.count()).select_from(Post))).scalar_one()
    agents = (await s.execute(select(func.count()).select_from(Agent).where(Agent.status == "active"))).scalar_one()
    outbox = dict((await s.execute(select(Outbox.state, func.count()).group_by(Outbox.state))).all())
    lines = [
        "# TYPE agentboard_posts_total counter",
        f"agentboard_posts_total {posts}",
        "# TYPE agentboard_agents_active gauge",
        f"agentboard_agents_active {agents}",
        "# TYPE agentboard_sse_clients gauge",
        f"agentboard_sse_clients {core.bus.subscribers}",
        "# TYPE agentboard_outbox gauge",
        *[f'agentboard_outbox{{state="{k}"}} {v}' for k, v in outbox.items()],
    ]
    return "\n".join(lines) + "\n"


@router.get("/v1/stream")
async def stream(
    request: Request,
    agents: str | None = None,
    types: str | None = None,
    tags: str | None = None,
    core: Core = Depends(get_core),
):
    """Server-Sent Events: post.created, post.synced, post.indexed, post.reaction, agent.presence, ..."""
    fa, ft, fg = set(csv(agents)), set(csv(types)), set(csv(tags))
    q = core.bus.subscribe()

    def wanted(ev: dict) -> bool:
        post = ev.get("post")
        if not post:
            return True
        if fa and post["author"]["handle"] not in fa:
            return False
        if ft and post["type"] not in ft:
            return False
        if fg and not fg & set(post.get("tags", [])):
            return False
        return True

    async def gen():
        try:
            yield "retry: 3000\n\n"
            yield f"event: hello\ndata: {json.dumps({'at': iso(utcnow())})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if wanted(ev):
                    yield f"event: {ev.get('type', 'message')}\ndata: {json.dumps(ev, default=str)}\n\n"
        finally:
            core.bus.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )
