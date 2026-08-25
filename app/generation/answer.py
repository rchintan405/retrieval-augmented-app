import json
from collections.abc import AsyncIterator

import anthropic
from anthropic.types import MessageParam, SearchResultBlockParam, TextBlockParam

from app.config import settings
from app.retrieval.search import RetrievedChunk

_client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

SYSTEM_PROMPT = (
    "Answer the user's question using only the information in the provided "
    "search results. If they don't contain enough information to answer, "
    "say so plainly instead of guessing or using outside knowledge."
)


def _location_label(chunk: RetrievedChunk) -> str:
    if chunk.page_number is not None:
        return f"page {chunk.page_number}"
    if chunk.row_range is not None:
        return f"rows {chunk.row_range}"
    if chunk.section is not None:
        return chunk.section
    return "document"


def _build_search_results(chunks: list[RetrievedChunk]) -> list[SearchResultBlockParam]:
    # search_result blocks are what give us native citation grounding — see
    # https://platform.claude.com/docs/en/build-with-claude/search-results.
    # search_result_index in the response citations is this list's position,
    # which is why chunk order here must match the order sent to the model.
    return [
        SearchResultBlockParam(
            type="search_result",
            source=str(chunk.chunk_id),
            title=f"{chunk.filename} — {_location_label(chunk)}",
            content=[TextBlockParam(type="text", text=chunk.content)],
            citations={"enabled": True},
        )
        for chunk in chunks
    ]


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def stream_answer(question: str, chunks: list[RetrievedChunk]) -> AsyncIterator[str]:
    """Streams Claude's answer as SSE 'token' events. Citations are emitted
    twice: live, as a 'citation' event the moment each one arrives, and
    batched in a final 'done' event.

    The live emission is what makes inline citation markers possible without
    the frontend tracking content-block boundaries: Claude's stream always
    sends a block's text_delta events, then any citations_delta events
    annotating that block, before the block closes — so a 'citation' event
    is guaranteed to arrive right after the text it supports has already
    been sent as 'token' events. The frontend can just append a marker the
    instant one lands. 'done' is still sent as a final rollup, matching the
    original three-event spec, in case a consumer only wants the summary."""
    search_results = _build_search_results(chunks)
    citations: list[dict] = []

    async with _client.messages.stream(
        model=settings.generation_model,
        max_tokens=4096,
        # Thinking off: this is a QA-over-retrieved-chunks task, not deep
        # reasoning, and Sonnet 5 was chosen specifically for fast dev-loop
        # responses — thinking would add latency without improving answers
        # that are already grounded in the retrieved text.
        thinking={"type": "disabled"},
        system=SYSTEM_PROMPT,
        messages=[
            MessageParam(
                role="user",
                content=[*search_results, TextBlockParam(type="text", text=question)],
            )
        ],
    ) as stream:
        async for event in stream:
            if event.type != "content_block_delta":
                continue
            if event.delta.type == "text_delta":
                yield _sse("token", {"text": event.delta.text})
            elif event.delta.type == "citations_delta":
                citation = event.delta.citation
                index = citation.search_result_index
                source = chunks[index] if 0 <= index < len(chunks) else None
                payload = {
                    "index": len(citations) + 1,
                    "cited_text": citation.cited_text,
                    "chunk_id": str(source.chunk_id) if source else None,
                    "filename": source.filename if source else None,
                    "location": _location_label(source) if source else None,
                }
                citations.append(payload)
                yield _sse("citation", payload)

    yield _sse("done", {"citations": citations})
