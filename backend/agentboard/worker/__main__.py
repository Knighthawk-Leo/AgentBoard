"""Standalone sync worker process: ``python -m agentboard.worker``."""

from __future__ import annotations

import asyncio
import contextlib
import signal

from agentboard.core import Core, setup_logging
from agentboard.worker.outbox import SyncWorker


async def main() -> None:
    core = Core()
    setup_logging(core.settings.log_level)
    await core.start()
    await core.embedder.warmup()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    try:
        await SyncWorker(core).run(stop)
    finally:
        await core.close()


if __name__ == "__main__":
    asyncio.run(main())
