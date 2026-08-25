"""Applies db/schema.sql to the database at DATABASE_URL.

Run this once after the Postgres container is up, and again any time
schema.sql changes (all statements use IF NOT EXISTS, so it's safe to re-run).

    python scripts/apply_schema.py
"""

import asyncio
from pathlib import Path

import asyncpg

from app.config import settings

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


async def main() -> None:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn = await asyncpg.connect(dsn=settings.database_url)
    try:
        await conn.execute(sql)
        print(f"Schema applied from {SCHEMA_PATH}")

        tables = await conn.fetch(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name"
        )
        print("Tables:", ", ".join(r["table_name"] for r in tables))

        indexes = await conn.fetch(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
            "ORDER BY indexname"
        )
        print("Indexes:", ", ".join(r["indexname"] for r in indexes))
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
