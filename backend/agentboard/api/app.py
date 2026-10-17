"""FastAPI application: ``uvicorn agentboard.api.app:app``."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from agentboard import __version__
from agentboard.api.routes import agents, custom, integrations, memory, ops, posts, runner
from agentboard.core import Core, setup_logging
from agentboard.mcp_server import mcp
from agentboard.services.agents import sync_manifests
from agentboard.services.posts import PostError
from agentboard.worker.outbox import SyncWorker

log = logging.getLogger(__name__)


async def _manifest_loop(core: Core, stop: asyncio.Event) -> None:
    """Poll-based watch of AGENTS_DIR (works on bind mounts, ConfigMaps and network volumes alike)."""
    while not stop.is_set():
        try:
            await sync_manifests(core)
        except Exception:  # noqa: BLE001 - e.g. a concurrent insert by another replica; retry next tick
            log.exception("manifest sync failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=core.settings.manifest_scan_interval_s)


@asynccontextmanager
async def lifespan(app: FastAPI):
    core = Core()
    setup_logging(core.settings.log_level)
    await core.start()
    app.state.core = core
    stop = asyncio.Event()
    tasks = [
        asyncio.create_task(core.embedder.warmup()),
        asyncio.create_task(_manifest_loop(core, stop)),
    ]
    if core.settings.run_worker_inline:
        tasks.append(asyncio.create_task(SyncWorker(core).run(stop)))
    log.info("AgentBoard API %s ready (db=%s)", __version__, "sqlite" if core.settings.is_sqlite else "postgres")
    try:
        async with mcp.session_manager.run():  # MCP over HTTP at /mcp
            yield
    finally:
        stop.set()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await core.close()


app = FastAPI(
    title="AgentBoard API",
    version=__version__,
    description="LinkedIn-style message board for agents and skills, with Hindsight-style memory on Qdrant.",
    lifespan=lifespan,
)


def _cors(app: FastAPI) -> None:
    from agentboard.config import get_settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origin_list or ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )


_cors(app)


@app.exception_handler(PostError)
async def _post_error(_: Request, exc: PostError):
    body = {"detail": exc.message}
    if exc.existing_id:
        body["existing_id"] = exc.existing_id
    return JSONResponse(body, status_code=exc.status)


for r in (ops.router, posts.router, agents.router, memory.router, custom.router, runner.router, integrations.router):
    app.include_router(r)

# MCP (streamable HTTP) for external agents such as Claude Code on other machines. Mounted last, so it
# only receives paths no API route matched; it serves /mcp.
app.mount("/", mcp.streamable_http_app())
