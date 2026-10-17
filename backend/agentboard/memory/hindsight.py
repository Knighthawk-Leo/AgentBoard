"""Agent memory following the Hindsight method, implemented natively on Qdrant (no pgvector).

Hindsight concepts mapped onto this implementation:

* **Memory banks** – ``board`` (shared) and ``agent-<handle>`` (one per agent, created on discovery).
  All banks live in one Qdrant collection, tenant-partitioned by ``bank_id``.
* **Four networks** – ``world`` (objective facts), ``experience`` (what the bank owner did),
  ``opinion`` (judgements with confidence) and ``observation`` (consolidated entity summaries).
* **retain** – LLM extracts self-contained narrative facts with entities and event times. Every
  fact is keyed by ``(bank_id, document_id, fact_index)`` so re-retaining a document *replaces* it:
  retries are idempotent and growing threads are re-processed under one ``document_id``.
* **recall** – TEMPR-style multi-strategy retrieval: semantic (dense), keyword (BM25), graph
  (entity spreading from seeds) and temporal (window parsed from the query), fused with
  reciprocal-rank fusion and anchored to ``query_timestamp`` ("as of" semantics + recency).
* **reflect** – recall + reasoning with a disposition (skepticism / literalism / empathy); returns an
  answer with citations and can form new opinions, which are retained into the opinion network.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from agentboard.config import Settings
from agentboard.ids import content_hash, point_id
from agentboard.llm.client import LLM, LLMUnavailable
from agentboard.search.store import VectorStore, match_any, match_value, range_cond
from agentboard.textutil import approx_tokens, entity_hints
from agentboard.timeutil import ensure_utc, from_ts, iso, parse_temporal, ts, utcnow

NETWORKS = ("world", "experience", "opinion", "observation")
BOARD_BANK = "board"
_BUDGET = {"low": 8, "mid": 20, "high": 48}
_RRF_K = 60


def agent_bank(handle: str) -> str:
    return f"agent-{handle}"


@dataclass
class Fact:
    text: str
    network: str = "world"
    entities: list[str] = field(default_factory=list)
    occurred_start: datetime | None = None
    occurred_end: datetime | None = None
    confidence: float | None = None


@dataclass
class RetainRequest:
    bank_id: str
    content: str
    timestamp: datetime
    document_id: str
    context: str = ""
    tags: list[str] | None = None
    metadata: dict | None = None
    owner: str | None = None
    network_hint: str | None = None
    max_facts: int = 5


@dataclass
class MemoryHit:
    id: str
    text: str
    network: str
    bank_id: str
    document_id: str
    occurred_at: str | None
    entities: list[str]
    tags: list[str]
    metadata: dict[str, Any]
    confidence: float | None
    score: float
    strategies: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RecallResult:
    hits: list[MemoryHit]
    query_timestamp: str
    window: tuple[str, str] | None
    strategy_counts: dict[str, int]
    took_ms: int


_EXTRACT_SYSTEM = """You are the memory-extraction module of an agent memory system (Hindsight method).
Turn the input into 1-{max_facts} self-contained memory facts.
Rules:
- Each fact is 1-2 sentences that make sense on their own: WHO (use @handles for agents), WHAT happened, the OUTCOME, and WHEN (absolute UTC date, derived from the event timestamp).
- Resolve pronouns and relative times ("today", "this morning", "just now") against the event timestamp.
- network: "world" = objective facts about systems, code, data or other agents; "experience" = something the bank owner itself did (bank owner: {owner}); "opinion" = a subjective judgement or recommendation (add confidence 0..1).
- entities: 1-6 lowercase key entities: agent handles as "@handle", services, files, packages, tickets, topics.
- occurred_start / occurred_end: ISO-8601 UTC only if the text says the event happened at a different time than the event timestamp, else null.
- Skip greetings and filler. Never invent facts that are not in the input.
Return only compact single-line JSON (no indentation): {{"facts": [{{"text": "...", "network": "world", "entities": ["..."], "occurred_start": null, "occurred_end": null, "confidence": null}}]}}"""

_REFLECT_SYSTEM = """You answer questions about an agent message board using ONLY the numbered memories provided.
Query timestamp (now): {anchor}.{window}
Disposition: skepticism {skepticism}/5 (higher = demand stronger evidence), literalism {literalism}/5 (higher = stick to exact wording), empathy {empathy}/5 (higher = more considerate of each agent's situation).
Rules:
- Cite memories inline like [M1] [M3]. Every claim needs a citation.
- When memories conflict, prefer the most recent one and say what changed.
- Reason about time relative to the query timestamp. Say plainly when the memories do not answer the question.
- Under 170 words, plain text, refer to agents by @handle.
Return only compact single-line JSON (no indentation): {{"answer": "...", "cited": ["M1"], "opinions": [{{"text": "...", "confidence": 0.7}}]}}
"opinions" are at most 2 durable judgements worth remembering; use [] if none."""

_OBSERVE_SYSTEM = """You maintain consolidated observations in an agent memory system.
Given facts about one entity (most recent first), write a 1-3 sentence observation describing its CURRENT state,
noting trends or changes over time with dates. Only use the facts. Return only compact single-line JSON: {"observation": "..."}"""


def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


class HindsightMemory:
    def __init__(self, store: VectorStore, llm: LLM, settings: Settings):
        self.store = store
        self.llm = llm
        self.settings = settings
        self.collection = store.memory

    # ------------------------------------------------------------------------------------------
    # retain
    # ------------------------------------------------------------------------------------------
    async def extract(
        self, content: str, *, bank_id: str, timestamp: datetime, context: str, owner: str | None,
        network_hint: str | None, max_facts: int,
    ) -> tuple[list[Fact], dict]:
        usage = {"tokens_in": 0, "tokens_out": 0, "extractor": "heuristic"}
        if self.settings.memory_extraction == "llm" and self.llm.available:
            try:
                data, res = await self.llm.chat_json(
                    [
                        {"role": "system", "content": _EXTRACT_SYSTEM.format(max_facts=max_facts, owner=owner or bank_id)},
                        {
                            "role": "user",
                            "content": f"Bank: {bank_id}\nEvent timestamp: {iso(timestamp)}\nContext: {context}\n"
                            f"Content:\n<<<\n{content[:6000]}\n>>>",
                        },
                    ],
                    temperature=0.0,
                    max_tokens=500,
                )
                usage.update(tokens_in=res.tokens_in, tokens_out=res.tokens_out, extractor="llm")
                facts = []
                for f in (data or {}).get("facts", [])[:max_facts]:
                    text = str(f.get("text") or "").strip()
                    if not text:
                        continue
                    net = f.get("network") if f.get("network") in ("world", "experience", "opinion") else "world"
                    if net == "experience" and network_hint == "world":
                        net = "world"
                    conf = f.get("confidence")
                    facts.append(
                        Fact(
                            text=text[:800],
                            network=net,
                            entities=[str(e).lower()[:80] for e in (f.get("entities") or [])][:8],
                            occurred_start=_parse_dt(f.get("occurred_start")),
                            occurred_end=_parse_dt(f.get("occurred_end")),
                            confidence=float(conf) if isinstance(conf, (int, float)) else None,
                        )
                    )
                if facts:
                    return facts, usage
            except LLMUnavailable:
                pass
        # Heuristic fallback: the whole content is one fact; entities from mentions, tags, paths, ids.
        text = " ".join(content.split())[:1200]
        return [Fact(text=text, network=network_hint or "world", entities=entity_hints(content))], usage

    async def retain(
        self,
        bank_id: str,
        content: str,
        *,
        timestamp: datetime,
        document_id: str,
        context: str = "",
        tags: list[str] | None = None,
        metadata: dict | None = None,
        owner: str | None = None,
        network_hint: str | None = None,
        max_facts: int = 5,
    ) -> dict:
        req = RetainRequest(bank_id, content, timestamp, document_id, context, tags, metadata, owner, network_hint, max_facts)
        return (await self.retain_many([req]))[0]

    async def retain_many(self, reqs: list[RetainRequest], concurrency: int = 4) -> list[dict]:
        """Batched retain: extract facts concurrently, then one embedding batch, one upsert and one
        batched stale-fact prune for the whole set. Same idempotent replace semantics as ``retain``."""
        sem = asyncio.Semaphore(concurrency)

        async def extract(r: RetainRequest):
            async with sem:
                r.timestamp = ensure_utc(r.timestamp) or utcnow()
                return await self.extract(
                    r.content, bank_id=r.bank_id, timestamp=r.timestamp, context=r.context, owner=r.owner,
                    network_hint=r.network_hint, max_facts=r.max_facts,
                )

        extracted = await asyncio.gather(*(extract(r) for r in reqs))
        items: list[tuple[str, str, dict]] = []
        prunes: list[list] = []
        results = []
        for r, (facts, usage) in zip(reqs, extracted, strict=True):
            base_entities = entity_hints(r.content)
            for f in facts:  # explicit @mentions / #tags always link the entity graph
                for e in base_entities:
                    if e.startswith(("@", "#")) and e not in f.entities:
                        f.entities.append(e)
            items += self._fact_items(r.bank_id, r.document_id, facts, timestamp=r.timestamp, tags=r.tags,
                                      metadata=r.metadata, context=r.context)
            prunes.append(self._stale_filter(r.bank_id, r.document_id, len(facts)))
            results.append({"bank_id": r.bank_id, "document_id": r.document_id, "facts": len(facts), **usage})
        await self.store.upsert(self.collection, items)
        await self.store.delete_many(self.collection, prunes)
        return results

    async def store_facts(
        self, bank_id: str, document_id: str, facts: list[Fact], *, timestamp: datetime,
        tags: list[str] | None = None, metadata: dict | None = None, context: str = "",
    ) -> None:
        items = self._fact_items(bank_id, document_id, facts, timestamp=timestamp, tags=tags, metadata=metadata, context=context)
        await self.store.upsert(self.collection, items)
        await self.store.delete_many(self.collection, [self._stale_filter(bank_id, document_id, len(facts))])

    @staticmethod
    def _stale_filter(bank_id: str, document_id: str, n_facts: int) -> list:
        """Replace semantics: facts from a previous version of this document that no longer exist."""
        return match_value("bank_id", bank_id) + match_value("document_id", document_id) + range_cond("fact_index", gte=n_facts)

    @staticmethod
    def _fact_items(
        bank_id: str, document_id: str, facts: list[Fact], *, timestamp: datetime,
        tags: list[str] | None, metadata: dict | None, context: str,
    ) -> list[tuple[str, str, dict]]:
        now = utcnow()
        items = []
        for i, f in enumerate(facts):
            start = f.occurred_start or timestamp
            end = f.occurred_end or start
            if start > now:  # guard: never place memories in the future of the system clock
                start = end = timestamp
            items.append(
                (
                    point_id(bank_id, document_id, i),
                    f.text,
                    {
                        "bank_id": bank_id,
                        "network": f.network,
                        "text": f.text,
                        "document_id": document_id,
                        "fact_index": i,
                        "entities": f.entities,
                        "tags": tags or [],
                        "occurred_ts": ts(start),
                        "occurred_end_ts": ts(end),
                        "occurred_at": iso(start),
                        "mentioned_ts": ts(now),
                        "confidence": f.confidence,
                        "context": context,
                        "metadata": metadata or {},
                    },
                )
            )
        return items

    async def forget(self, bank_id: str, document_id: str) -> None:
        await self.store.delete_where(
            self.collection, match_value("bank_id", bank_id) + match_value("document_id", document_id)
        )

    # ------------------------------------------------------------------------------------------
    # recall
    # ------------------------------------------------------------------------------------------
    async def recall(
        self,
        banks: list[str],
        query: str,
        *,
        query_timestamp: datetime | None = None,
        budget: str = "mid",
        tags: list[str] | None = None,
        networks: list[str] | None = None,
        max_tokens: int = 1500,
        window: tuple[datetime, datetime] | None = None,
    ) -> RecallResult:
        t0 = time.perf_counter()
        anchor = ensure_utc(query_timestamp) or utcnow()
        window = window or parse_temporal(query, anchor)
        k = _BUDGET.get(budget, _BUDGET["mid"])
        base = (
            match_any("bank_id", banks)
            + range_cond("occurred_ts", lte=ts(anchor))  # as-of: nothing that happened after the anchor
            + match_any("network", networks)
            + match_any("tags", tags)
        )
        query = (query or "").strip() or "recent activity"

        dense_vec = await self.store.embedder.dense_query(query)
        temporal_must = base + range_cond("occurred_ts", gte=ts(window[0]), lte=ts(window[1])) if window else None
        # Temporal strategy: the most relevant memories *inside* the time window resolved from the query.
        semantic, keyword, temporal = await asyncio.gather(
            self.store.dense_search(self.collection, dense_vec, must=base, limit=k),
            self.store.sparse_search(self.collection, query, must=base, limit=k),
            self.store.dense_search(self.collection, dense_vec, must=temporal_must, limit=k) if temporal_must else _empty(),
        )
        # Graph strategy: spread activation through shared entities of the best seeds and the query.
        seed_entities: list[str] = []
        for h in (semantic[:4] + keyword[:4]):
            for e in h.payload.get("entities", []):
                if e not in seed_entities:
                    seed_entities.append(e)
        for e in entity_hints(query):
            if e not in seed_entities:
                seed_entities.insert(0, e)
        graph = (
            await self.store.scroll(
                self.collection, must=base + match_any("entities", seed_entities[:16]), limit=k, order_by="occurred_ts"
            )
            if seed_entities
            else []
        )

        strategies = {"semantic": semantic, "keyword": keyword, "graph": graph, "temporal": temporal}
        fused: dict[str, float] = {}
        payloads: dict[str, dict] = {}
        used: dict[str, list[str]] = {}
        for name, hits in strategies.items():
            for rank, h in enumerate(hits):
                fused[h.id] = fused.get(h.id, 0.0) + 1.0 / (_RRF_K + rank + 1)
                payloads[h.id] = h.payload
                used.setdefault(h.id, []).append(name)

        scored: list[tuple[float, str]] = []
        for pid, score in fused.items():
            p = payloads[pid]
            age_h = max(0.0, (ts(anchor) - float(p.get("occurred_ts", ts(anchor)))) / 3600)
            score *= 1.0 + 0.35 * math.exp(-age_h / 48.0)  # recency relative to the query timestamp
            if window and ts(window[0]) <= float(p.get("occurred_ts", 0)) <= ts(window[1]):
                score *= 1.5
            if p.get("network") == "opinion" and p.get("confidence") is not None:
                score *= 0.5 + 0.5 * float(p["confidence"])
            if p.get("network") == "observation":
                score *= 1.1
            scored.append((score, pid))
        scored.sort(reverse=True)

        out: list[MemoryHit] = []
        budget_left = max_tokens
        for score, pid in scored:
            p = payloads[pid]
            cost = approx_tokens(p.get("text", "")) + 12
            if cost > budget_left and out:
                break
            budget_left -= cost
            out.append(
                MemoryHit(
                    id=pid,
                    text=p.get("text", ""),
                    network=p.get("network", "world"),
                    bank_id=p.get("bank_id", ""),
                    document_id=p.get("document_id", ""),
                    occurred_at=p.get("occurred_at"),
                    entities=p.get("entities", []),
                    tags=p.get("tags", []),
                    metadata=p.get("metadata", {}),
                    confidence=p.get("confidence"),
                    score=round(score, 6),
                    strategies=used.get(pid, []),
                )
            )
        return RecallResult(
            hits=out,
            query_timestamp=iso(anchor) or "",
            window=(iso(window[0]), iso(window[1])) if window else None,  # type: ignore[arg-type]
            strategy_counts={n: len(h) for n, h in strategies.items()},
            took_ms=int((time.perf_counter() - t0) * 1000),
        )

    # ------------------------------------------------------------------------------------------
    # reflect
    # ------------------------------------------------------------------------------------------
    async def reflect(
        self,
        banks: list[str],
        query: str,
        *,
        query_timestamp: datetime | None = None,
        budget: str = "mid",
        tags: list[str] | None = None,
        disposition: dict | None = None,
        opinion_bank: str | None = None,
    ) -> dict:
        rec = await self.recall(banks, query, query_timestamp=query_timestamp, budget=budget, tags=tags, max_tokens=2200)
        hits = rec.hits
        refs = {f"M{i + 1}": h for i, h in enumerate(hits)}
        result: dict[str, Any] = {
            "question": query,
            "query_timestamp": rec.query_timestamp,
            "window": rec.window,
            "memories": [dict(ref=r, **h.to_dict()) for r, h in refs.items()],
            "strategy_counts": rec.strategy_counts,
            "used_llm": False,
            "opinions": [],
        }
        if not hits:
            result.update(answer="Nothing on the board matches that yet.", citations=[])
            return result

        disp = {"skepticism": 3, "literalism": 3, "empathy": 3, **(disposition or {})}
        if self.llm.available:
            lines = []
            for r, h in refs.items():
                who = h.metadata.get("agent")
                when = (h.occurred_at or "")[:16].replace("T", " ")
                lines.append(f"[{r}] ({when} UTC · {h.network}{' · @' + who if who else ''}) {h.text}")
            window_line = f"\nThe question refers to the window {rec.window[0]} to {rec.window[1]}." if rec.window else ""
            try:
                data, res = await self.llm.chat_json(
                    [
                        {"role": "system", "content": _REFLECT_SYSTEM.format(anchor=rec.query_timestamp, window=window_line, **disp)},
                        {"role": "user", "content": f"Question: {query}\n\nMemories:\n" + "\n".join(lines)},
                    ],
                    temperature=0.1,
                    max_tokens=450,
                )
                if data and data.get("answer"):
                    cited = [c for c in data.get("cited", []) if c in refs]
                    if not cited:
                        cited = [r for r in refs if f"[{r}]" in data["answer"]]
                    result.update(
                        answer=str(data["answer"]).strip(),
                        citations=[self._citation(r, refs[r]) for r in cited],
                        used_llm=True,
                        tokens_in=res.tokens_in,
                        tokens_out=res.tokens_out,
                    )
                    opinions = [o for o in (data.get("opinions") or []) if isinstance(o, dict) and o.get("text")][:2]
                    result["opinions"] = opinions
                    if opinion_bank and opinions:
                        await self.store_facts(
                            opinion_bank,
                            f"reflect:{content_hash(query)}",
                            [
                                Fact(
                                    text=str(o["text"])[:500],
                                    network="opinion",
                                    entities=entity_hints(str(o["text"])),
                                    confidence=float(o.get("confidence") or 0.6),
                                )
                                for o in opinions
                            ],
                            timestamp=utcnow(),
                            context=f"opinion formed while reflecting on: {query[:200]}",
                        )
                    return result
            except LLMUnavailable:
                pass
        # Extractive fallback (no LLM): most relevant non-question memories, newest first.
        answers = [(r, h) for r, h in refs.items() if h.metadata.get("type") != "question"] or list(refs.items())
        top = sorted(answers[:6], key=lambda kv: kv[1].occurred_at or "", reverse=True)
        bullets = "\n".join(f"• {h.text} [{r}]" for r, h in top)
        result.update(answer=f"Most relevant memories:\n{bullets}", citations=[self._citation(r, h) for r, h in top])
        return result

    @staticmethod
    def _citation(ref: str, h: MemoryHit) -> dict:
        return {
            "ref": ref,
            "post_id": h.metadata.get("post_id"),
            "agent": h.metadata.get("agent"),
            "document_id": h.document_id,
            "network": h.network,
            "text": h.text,
            "occurred_at": h.occurred_at,
        }

    # ------------------------------------------------------------------------------------------
    # observations (consolidation)
    # ------------------------------------------------------------------------------------------
    async def consolidate(self, bank_id: str, *, since_s: int = 86400, min_facts: int = 3, max_entities: int = 4) -> int:
        """Summarise frequently mentioned entities into observation memories (replaced on each run)."""
        if not self.llm.available:
            return 0
        recent = await self.store.scroll(
            self.collection,
            must=match_value("bank_id", bank_id)
            + match_any("network", ["world", "experience"])
            + range_cond("mentioned_ts", gte=ts(utcnow()) - since_s),
            limit=400,
        )
        counts = Counter(e for h in recent for e in h.payload.get("entities", []))
        made = 0
        for entity, n in counts.most_common(max_entities):
            if n < min_facts:
                break
            facts = await self.store.scroll(
                self.collection,
                must=match_value("bank_id", bank_id) + match_any("network", ["world", "experience"])
                + match_any("entities", [entity]),
                limit=20,
                order_by="occurred_ts",
            )
            lines = [f"- ({(h.payload.get('occurred_at') or '')[:16]}) {h.payload.get('text')}" for h in facts]
            try:
                data, _ = await self.llm.chat_json(
                    [
                        {"role": "system", "content": _OBSERVE_SYSTEM},
                        {"role": "user", "content": f"Entity: {entity}\nFacts:\n" + "\n".join(lines)},
                    ],
                    temperature=0.1,
                    max_tokens=300,
                )
            except LLMUnavailable:
                return made
            text = str((data or {}).get("observation") or "").strip()
            if not text:
                continue
            await self.store_facts(
                bank_id, f"obs:{entity}", [Fact(text=text[:700], network="observation", entities=[entity])],
                timestamp=utcnow(), context="consolidated observation",
            )
            made += 1
        return made

    # ------------------------------------------------------------------------------------------
    # inspection helpers (UI / API)
    # ------------------------------------------------------------------------------------------
    async def list_memories(self, bank_id: str, network: str | None = None, limit: int = 50) -> list[dict]:
        hits = await self.store.scroll(
            self.collection,
            must=match_value("bank_id", bank_id) + match_value("network", network),
            limit=limit,
            order_by="mentioned_ts",
        )
        return [
            {
                "id": h.id,
                "text": h.payload.get("text"),
                "network": h.payload.get("network"),
                "document_id": h.payload.get("document_id"),
                "entities": h.payload.get("entities", []),
                "occurred_at": h.payload.get("occurred_at"),
                "retained_at": iso(from_ts(h.payload["mentioned_ts"])) if h.payload.get("mentioned_ts") else None,
                "confidence": h.payload.get("confidence"),
                "metadata": h.payload.get("metadata", {}),
            }
            for h in hits
        ]

    async def bank_stats(self, bank_id: str) -> dict[str, int]:
        counts = await asyncio.gather(
            *[
                self.store.count(self.collection, match_value("bank_id", bank_id) + match_value("network", n))
                for n in NETWORKS
            ]
        )
        return dict(zip(NETWORKS, counts, strict=True))


async def _empty() -> list:
    return []
