-- RAG demo schema. Two tables only, no ORM — applied directly via scripts/apply_schema.py.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filename      TEXT NOT NULL,
    file_type     TEXT NOT NULL CHECK (file_type IN ('pdf', 'docx', 'csv')),
    status        TEXT NOT NULL DEFAULT 'processing'
                      CHECK (status IN ('processing', 'ready', 'failed')),
    error_message TEXT,
    uploaded_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS users (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- embedding is VECTOR(1536) to match OpenAI text-embedding-3-small's output
-- dimension. If EMBEDDING_MODEL ever changes to a model with a different
-- output size, this column (and the HNSW index below) must be recreated and
-- every existing chunk re-embedded — dimension is fixed at write time.
CREATE TABLE IF NOT EXISTS chunks (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id   UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index   INT NOT NULL,
    content       TEXT NOT NULL,
    embedding     VECTOR(1536) NOT NULL,
    -- populated depending on source file_type; the other two stay NULL
    page_number   INT,    -- pdf
    row_range     TEXT,   -- csv, e.g. '12-31'
    section       TEXT,   -- docx, nearest heading/paragraph reference
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- HNSW over IVFFlat: no lists-tuning or ANALYZE step needed as data grows,
-- which matters here since document count during a demo is unpredictable.
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw_idx
    ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS chunks_document_id_idx ON chunks (document_id);
