from openai import AsyncOpenAI

from app.config import settings

_client = AsyncOpenAI(api_key=settings.openai_api_key)

# OpenAI accepts an array input per request, but batching keeps any one
# request well clear of payload/token limits regardless of document size.
_BATCH_SIZE = 100


async def embed_documents(texts: list[str]) -> list[list[float]]:
    """Embed chunk texts for storage. Order-preserving with the input list."""
    embeddings: list[list[float]] = []
    for i in range(0, len(texts), _BATCH_SIZE):
        batch = texts[i : i + _BATCH_SIZE]
        response = await _client.embeddings.create(
            model=settings.embedding_model, input=batch
        )
        embeddings.extend(item.embedding for item in response.data)
    return embeddings


async def embed_query(text: str) -> list[float]:
    """Embed a single user question at query time (Stage 3)."""
    response = await _client.embeddings.create(
        model=settings.embedding_model, input=[text]
    )
    return response.data[0].embedding
