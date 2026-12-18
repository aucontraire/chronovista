"""Helpers for integration tests that prove one session waits on another's lock.

A test of concurrency must show the second writer was *blocked by the first*, not
merely slow, so these poll Postgres for the wait instead of sleeping. Used with the
``committed_sessions`` fixture (``tests/integration/conftest.py``).
"""

from __future__ import annotations

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def backend_pid(session: AsyncSession) -> int:
    """Return the Postgres backend pid serving ``session``."""
    pid: int = (await session.execute(text("select pg_backend_pid()"))).scalar_one()
    return pid


async def until_blocked(
    factory: async_sessionmaker[AsyncSession], pid: int, timeout: float = 5.0
) -> bool:
    """Whether backend ``pid`` is blocked by another backend within ``timeout``.

    ``pg_blocking_pids`` names the backends holding the lock it waits for, so only
    that writer's wait counts.
    """
    deadline = asyncio.get_running_loop().time() + timeout
    async with factory() as probe:
        while asyncio.get_running_loop().time() < deadline:
            blockers = (
                await probe.execute(
                    text("select cardinality(pg_blocking_pids(:pid))"), {"pid": pid}
                )
            ).scalar_one()
            await probe.rollback()
            if blockers:
                return True
            await asyncio.sleep(0.05)
    return False
