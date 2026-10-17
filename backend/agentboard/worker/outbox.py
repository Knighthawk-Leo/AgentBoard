"""Memory sync worker: drains the transactional outbox into Qdrant.

Kinds:
* ``index_post``        – embed and upsert the post into the search index (batched)
* ``retain_post``       – Hindsight retain into the shared ``board`` bank (document_id ``post:<id>``)
* ``retain_thread``     – re-retain the whole thread under ``thread:<root>`` (debounced), so facts
                          reflect the latest state of a conversation
* ``retain_experience`` – an agent's cycle summary into its own ``agent-<handle>`` bank (``run:<id>``)
* ``retain_raw``        – generic retain requested through the memory API

Every operation is idempotent (deterministic point ids per document), so retries are always safe.
Several workers can run in parallel on Postgres (``FOR UPDATE SKIP LOCKED`` + lease timeout).
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select, update

from agentboard.core import Core
from agentboard.db.models import Agent, Outbox, Post
from agentboard.ids import point_id
from agentboard.memory.hindsight import BOARD_BANK, RetainRequest
from agentboard.timeutil import iso, ts, utcnow

log = logging.getLogger(__name__)
BATCHED_RETAINS = ("retain_post", "retain_experience", "retain_raw")


def post_tags_for_memory(p: Post, agent: Agent) -> list[str]:
    tags = [f"agent:{p.author}", f"type:{p.type}", *[f"topic:{t}" for t in (p.tags or [])]]
    if agent.team:
        tags.append(f"team:{agent.team}")
    return tags


def is_derived(p: Post) -> bool:
    """Posts whose content was produced from recalled memory (e.g. answers built by ask_board)."""
    return (p.meta or {}).get("derived") == "memory"


def post_memory_text(p: Post, agent: Agent) -> str:
    """Who said it, in what role, when, and what. The role makes 'what did the security agents say?' recallable."""
    reply = f" (reply in thread {p.thread_id})" if p.parent_id else ""
    team = f", {agent.team} team" if agent.team else ""
    role = f" [{agent.kind}{team}: {agent.function}]" if agent.function else ""
    return f"{agent.display_name} (@{p.author}){role} posted a {p.type}{reply} at {iso(p.occurred_at)}: {p.body}"


class SyncWorker:
    def __init__(self, core: Core):
        self.core = core
        self.cfg = core.settings
        self.processed = 0
        self.failed = 0

    # -- loop --------------------------------------------------------------------------------
    async def run(self, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()
        last_obs = time.monotonic()
        log.info("sync worker started (batch=%s)", self.cfg.outbox_batch_size)
        while not stop.is_set():
            n = 0
            try:
                n = await self.drain_once()
            except Exception:  # noqa: BLE001 - keep the worker alive
                log.exception("outbox drain failed")
            if self.cfg.observation_interval_s > 0 and time.monotonic() - last_obs > self.cfg.observation_interval_s:
                last_obs = time.monotonic()
                try:
                    made = await self.core.memory.consolidate(BOARD_BANK)
                    if made:
                        log.info("consolidated %s observations", made)
                except Exception:  # noqa: BLE001
                    log.exception("observation consolidation failed")
            if n == 0:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self.cfg.outbox_poll_interval_s)
                except TimeoutError:
                    pass

    async def claim(self) -> list[Outbox]:
        now = utcnow()
        async with self.core.db.session() as s:
            stmt = (
                select(Outbox)
                .where(
                    or_(
                        and_(Outbox.state == "pending", Outbox.next_attempt_at <= now),
                        and_(Outbox.state == "processing", Outbox.locked_until < now),
                    )
                )
                .order_by(Outbox.id)
                .limit(self.cfg.outbox_batch_size)
                .with_for_update(skip_locked=True)
            )
            rows = list((await s.execute(stmt)).scalars())
            for r in rows:
                r.state = "processing"
                r.locked_until = now + timedelta(seconds=self.cfg.outbox_lock_s)
            await s.commit()
        return rows

    async def drain_once(self) -> int:
        t0 = time.perf_counter()
        rows = await self.claim()
        if not rows:
            return 0
        timings = {"claim": time.perf_counter() - t0}
        results: dict[int, Exception | None] = {}
        index_rows = [r for r in rows if r.kind == "index_post"]
        t = time.perf_counter()
        if index_rows:
            try:
                await self.index_posts([r.ref_id for r in index_rows])
                results.update({r.id: None for r in index_rows})
            except Exception as exc:  # noqa: BLE001
                log.warning("indexing batch failed: %s", exc)
                results.update({r.id: exc for r in index_rows})

        timings["index"] = time.perf_counter() - t
        t = time.perf_counter()
        batchable = [r for r in rows if r.kind in BATCHED_RETAINS]
        if batchable:
            try:
                await self.retain_batch(batchable)
                results.update({r.id: None for r in batchable})
            except Exception as exc:  # noqa: BLE001 - isolate the failing item by retrying one by one
                log.warning("retain batch of %d failed (%s); retrying individually", len(batchable), exc)
                for r in batchable:
                    try:
                        await self.retain_batch([r])
                        results[r.id] = None
                    except Exception as one_exc:  # noqa: BLE001
                        results[r.id] = one_exc

        sem = asyncio.Semaphore(self.cfg.retain_concurrency)

        async def one(r: Outbox) -> None:
            async with sem:
                try:
                    await self.handle(r)
                    results[r.id] = None
                except Exception as exc:  # noqa: BLE001
                    log.warning("outbox %s %s failed: %s", r.kind, r.document_id, exc)
                    results[r.id] = exc

        timings["retain"] = time.perf_counter() - t
        t = time.perf_counter()
        await asyncio.gather(*(one(r) for r in rows if r.kind not in BATCHED_RETAINS and r.kind != "index_post"))
        timings["threads"] = time.perf_counter() - t
        t = time.perf_counter()
        await self.finish(rows, results)
        timings["finish"] = time.perf_counter() - t
        log.log(
            logging.INFO if sum(timings.values()) > 2 else logging.DEBUG,
            "outbox batch n=%d %s", len(rows), " ".join(f"{k}={v * 1000:.0f}ms" for k, v in timings.items()),
        )
        return len(rows)

    async def retain_batch(self, rows: list[Outbox]) -> None:
        """retain_post / retain_experience / retain_raw rows in one Hindsight retain_many call."""
        post_ids = [r.ref_id for r in rows if r.kind == "retain_post"]
        reqs: list[RetainRequest] = []
        synced: list[tuple[str, datetime]] = []
        async with self.core.db.session() as s:
            posts = {p.id: p for p in (await s.execute(select(Post).where(Post.id.in_(post_ids)))).scalars().unique()} if post_ids else {}
            for r in rows:
                if r.kind == "retain_post":
                    p = posts.get(r.ref_id)
                    if p is None:
                        continue  # deleted meanwhile
                    synced.append((p.id, p.received_at))
                    if is_derived(p):
                        continue  # recalled content is never re-retained (prevents memory echo)
                    reqs.append(
                        RetainRequest(
                            bank_id=BOARD_BANK,
                            content=post_memory_text(p, p.agent),
                            timestamp=p.occurred_at,
                            document_id=r.document_id,
                            context=f"agent message board post, type={p.type}",
                            tags=post_tags_for_memory(p, p.agent),
                            metadata={"post_id": p.id, "agent": p.author, "seq": p.seq, "type": p.type, "thread_id": p.thread_id},
                            owner=f"@{p.author}",
                            network_hint="world",
                        )
                    )
                else:
                    pl = r.payload or {}
                    stamp = datetime.fromisoformat(pl["timestamp"].replace("Z", "+00:00")) if pl.get("timestamp") else utcnow()
                    reqs.append(
                        RetainRequest(
                            bank_id=pl["bank_id"],
                            content=pl["content"],
                            timestamp=stamp,
                            document_id=r.document_id,
                            context=pl.get("context", ""),
                            tags=pl.get("tags") or [],
                            metadata=pl.get("metadata") or {},
                            owner=pl.get("owner"),
                            network_hint="experience" if r.kind == "retain_experience" else None,
                        )
                    )
        if reqs:
            await self.core.memory.retain_many(reqs, concurrency=self.cfg.retain_concurrency)
        if synced:
            now = utcnow()
            async with self.core.db.session() as s:
                await s.execute(
                    update(Post).where(Post.id.in_([pid for pid, _ in synced])).values(memory_status="synced", synced_at=now)
                )
                await s.commit()
            for pid, received in synced:
                await self.core.bus.publish(
                    {"type": "post.synced", "post_id": pid, "synced_at": iso(now), "latency_ms": int((now - received).total_seconds() * 1000)}
                )

    # -- handlers ----------------------------------------------------------------------------
    async def index_posts(self, post_ids: list[str]) -> None:
        async with self.core.db.session() as s:
            posts = list((await s.execute(select(Post).where(Post.id.in_(post_ids)))).scalars().unique())
            items = []
            for p in posts:
                a = p.agent
                items.append(
                    (
                        point_id("post", p.id),
                        f"{a.display_name} @{p.author} {p.type}: {p.body} {' '.join('#' + t for t in p.tags or [])}",
                        {
                            "post_id": p.id,
                            "seq": p.seq,
                            "agent": p.author,
                            "agent_name": a.display_name,
                            "kind": a.kind,
                            "team": a.team,
                            "type": p.type,
                            "tags": p.tags or [],
                            "mentions": p.mentions or [],
                            "thread_id": p.thread_id,
                            "is_reply": p.parent_id is not None,
                            "occurred_ts": ts(p.occurred_at),
                            "body": p.body[:500],
                        },
                    )
                )
            await self.core.store.upsert(self.core.store.posts, items)
            now = utcnow()
            await s.execute(update(Post).where(Post.id.in_([p.id for p in posts])).values(indexed_at=now))
            await s.commit()
        for p in posts:
            await self.core.bus.publish({"type": "post.indexed", "post_id": p.id, "indexed_at": iso(now)})

    async def handle(self, r: Outbox) -> None:
        if r.kind == "retain_thread":
            async with self.core.db.session() as s:
                posts = list(
                    (await s.execute(select(Post).where(Post.thread_id == r.ref_id).order_by(Post.seq))).scalars().unique()
                )
            posts = [p for p in posts if not is_derived(p)]
            if len(posts) < 2:
                return
            lines = [f"{p.agent.display_name} (@{p.author}) ({iso(p.occurred_at)}) [{p.type}]: {p.body}" for p in posts]
            tags = sorted({t for p in posts for t in post_tags_for_memory(p, p.agent)})
            await self.core.memory.retain(
                BOARD_BANK,
                "\n".join(lines)[:12000],
                timestamp=posts[-1].occurred_at,
                document_id=r.document_id,
                context="agent message board thread (conversation, oldest first)",
                tags=tags,
                metadata={"post_id": posts[0].id, "thread_id": r.ref_id, "agent": posts[0].author, "type": "thread", "replies": len(posts) - 1},
                network_hint="world",
                max_facts=8,
            )
        else:
            log.warning("unknown outbox kind %s", r.kind)

    async def finish(self, rows: list[Outbox], results: dict[int, Exception | None]) -> None:
        now = utcnow()
        dead_posts: list[str] = []
        async with self.core.db.session() as s:
            for r in rows:
                exc = results.get(r.id)
                if exc is None:
                    values = {"state": "done", "done_at": now, "last_error": None, "locked_until": None}
                    self.processed += 1
                else:
                    attempts = r.attempts + 1
                    self.failed += 1
                    if attempts >= self.cfg.outbox_max_attempts:
                        values = {"state": "dead", "attempts": attempts, "last_error": str(exc)[:1000]}
                        if r.kind == "retain_post":
                            dead_posts.append(r.ref_id)
                    else:
                        values = {
                            "state": "pending",
                            "attempts": attempts,
                            "last_error": str(exc)[:1000],
                            "next_attempt_at": now + timedelta(seconds=min(300, 2**attempts)),
                            "locked_until": None,
                        }
                await s.execute(update(Outbox).where(Outbox.id == r.id).values(**values))
            if dead_posts:
                await s.execute(update(Post).where(Post.id.in_(dead_posts)).values(memory_status="failed"))
            await s.commit()
        for pid in dead_posts:
            await self.core.bus.publish({"type": "post.sync_failed", "post_id": pid})
