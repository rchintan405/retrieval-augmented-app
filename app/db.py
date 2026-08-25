from collections.abc import AsyncIterator

import asyncpg
from pgvector.asyncpg import register_vector

from app.config import settings

_pool: asyncpg.Pool | None = None


async def _init_connection(conn: asyncpg.Connection) -> None:
    # Without this, asyncpg has no codec for the pgvector `vector` type: it
    # can't turn a Python list into a value for an embedding column, or turn
    # one back into a list on the way out. This runs once per new connection
    # the pool opens, so every acquired connection has it automatically.
    await register_vector(conn)


async def init_pool() -> asyncpg.Pool:
    """Create the connection pool. Call once, at FastAPI startup."""
    global _pool
    _pool = await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=1,
        max_size=10,
        init=_init_connection,
    )
    return _pool


async def close_pool() -> None:
    """Close the connection pool. Call once, at FastAPI shutdown."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool not initialized — call init_pool() first")
    return _pool


async def get_conn() -> AsyncIterator[asyncpg.Connection]:
    """FastAPI dependency: yields a pooled connection for one request."""
    pool = get_pool()
    async with pool.acquire() as conn:
        yield conn
