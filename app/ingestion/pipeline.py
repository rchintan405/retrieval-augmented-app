from uuid import UUID

import asyncpg

from app.db import get_pool
from app.ingestion.chunk import Chunk, chunk_csv, chunk_segments
from app.ingestion.extract import ExtractionError, extract_csv, extract_docx, extract_pdf
from app.retrieval.embeddings import embed_documents


async def ingest_document(document_id: UUID, contents: bytes, file_type: str) -> None:
    """Runs as a FastAPI BackgroundTask after the upload response is already
    sent, so nothing is waiting on this — errors here have nowhere to
    propagate to except the documents.status/error_message columns the
    frontend polls. That's why the except clauses below are broad: an
    uncaught exception in a background task would leave the row stuck on
    'processing' forever with no visible failure."""
    pool = get_pool()
    try:
        chunks = _extract_and_chunk(contents, file_type)
        embeddings = await embed_documents([c.content for c in chunks])
        await _store_chunks(pool, document_id, chunks, embeddings)
    except ExtractionError as e:
        await _mark_failed(pool, document_id, str(e))
    except Exception as e:
        await _mark_failed(pool, document_id, f"Unexpected error during processing: {e}")


def _extract_and_chunk(contents: bytes, file_type: str) -> list[Chunk]:
    if file_type == "pdf":
        return chunk_segments(extract_pdf(contents))
    if file_type == "docx":
        return chunk_segments(extract_docx(contents))
    if file_type == "csv":
        return chunk_csv(extract_csv(contents))
    raise ExtractionError(f"Unsupported file type: {file_type}")


async def _store_chunks(
    pool: asyncpg.Pool,
    document_id: UUID,
    chunks: list[Chunk],
    embeddings: list[list[float]],
) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await conn.executemany(
            """
            INSERT INTO chunks
                (document_id, chunk_index, content, embedding,
                 page_number, row_range, section)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            [
                (document_id, c.chunk_index, c.content, embedding,
                 c.page_number, c.row_range, c.section)
                for c, embedding in zip(chunks, embeddings)
            ],
        )
        await conn.execute(
            "UPDATE documents SET status = 'ready' WHERE id = $1", document_id
        )


async def _mark_failed(pool: asyncpg.Pool, document_id: UUID, message: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE documents SET status = 'failed', error_message = $2 WHERE id = $1",
            document_id,
            message,
        )
