# RAG Demo

Minimal retrieval-augmented generation app: upload PDF/DOCX/CSV documents, ask
questions, get a streamed Claude answer grounded in citations, with a panel
showing which chunks were retrieved and how relevant they were.

Stack: Python 3.13, FastAPI, PostgreSQL + pgvector (Docker), OpenAI
`text-embedding-3-small` for embeddings, Anthropic Claude for generation.
No auth, no multi-user, no chat history — deliberately minimal.

**Out of scope for this version:** hybrid search (keyword + vector) and
reranking. Retrieval is pure vector cosine similarity via pgvector. This is a
deliberate scope cut, not an oversight — both are natural next steps if
retrieval quality needs to improve.

## Prerequisites

- Docker Desktop (running)
- Python 3.13 on PATH (`py -3.13` via the Windows launcher)
- An Anthropic API key and an OpenAI API key

## Setup (Stage 1: database)

All commands below are PowerShell, run from the project root (`d:\chintan\AI-ML\demo`).

**1. Start Postgres with pgvector:**

```powershell
docker compose up -d
```

This uses `docker-compose.yml`, which runs the `pgvector/pgvector:pg16` image
with user `raguser` / password `ragpassword` / database `ragdemo`, exposed on
`localhost:5432`, with data persisted in a named volume so it survives
container restarts.

Equivalent one-off `docker run` if you'd rather not use compose:

```powershell
docker run --name rag-demo-postgres `
  -e POSTGRES_USER=raguser `
  -e POSTGRES_PASSWORD=ragpassword `
  -e POSTGRES_DB=ragdemo `
  -p 5432:5432 `
  -v rag_demo_pgdata:/var/lib/postgresql/data `
  -d pgvector/pgvector:pg16
```

**2. Create a virtual environment and install dependencies:**

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

If `Activate.ps1` is blocked by execution policy, run this once in the same
shell first: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`

**3. Configure environment variables:**

```powershell
Copy-Item .env.example .env
notepad .env
```

Fill in `ANTHROPIC_API_KEY` and `OPENAI_API_KEY`. Leave everything else at
its default for now.

**4. Apply the database schema:**

```powershell
python scripts/apply_schema.py
```

## Verifying Stage 1

Run the command above and confirm the output looks like:

```
Schema applied from ...\db\schema.sql
Tables: chunks, documents
Indexes: chunks_document_id_idx, chunks_embedding_hnsw_idx, chunks_pkey, documents_pkey
```

If it fails to connect, confirm the container is up with `docker ps` — you
should see `rag-demo-postgres` with port `5432->5432`.

Optional deeper check — confirm the vector extension and column type directly:

```powershell
docker exec -it rag-demo-postgres psql -U raguser -d ragdemo -c "\d chunks"
```

You should see `embedding | vector(1536)` in the output.

## Setup (Stage 2: ingestion pipeline)

**1. Install the two new dependencies** (`pgvector`, `numpy` — added so asyncpg
knows how to encode/decode the `vector` column type):

```powershell
pip install -e .
```

**2. Start the API server:**

```powershell
uvicorn app.main:app --reload --port 8000
```

Leave this running. Open a second terminal for the commands below (same
`.venv` activation not required — these are plain HTTP calls).

**3. Health check:**

```powershell
curl.exe -s http://localhost:8000/health
```

> Use `curl.exe` explicitly, not bare `curl` — in native PowerShell, `curl` is
> an alias for `Invoke-WebRequest`, which has different syntax and won't
> handle the multipart upload in the next step the way you'd expect.

Expected: `{"status":"ok"}`

**4. Upload the sample CSV:**

```powershell
curl.exe -s -F "file=@samples/sample_products.csv" http://localhost:8000/documents
```

Expected: a JSON document record with `"status":"processing"`. Note the `id`.

**5. Poll until it settles:**

```powershell
curl.exe -s http://localhost:8000/documents
```

Re-run this a few times. `sample_products.csv` should flip from
`"processing"` to `"ready"` within a couple of seconds (one small OpenAI
embeddings call). If it flips to `"failed"` instead, `error_message` will say
why.

**6. Confirm chunks were actually stored, with correct row ranges:**

```powershell
docker exec -it rag-demo-postgres psql -U raguser -d ragdemo -c "SELECT chunk_index, row_range, left(content, 40) FROM chunks ORDER BY chunk_index;"
```

`sample_products.csv` has 25 data rows and `CSV_ROWS_PER_CHUNK=20`, so you
should see exactly two chunks: `row_range` `1-20` and `21-25`.

**7. Try a PDF or DOCX you already have**, the same way:

```powershell
curl.exe -s -F "file=@C:\path\to\your\file.pdf" http://localhost:8000/documents
```

Poll `GET /documents` again and check `page_number`/`section` are populated
correctly in `chunks` for that document (swap the `psql` query's `WHERE` to
filter by its `document_id` if you want to isolate it).

**8. Confirm the upload cap works:**

```powershell
curl.exe -s -F "file=@samples/sample_products.csv;filename=notes.txt" http://localhost:8000/documents
```

Expected: HTTP 400, "Unsupported file type" (the `.txt` extension is rejected
before anything touches the pipeline).

**Note on first run:** the chunker (`tiktoken`) downloads and caches its
tokenizer file from the network the first time it's used. If your machine has
no internet access at that moment, the first upload will fail with a
network error rather than a processing error — that's expected, not a bug in
the pipeline.

Once uploads reliably reach `ready` (or `failed` with a sensible message) and
chunks show correct metadata, tell me and we'll move to Stage 3 (retrieval +
generation + the SSE `/query` endpoint).

## Setup (Stage 3: retrieval + generation + SSE `/query`)

No new dependencies or setup — `uvicorn app.main:app --reload` (still running
from Stage 2) already picked up the new `/query` route. If you stopped it,
start it again.

**How this stage works, briefly:**

- `POST /query` embeds your question (OpenAI), runs a pgvector cosine search
  for the top `RETRIEVAL_TOP_K` chunks, and immediately emits a `retrieval`
  SSE event with those chunks and their similarity scores as 0–100%.
- Each retrieved chunk is then sent to Claude as a `search_result` content
  block (Anthropic's citation-grounded RAG primitive — no beta header
  needed) alongside your question. As Claude streams its answer, `token`
  events carry the text.
- When Claude cites a chunk, the API returns a `search_result_index` telling
  us exactly which chunk it drew from. We accumulate those and emit them as
  a single `done` event once the stream ends — that's the "final citation
  mapping" the frontend will use to link inline citations back to specific
  entries in the retrieval panel.
- I added one thing beyond your three named event types: an `error` event,
  emitted if anything in the pipeline throws (bad API key, rate limit, DB
  hiccup). Without it, a mid-stream failure would just silently close the
  connection and the frontend would hang on "thinking" forever.

**Verify it end to end:**

Since `sample_products.csv` is already `ready` from Stage 2, ask a question
about it directly:

```powershell
curl.exe -N -s -X POST http://localhost:8000/query -H "Content-Type: application/json" -d '{"question": "Which items are out of stock and what do they cost?"}'
```

`-N` disables curl's output buffering so you see events arrive as they
stream rather than all at once at the end. Expected shape:

```
event: retrieval
data: {"chunks":[{"chunk_id":"...","filename":"sample_products.csv","content":"product_id,name,...","score":73.2,"page_number":null,"row_range":"1-20","section":null}, ...]}

event: token
data: {"text":"Based"}

event: token
data: {"text":" on"}
...

event: done
data: {"citations":[{"cited_text":"...","chunk_id":"...","filename":"sample_products.csv","location":"rows 1-20"}]}
```

Things to check:

1. The `retrieval` event arrives first, before any `token` events, with
   `score` values between 0 and 100.
2. The answer text (concatenate the `token` events' `"text"` fields) actually
   answers the question using the CSV data (e.g. mentions the Lightweight
   Tent, Rain Fly Cover, Bear Canister, or GPS Handheld Unit — the four
   `in_stock: false` rows).
3. The `done` event's `citations` list references `chunk_id`s that also
   appear in the `retrieval` event — confirming the citation mapping is
   correctly wired back to real chunks.
4. Ask something unrelated to the data (e.g. `"What is the capital of
   France?"`) and confirm Claude says it can't answer from the provided
   documents, rather than answering from outside knowledge.

Once this checks out, tell me and we'll build Stage 4 — the frontend.

## Setup (Stage 4: frontend)

**Revision to Stage 3's protocol, made while building this stage:** inline
citation markers in the answer text need to know *where* in the streamed
text each citation belongs, and the original `done`-only citation payload
didn't carry that. Claude's stream always sends a block's text, then any
citations for that block, before the block closes — so `app/generation/
answer.py` now also emits each citation live, as its own `citation` SSE
event, the moment it arrives (interleaved with `token` events). The frontend
appends a small marker the instant one lands, which is why it ends up
positioned right after the text it supports with no extra bookkeeping. `done`
still fires at the end with the full citation list, unchanged in spirit from
the original three-event spec. If you re-run the Stage 3 `curl` command,
you'll now see `citation` events interleaved between the `token` events.

**Run it:**

```powershell
uvicorn app.main:app --reload --port 8000   # if not already running
```

Then just open `frontend/index.html` directly in a browser (double-click it,
or `start frontend/index.html` from PowerShell) — no server, no build step.
`API_BASE` at the top of `app.js` is hardcoded to `http://localhost:8000`;
change it there if you run the backend on a different port.

**What I verified before handing this back** (this environment happened to
have the venv, Docker container, and browsers already available, so I drove
it directly with Playwright rather than only describing steps):

- Documents panel loads existing documents with correct status badges
  (`ready` green, `failed` red, `processing` amber), including graceful
  handling of a long raw API error message in a failed row.
- Retrieved-context panel populates with chunk cards (source, score bar,
  content, "Show more" toggle) immediately after the `retrieval` event —
  before any answer text appears.
- The `error` event displays in the status line and re-enables the Ask
  button instead of hanging — confirmed this against a **real** failure: the
  Anthropic account backing this environment is currently out of credits
  (same shape as the OpenAI issue you hit in Stage 2), so live generation
  itself couldn't be exercised end-to-end here.
- Because of that, I verified the streaming/citation *rendering* logic by
  intercepting the `/query` request in the browser and feeding it a
  synthetic SSE response shaped exactly like `answer.py` produces. Confirmed:
  tokens render in order, citation markers land inline at the correct
  position in the text, cited chunk cards get a highlighted border, and
  clicking a marker scrolls to and flashes the matching chunk card.
- Mobile viewport (390px wide): both the documents+query layout and the
  answer/retrieval split collapse to a single column correctly.
- No browser console errors in any of the above.

**What's still on you:** add credits to the Anthropic account and run one
real question through the UI — that exercises the actual model output and
citation grounding, which the mock above deliberately stands in for. Watch
for the same checks as Stage 3's curl test (relevant answer, citations
referencing real retrieved chunks) but now via the UI.

At this point all four stages are built. Let me know how the live run goes,
or if you want to revisit anything — styling, the chunking/retrieval
parameters, or the scope cuts noted at the top of this README.

## Post-launch additions

**`.env` changes need a full server restart, not just `--reload`.** Both
`app/generation/answer.py` and `app/retrieval/embeddings.py` create their
API clients once at module import time, reading the key from `.env` only
when the process starts. `uvicorn --reload` watches `.py` files and restarts
on those — it does not reload `.env`. If you edit `.env` (new key, fixed
billing, etc.) while the server is already running, stop it (`Ctrl+C`) and
start it again; a hot-reload triggered by some unrelated code edit will not
pick up the new value.

**Storing the original uploaded file.** Originally, `ingest_document` only
ever extracted text into `chunks` — the raw bytes were discarded once
processing finished, so there was no way to look at what was actually
uploaded. Documents are now also saved to `uploads/<document_id>.<ext>` at
upload time (before background processing starts, so even a failed document
stays viewable), gitignored since it's runtime data, not source.

- `GET /documents/{id}/file` serves it back with `Content-Disposition: inline`
  and the original filename. PDFs open in the browser's built-in viewer; CSVs
  and DOCX files download instead — Chromium/Firefox have no native inline
  renderer for those formats regardless of the `inline` header, which is
  expected, not a bug (this is the "based on file type availability" the
  view button was asked for).
- Documents uploaded **before** this change (e.g. the `sample_products.csv`
  from Stage 2 testing) have no file on disk — their view button correctly
  reports "not available" rather than erroring.
- `DELETE /documents/{id}` and the new clear endpoint below both remove the
  stored file along with the DB row, so nothing orphans on disk.

**`POST /documents/clear`** — deletes every document except
`sample_products.csv` (matched by filename, hardcoded as `PROTECTED_FILENAME`
in `app/api/documents.py`) in one SQL statement, returning `{"deleted": N}`.
Backs the frontend's "Clear Data" button next to the Documents heading,
which confirms before acting, then also resets the current answer/retrieval
panel and status line — since "all data" per your request meant both the
document list and whatever query was on screen.

**One real bug caught while verifying this in a browser:** `HEAD` requests
to `/documents/{id}/file` returned `405 Method Not Allowed` — FastAPI does
not automatically add `HEAD` support to a `@router.get(...)` route the way
plain Starlette sometimes does. The frontend's view button does a `HEAD`
check first (so a missing file shows a clear message instead of a bare
browser 404 tab), so this would have silently broken "view" for every
document. Fixed by registering the route with
`@router.api_route(..., methods=["GET", "HEAD"])`.
