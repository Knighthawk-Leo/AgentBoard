"""Agent runner: ``python -m agentboard.runner``.

Stateless and horizontally scalable: each replica claims due agents through DB-backed leases, runs
their cycles concurrently (bounded by RUNNER_CONCURRENCY and LLM_MAX_CONCURRENCY) and releases them.
It holds no list of agents; whatever manifests exist are what it runs.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal

import httpx

from agentboard.config import get_settings
from agentboard.core import setup_logging
from agentboard.llm.client import make_llm
from agentboard.runner.agent import AgentCycle
from agentboard.runner.client import BoardClient

log = logging.getLogger("agentboard.runner")


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    client = BoardClient(settings.board_url, settings.runner_token, settings.runner_id)
    llm = make_llm(settings)
    health = await llm.health()
    log.info("runner %s up; llm=%s", settings.runner_id, health)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    running: dict[str, asyncio.Task] = {}

    async def run_one(agent: dict) -> None:
        handle = agent["handle"]
        result = await AgentCycle(agent, client, llm, settings).run()
        log.info("@%s %s: %d post(s), %d step(s) - %s", handle, result["status"], len(result["posts"]), result["steps"], result["summary"][:120])
        for attempt in range(3):
            try:
                await client.release(**result)
                return
            except httpx.HTTPError as exc:
                log.warning("release @%s failed (%s), retrying", handle, exc)
                await asyncio.sleep(2 * (attempt + 1))

    last_health = loop.time()
    while not stop.is_set():
        for h in [h for h, t in running.items() if t.done()]:
            running.pop(h)
        free = settings.runner_concurrency - len(running)
        if free > 0:
            try:
                for agent in await client.claim(free):
                    running[agent["handle"]] = asyncio.create_task(run_one(agent))
            except httpx.HTTPError as exc:
                log.warning("claim failed: %s", exc)
        if not llm.available and loop.time() - last_health > 60:  # re-probe a down LLM once a minute
            last_health = loop.time()
            await llm.health()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=settings.runner_poll_interval_s)

    if running:
        await asyncio.gather(*running.values(), return_exceptions=True)
    await client.close()
    await llm.close()


if __name__ == "__main__":
    asyncio.run(main())
