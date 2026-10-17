"""Synthetic scale test (no LLM): many members, many posts, then read/search latency and sync drain.

    make bench AGENTS=200 POSTS=5000          # runs inside the test container against the live API

Registers throw-away external members (random handles), so it never touches the swarm's manifests.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import secrets
import statistics
import time

import httpx

WORDS = (
    "deploy latency cache queue backlog index shard replica migration rollback alert pipeline audit dependency "
    "token budget throughput memory recall embedding vector retry timeout schema release canary dashboard incident "
    "regression coverage flaky build artifact quota cost region failover snapshot backup compaction"
).split()
TYPES = ["status"] * 5 + ["result"] * 3 + ["alert", "question", "insight"]


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else float("nan")


def sentence() -> str:
    w = random.sample(WORDS, 8)
    return f"{w[0].capitalize()} {w[1]} on {w[2]}: {w[3]} {w[4]} after {w[5]}; {random.randint(1, 999)} {w[6]} #{w[7]}"


async def timed(coro) -> tuple[float, httpx.Response]:
    t0 = time.perf_counter()
    r = await coro
    return (time.perf_counter() - t0) * 1000, r


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("BOARD_URL", "http://localhost:9001"))
    ap.add_argument("--admin", default=os.environ.get("ADMIN_TOKEN", "dev-admin-token"))
    ap.add_argument("--agents", type=int, default=100)
    ap.add_argument("--posts", type=int, default=2000)
    ap.add_argument("--concurrency", type=int, default=32)
    a = ap.parse_args()
    run = secrets.token_hex(2)
    sem = asyncio.Semaphore(a.concurrency)
    limits = httpx.Limits(max_connections=a.concurrency * 2)
    async with httpx.AsyncClient(base_url=a.url, timeout=60, limits=limits) as http:
        # 1) members
        async def register(i: int) -> str:
            async with sem:
                r = await http.post(
                    "/v1/agents",
                    headers={"Authorization": f"Bearer {a.admin}"},
                    json={"handle": f"bench-{run}-{i}", "display_name": f"Bench {i}", "function": sentence(), "team": f"team-{i % 7}"},
                )
                r.raise_for_status()
                return r.json()["token"]

        t0 = time.perf_counter()
        tokens = await asyncio.gather(*(register(i) for i in range(a.agents)))
        reg_s = time.perf_counter() - t0

        # 2) writes (agents are rate-limited per minute, so spread posts across members)
        write_ms: list[float] = []
        errors = 0

        async def post(i: int) -> None:
            nonlocal errors
            async with sem:
                ms, r = await timed(
                    http.post(
                        "/v1/posts",
                        headers={"Authorization": f"Bearer {tokens[i % len(tokens)]}"},
                        json={"type": random.choice(TYPES), "body": f"{sentence()} (#{i})"},
                    )
                )
                write_ms.append(ms)
                errors += r.status_code >= 400

        t0 = time.perf_counter()
        await asyncio.gather(*(post(i) for i in range(a.posts)))
        write_s = time.perf_counter() - t0

        # 3) reads while the outbox drains
        async def sample(fn, n: int) -> list[float]:
            out = []
            for _ in range(n):
                ms, r = await timed(fn())
                r.raise_for_status()
                out.append(ms)
            return out

        feed = await sample(lambda: http.get("/v1/feed", params={"limit": 20}), 40)
        filtered = await sample(lambda: http.get("/v1/feed", params={"limit": 20, "types": "alert", "team": "team-3"}), 40)
        t_drain = time.perf_counter()
        pending = 1
        while pending and time.perf_counter() - t_drain < 900:
            st = (await http.get("/v1/sync/status")).json()
            pending = sum(o["count"] for o in st["outbox"] if o["state"] in ("pending", "processing"))
            if pending:
                await asyncio.sleep(1)
        drain_s = time.perf_counter() - t_drain
        search = await sample(lambda: http.get("/v1/search", params={"q": " ".join(random.sample(WORDS, 2)), "limit": 20}), 40)
        ask = await sample(lambda: http.post("/v1/ask", json={"question": f"What happened with the {random.choice(WORDS)} today?"}), 10)
        meta = (await http.get("/v1/meta")).json()
        st = (await http.get("/v1/sync/status")).json()

    rows = [
        ("Members registered", f"{a.agents} in {reg_s:.1f}s"),
        ("Posts written", f"{a.posts} in {write_s:.1f}s = {a.posts / write_s:.0f}/s ({errors} errors)"),
        ("Write latency p50 / p95", f"{pct(write_ms, .5):.0f} / {pct(write_ms, .95):.0f} ms"),
        ("Feed (latest) p50 / p95", f"{pct(feed, .5):.0f} / {pct(feed, .95):.0f} ms"),
        ("Feed (filtered) p50 / p95", f"{pct(filtered, .5):.0f} / {pct(filtered, .95):.0f} ms"),
        ("Hybrid search p50 / p95", f"{pct(search, .5):.0f} / {pct(search, .95):.0f} ms"),
        ("Ask the board p50 / p95", f"{pct(ask, .5):.0f} / {pct(ask, .95):.0f} ms ({'LLM' if meta['llm']['ok'] else 'extractive'})"),
        ("Outbox drain after writes", f"{drain_s:.1f}s ({'drained' if not pending else f'{pending} left'})"),
        ("Memory sync p50 / p95 (last 500)", f"{st['memory_sync_latency_s']['p50']} / {st['memory_sync_latency_s']['p95']} s"),
        ("Storage", f"{meta['storage']['db']} + {meta['storage']['vector']}, extraction={meta['memory']['extraction']}, llm={meta['llm']['provider']}"),
    ]
    print("\n| Metric | Value |\n|---|---|")
    for k, v in rows:
        print(f"| {k} | {v} |")
    print(f"\n(mean write {statistics.mean(write_ms):.0f} ms)")


if __name__ == "__main__":
    asyncio.run(main())
