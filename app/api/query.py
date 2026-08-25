from collections.abc import AsyncIterator
from typing import Annotated

import anthropic
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.api.auth import get_current_user
from app.config import settings
from app.db import get_pool
from app.generation.answer import stream_answer
from app.retrieval.embeddings import embed_query
from app.retrieval.search import search_chunks
from app.schemas import QueryRequest, UserOut

router = APIRouter(tags=["query"])


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.post("/query")
async def query(
    request: QueryRequest,
    current_user: Annotated[UserOut, Depends(get_current_user)],
) -> StreamingResponse:
    async def event_stream() -> AsyncIterator[str]:
        # Tracks whether the 'retrieval' event already went out, so a later
        # failure can be reported as "retrieval worked, generation didn't"
        # instead of a bare error the frontend has no way to place.
        retrieved = False
        try:
            pool = get_pool()
            query_embedding = await embed_query(request.question)
            chunks = await search_chunks(pool, query_embedding, settings.retrieval_top_k)

            # Sent before generation starts, per spec, so the retrieval panel
            # renders immediately instead of waiting on the answer.
            yield _sse(
                "retrieval",
                {
                    "chunks": [
                        {
                            "chunk_id": str(c.chunk_id),
                            "document_id": str(c.document_id),
                            "filename": c.filename,
                            "content": c.content,
                            "score": round(c.similarity * 100, 1),
                            "page_number": c.page_number,
                            "row_range": c.row_range,
                            "section": c.section,
                        }
                        for c in chunks
                    ]
                },
            )
            retrieved = True

            if not chunks:
                yield _sse(
                    "token",
                    {"text": "No documents have been indexed yet — upload one first."},
                )
                yield _sse("done", {"citations": []})
                return

            async for chunk in stream_answer(request.question, chunks):
                yield chunk

        except anthropic.APIStatusError as e:
            # e.message and str(e) both dump the whole "Error code: 400 -
            # {...raw JSON...}" repr. The human-readable string alone is
            # nested at e.body["error"]["message"]; fall back to e.message
            # if the body isn't shaped the way we expect.
            try:
                clean_message = e.body["error"]["message"]
            except (TypeError, KeyError):
                clean_message = e.message
            stage = "generation" if retrieved else "retrieval"
            yield _sse("error", {"message": clean_message, "stage": stage})
        except Exception as e:
            # Without this, a failure mid-stream (DB drop, embeddings call,
            # etc.) just closes the connection with no explanation — the
            # frontend would hang on "thinking" forever instead of showing
            # an error.
            stage = "generation" if retrieved else "retrieval"
            yield _sse("error", {"message": str(e), "stage": stage})

    return StreamingResponse(event_stream(), media_type="text/event-stream")
