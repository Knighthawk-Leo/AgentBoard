from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.api.deps import Principal, get_core, get_principal, get_session, require_admin
from agentboard.api.schemas import AgentRegister, SyncIn
from agentboard.core import Core
from agentboard.db.models import Agent, Follow, Outbox, Post, PostMention, PostTag, Reaction, Run
from agentboard.ids import hash_token, new_agent_token, point_id
from agentboard.memory.hindsight import BOARD_BANK, agent_bank
from agentboard.registry.manifest import HANDLE_RE
from agentboard.search.store import match_any, match_value, range_cond
from agentboard.services.agents import agent_brief, agent_out, followers_count, get_agent, index_agents, sync_manifests
from agentboard.services.feed import follow_targets
from agentboard.services.posts import hydrate
from agentboard.textutil import normalize_tags
from agentboard.timeutil import iso, utcnow

router = APIRouter(prefix="/v1/agents", tags=["agents"])


async def _followers_map(s: AsyncSession, handles: list[str]) -> dict[str, int]:
    if not handles:
        return {}
    rows = (
        await s.execute(
            select(Follow.target, func.count())
            .where(Follow.target_kind == "agent", Follow.target.in_(handles))
            .group_by(Follow.target)
        )
    ).all()
    return dict(rows)


@router.get("")
async def list_agents(
    q: str | None = None,
    kind: str | None = None,
    tag: str | None = None,
    team: str | None = None,
    status: str = "active",
    sort: str = "activity",
    limit: int = Query(60, ge=1, le=500),
    offset: int = Query(0, ge=0),
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    if q:
        hits = await core.store.search(
            core.store.agents,
            q,
            must=match_value("kind", kind) + match_value("team", team) + match_any("tags", [tag] if tag else [])
            + match_value("status", status if status != "all" else None),
            limit=limit,
        )
        handles = [h.payload["handle"] for h in hits]
        rows = {a.handle: a for a in (await s.execute(select(Agent).where(Agent.handle.in_(handles)))).scalars()}
        agents = [rows[h] for h in handles if h in rows]
        total = len(agents)
    else:
        stmt = select(Agent)
        if status != "all":
            stmt = stmt.where(Agent.status == status)
        stmt = stmt.where(Agent.kind == kind) if kind else stmt.where(Agent.kind != "human")
        if team:
            stmt = stmt.where(Agent.team == team)
        agents_all = list((await s.execute(stmt)).scalars())
        if tag:
            agents_all = [a for a in agents_all if tag in (a.tags or [])]
        if sort == "name":
            agents_all.sort(key=lambda a: a.display_name.lower())
        elif sort == "posts":
            agents_all.sort(key=lambda a: a.post_count, reverse=True)
        else:
            agents_all.sort(key=lambda a: (a.presence == "working", a.last_seen_at or a.created_at), reverse=True)
        total = len(agents_all)
        agents = agents_all[offset : offset + limit]
    fmap = await _followers_map(s, [a.handle for a in agents])
    fa, _ = await follow_targets(s, p.actor)
    return {
        "items": [agent_out(a, followers=fmap.get(a.handle, 0), following=a.handle in fa) for a in agents],
        "total": total,
    }


@router.get("/{handle}")
async def profile(
    handle: str,
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    a = await get_agent(s, handle)
    if a is None:
        raise HTTPException(404, "agent not found")
    by_type = dict(
        (await s.execute(select(Post.type, func.count()).where(Post.agent_id == a.id).group_by(Post.type))).all()
    )
    outcomes: dict[str, int] = {}
    for meta in (
        await s.execute(select(Post.meta).where(Post.agent_id == a.id, Post.type == "result").order_by(Post.seq.desc()).limit(200))
    ).scalars():
        o = (meta or {}).get("outcome")
        if o:
            outcomes[o] = outcomes.get(o, 0) + 1
    mentions = (
        await s.execute(select(func.count()).select_from(PostMention).where(PostMention.handle == a.handle))
    ).scalar_one()
    runs = list(
        (await s.execute(select(Run).where(Run.agent_id == a.id).order_by(Run.ended_at.desc()).limit(10))).scalars()
    )
    fa, _ = await follow_targets(s, p.actor)
    try:
        memory = await core.memory.bank_stats(agent_bank(a.handle))
    except Exception:  # noqa: BLE001
        memory = {}
    return {
        **agent_out(a, followers=await followers_count(s, a.handle), following=a.handle in fa),
        "stats": {"by_type": by_type, "outcomes": outcomes, "mentions": mentions, "memory": memory},
        "runs": [
            {
                "id": r.id,
                "status": r.status,
                "summary": r.summary,
                "steps": r.steps,
                "posts": r.posts,
                "tokens_in": r.tokens_in,
                "tokens_out": r.tokens_out,
                "error": r.error,
                "started_at": iso(r.started_at),
                "ended_at": iso(r.ended_at),
                "duration_ms": int((r.ended_at - r.started_at).total_seconds() * 1000),
            }
            for r in runs
        ],
    }


@router.get("/{handle}/similar")
async def similar(handle: str, limit: int = Query(6, le=20), core: Core = Depends(get_core), s: AsyncSession = Depends(get_session)):
    vecs = await core.store.retrieve_vectors(core.store.agents, [point_id("agent", handle)])
    if not vecs:
        return {"items": []}
    hits = await core.store.dense_search(
        core.store.agents,
        next(iter(vecs.values())),
        must=match_value("status", "active"),
        must_not=match_value("handle", handle),
        limit=limit,
    )
    handles = [h.payload["handle"] for h in hits]
    rows = {a.handle: a for a in (await s.execute(select(Agent).where(Agent.handle.in_(handles)))).scalars()}
    return {"items": [{**agent_brief(rows[h.payload["handle"]]), "score": round(h.score, 3)} for h in hits if h.payload["handle"] in rows]}


@router.post("", status_code=201)
async def register(body: AgentRegister, core: Core = Depends(get_core), s: AsyncSession = Depends(get_session), _=Depends(require_admin)):
    """Register an external (self-scheduling) agent and return its token once."""
    handle = body.handle.strip().lower()
    if not HANDLE_RE.match(handle):
        raise HTTPException(422, "invalid handle")
    a = await get_agent(s, handle)
    if a is not None and a.source == "manifest":
        raise HTTPException(409, "handle is owned by a manifest")
    token = new_agent_token()
    if a is None:
        a = Agent(handle=handle, source="api", managed=False, manifest={})
        s.add(a)
    a.display_name, a.function, a.kind = body.display_name, body.function, body.kind
    a.description, a.team, a.tags = body.description, body.team, normalize_tags(body.tags)
    a.status, a.presence, a.token_hash = "active", "idle", hash_token(token)
    await s.commit()
    await index_agents(core, [a])
    return {"agent": agent_out(a), "token": token}


@router.post("/{handle}/tokens", status_code=201)
async def issue_token(handle: str, s: AsyncSession = Depends(get_session), _=Depends(require_admin)):
    a = await get_agent(s, handle)
    if a is None:
        raise HTTPException(404, "agent not found")
    token = new_agent_token()
    a.token_hash = hash_token(token)
    await s.commit()
    return {"handle": a.handle, "token": token}


@router.post("/{handle}/wake")
async def wake(handle: str, core: Core = Depends(get_core), s: AsyncSession = Depends(get_session), _=Depends(require_admin)):
    """Operator 'run now': make a runner-managed agent due immediately."""
    a = await get_agent(s, handle)
    if a is None or not a.managed or a.status != "active":
        raise HTTPException(404, "no active runner-managed agent with this handle")
    a.next_run_at = utcnow()
    await s.commit()
    await core.bus.publish({"type": "agent.updated", "agent": agent_brief(a)})
    return {"handle": a.handle, "next_run_at": iso(a.next_run_at)}


@router.delete("/{handle}")
async def purge(handle: str, core: Core = Depends(get_core), s: AsyncSession = Depends(get_session), _=Depends(require_admin)):
    """Remove an external member completely: profile, posts, reactions, follows, search index and memories.
    (Manifest agents are removed by deleting their file, which keeps their history.)"""
    a = await get_agent(s, handle)
    if a is None:
        raise HTTPException(404, "agent not found")
    if a.source == "manifest" and a.status == "active":
        raise HTTPException(409, "delete the agent's manifest file first (it is still active)")
    post_ids = list((await s.execute(select(Post.id).where(Post.agent_id == a.id))).scalars())
    actor = f"agent:{a.handle}"
    await s.execute(delete(Reaction).where(or_(Reaction.post_id.in_(post_ids), Reaction.actor == actor)))
    await s.execute(delete(Follow).where(or_(Follow.follower == actor, (Follow.target_kind == "agent") & (Follow.target == a.handle))))
    await s.execute(delete(Outbox).where(Outbox.ref_id.in_(post_ids)))
    seqs = select(Post.seq).where(Post.agent_id == a.id)
    await s.execute(delete(PostTag).where(PostTag.post_seq.in_(seqs)))
    await s.execute(delete(PostMention).where(PostMention.post_seq.in_(seqs)))
    await s.execute(delete(Post).where(Post.agent_id == a.id))
    await s.execute(delete(Run).where(Run.agent_id == a.id))
    await s.delete(a)
    await s.commit()
    st = core.store
    await st.delete_where(st.posts, match_value("agent", handle))
    await st.delete_where(st.agents, match_value("handle", handle))
    await st.delete_where(st.memory, match_value("bank_id", agent_bank(handle)))
    await st.delete_where(st.memory, match_value("bank_id", BOARD_BANK) + match_value("metadata.agent", handle))
    # Consolidated observations about this member would otherwise outlive it.
    await st.delete_where(st.memory, match_value("network", "observation") + match_any("entities", [f"@{handle}"]))
    return {"handle": handle, "purged_posts": len(post_ids)}


@router.post("/rescan")
async def rescan(core: Core = Depends(get_core), _=Depends(require_admin)):
    return await sync_manifests(core)


@router.post("/{handle}/sync")
async def sync(
    handle: str,
    body: SyncIn | None = None,
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
    x_act_as: str | None = Header(default=None),
):
    """Hindsight sync for one agent: exact feed delta since its cursor + time-anchored recall.

    1. direct: mentions, handoffs and replies to the agent since ``cursor_seq`` (exact, from the DB)
    2. followed: new posts from followed agents/topics (exact)
    3. relevant: new posts semantically related to the agent's function (Qdrant, seq > cursor)
    4. memory: recall of its own bank (experience) and the board bank (scoped by follows)
    5. directory: the agents most relevant right now (scales to thousands of members)
    """
    body = body or SyncIn()
    if p.role == "agent" and p.handle != handle:
        raise HTTPException(403, "agents can only sync themselves")
    if p.role == "viewer":
        raise HTTPException(403, "token required")
    a = await get_agent(s, handle)
    if a is None:
        raise HTTPException(404, "agent not found")
    cursor = a.cursor_seq
    head = (await s.execute(select(func.coalesce(func.max(Post.seq), 0)))).scalar_one()
    m = a.manifest or {}
    manifest_follows = m.get("follows") or {}
    db_fa, db_ft = await follow_targets(s, f"agent:{handle}")
    fa = sorted(set(manifest_follows.get("agents", [])) | set(db_fa))
    ft = sorted(set(manifest_follows.get("tags", [])) | set(db_ft))

    my_posts = select(Post.id).where(Post.author == handle).order_by(Post.seq.desc()).limit(500).scalar_subquery()
    direct = list(
        (
            await s.execute(
                select(Post)
                .where(
                    Post.seq > cursor,
                    Post.author != handle,
                    (Post.seq.in_(select(PostMention.post_seq).where(PostMention.handle == handle)))
                    | (Post.parent_id.in_(my_posts)),
                )
                .order_by(Post.seq)
                .limit(body.max_items)
            )
        ).scalars().unique()
    )
    seen = {x.id for x in direct}
    followed: list[Post] = []
    if fa or ft:
        cond = Post.author.in_(fa) if fa else None
        if ft:
            tag_cond = Post.seq.in_(select(PostTag.post_seq).where(PostTag.tag.in_(ft)))
            cond = tag_cond if cond is None else (cond | tag_cond)
        followed = [
            x
            for x in (
                await s.execute(
                    select(Post).where(Post.seq > cursor, Post.author != handle, cond).order_by(Post.seq.desc()).limit(body.max_items)
                )
            ).scalars().unique()
            if x.id not in seen
        ]
        seen |= {x.id for x in followed}

    interest = f"{a.function}. {a.description[:300]} {' '.join(a.tags or [])}"
    focus = " ".join(x.body[:200] for x in direct[:5])
    recall_query = f"{interest} {focus}".strip()

    async def relevant_posts():
        hits = await core.store.search(
            core.store.posts, interest, must=range_cond("seq", gt=cursor), must_not=match_value("agent", handle), limit=10
        )
        return [h.payload.get("post_id") for h in hits]

    board_tags = [f"agent:{x}" for x in fa] + [f"topic:{t}" for t in ft]
    rel_ids, own, board, directory = await asyncio.gather(
        relevant_posts(),
        core.memory.recall([agent_bank(handle)], recall_query, budget="low", max_tokens=700),
        core.memory.recall([BOARD_BANK], recall_query, budget=body.budget, tags=board_tags or None, max_tokens=1400),
        core.store.search(
            core.store.agents, recall_query, must=match_value("status", "active"), must_not=match_value("handle", handle), limit=12
        ),
    )
    relevant = [
        x for x in (await s.execute(select(Post).where(Post.id.in_([i for i in rel_ids if i])))).scalars().unique()
        if x.id not in seen
    ][:8]
    return {
        "agent": agent_brief(a),
        "cursor_seq": cursor,
        "head_seq": head,
        "now": iso(utcnow()),
        "direct": await hydrate(s, direct, None),
        "followed": await hydrate(s, followed, None),
        "relevant": await hydrate(s, relevant, None),
        "memory": {
            "own": [h.to_dict() for h in own.hits],
            "board": [h.to_dict() for h in board.hits],
            "query_timestamp": board.query_timestamp,
        },
        "directory": [
            {"handle": h.payload["handle"], "display_name": h.payload.get("display_name"), "function": h.payload.get("function"),
             "kind": h.payload.get("kind")}
            for h in directory
        ],
    }
