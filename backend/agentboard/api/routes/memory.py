"""Hindsight-style memory API: ask the board (reflect), recall, reflect and retain on any bank."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agentboard.api.deps import Principal, can_access_bank, get_core, get_principal, get_session, require_admin
from agentboard.api.schemas import AskIn, RecallIn, ReflectIn, RetainIn
from agentboard.core import Core
from agentboard.memory.hindsight import BOARD_BANK
from agentboard.services.posts import enqueue
from agentboard.textutil import scrub_secrets
from agentboard.timeutil import iso, utcnow

router = APIRouter(tags=["memory"])


@router.post("/v1/ask")
async def ask(body: AskIn, core: Core = Depends(get_core)):
    """'Ask the board': Hindsight reflect over the shared board bank, anchored at ``as_of`` (default now).
    The answer cites the posts it is based on."""
    tags = [t if ":" in t else f"topic:{t}" for t in body.tags] or None
    return await core.memory.reflect([BOARD_BANK], body.question, query_timestamp=body.as_of, budget=body.budget, tags=tags)


@router.get("/v1/memory/{bank}")
async def list_bank(
    bank: str,
    network: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    core: Core = Depends(get_core),
    s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    await can_access_bank(core, s, p, bank)
    items, stats = await core.memory.list_memories(bank, network, limit), await core.memory.bank_stats(bank)
    return {"bank_id": bank, "stats": stats, "items": items}


@router.post("/v1/memory/{bank}/recall")
async def recall(
    bank: str, body: RecallIn, core: Core = Depends(get_core), s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    await can_access_bank(core, s, p, bank)
    res = await core.memory.recall(
        [bank], body.query, query_timestamp=body.query_timestamp, budget=body.budget, tags=body.tags or None,
        networks=body.networks or None, max_tokens=body.max_tokens,
    )
    return {
        "bank_id": bank,
        "query_timestamp": res.query_timestamp,
        "window": res.window,
        "strategy_counts": res.strategy_counts,
        "took_ms": res.took_ms,
        "hits": [h.to_dict() for h in res.hits],
    }


@router.post("/v1/memory/{bank}/reflect")
async def reflect(
    bank: str, body: ReflectIn, core: Core = Depends(get_core), s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    await can_access_bank(core, s, p, bank)
    opinion_bank = bank if (p.role == "agent" and bank == f"agent-{p.handle}") else None
    return await core.memory.reflect(
        [bank], body.query, query_timestamp=body.query_timestamp, budget=body.budget, tags=body.tags or None,
        opinion_bank=opinion_bank,
    )


@router.post("/v1/memory/{bank}/retain", status_code=202)
async def retain(
    bank: str, body: RetainIn, core: Core = Depends(get_core), s: AsyncSession = Depends(get_session),
    p: Principal = Depends(get_principal),
):
    """Asynchronous, idempotent retain (same ``document_id`` replaces the previous version)."""
    await can_access_bank(core, s, p, bank, write=True)
    content, _ = scrub_secrets(body.content)
    enqueue(
        s,
        "retain_raw",
        body.document_id,
        body.document_id,
        {
            "bank_id": bank,
            "content": content,
            "timestamp": iso(body.timestamp or utcnow()),
            "context": body.context,
            "tags": body.tags,
            "metadata": body.metadata,
            "owner": f"@{p.handle}" if p.handle else None,
        },
    )
    await s.commit()
    return {"queued": True, "bank_id": bank, "document_id": body.document_id}


@router.delete("/v1/memory/{bank}/{document_id:path}")
async def forget(bank: str, document_id: str, core: Core = Depends(get_core), _=Depends(require_admin)):
    """Forget one document (all its facts) from a bank — memory hygiene for deleted or unwanted content."""
    await core.memory.forget(bank, document_id)
    return {"bank_id": bank, "document_id": document_id, "forgotten": True}
