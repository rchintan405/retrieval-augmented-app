from dataclasses import dataclass
from uuid import UUID

import asyncpg


@dataclass
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    filename: str
    content: str
    similarity: float  # cosine similarity, 0.0-1.0, higher is more relevant
    page_number: int | None
    row_range: str | None
    section: str | None


async def search_chunks(
    pool: asyncpg.Pool, query_embedding: list[float], top_k: int
) -> list[RetrievedChunk]:
    """Pure vector cosine similarity via pgvector's <=> operator. No hybrid
    keyword search, no reranking — see README for that scope cut."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                c.id AS chunk_id,
                c.document_id,
                d.filename,
                c.content,
                1 - (c.embedding <=> $1) AS similarity,
                c.page_number,
                c.row_range,
                c.section
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE d.status = 'ready'
            ORDER BY c.embedding <=> $1
            LIMIT $2
            """,
            query_embedding,
            top_k,
        )

    return [
        RetrievedChunk(
            chunk_id=r["chunk_id"],
            document_id=r["document_id"],
            filename=r["filename"],
            content=r["content"],
            similarity=r["similarity"],
            page_number=r["page_number"],
            row_range=r["row_range"],
            section=r["section"],
        )
        for r in rows
    ]
