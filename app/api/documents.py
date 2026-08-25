from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.api.auth import get_current_user
from app.config import settings
from app.db import get_pool
from app.ingestion.pipeline import ingest_document
from app.schemas import ClearResult, DocumentOut, UserOut

router = APIRouter(prefix="/documents", tags=["documents"])

_ALLOWED_EXTENSIONS = {"pdf", "docx", "csv"}

_MEDIA_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "csv": "text/csv",
}

# Original upload bytes, keyed by document id — nothing else in the pipeline
# needs them after ingestion, but "view the source file" does. Named by id
# rather than original filename so collisions between uploads can't happen.
UPLOADS_DIR = Path("uploads")
UPLOADS_DIR.mkdir(exist_ok=True)

# The seed file from samples/ that "Clear Data" always leaves in place.
PROTECTED_FILENAME = "sample_products.csv"


def _upload_path(document_id: UUID, file_type: str) -> Path:
    return UPLOADS_DIR / f"{document_id}.{file_type}"


def _resolve_file_type(filename: str | None) -> str | None:
    # Browsers send inconsistent/absent Content-Type for docx and csv, so the
    # extension is the reliable signal here, not UploadFile.content_type.
    if not filename or "." not in filename:
        return None
    ext = filename.rsplit(".", 1)[-1].lower()
    return ext if ext in _ALLOWED_EXTENSIONS else None


@router.post("", response_model=DocumentOut, status_code=202)
async def upload_document(
    background_tasks: BackgroundTasks,
    current_user: Annotated[UserOut, Depends(get_current_user)],
    file: UploadFile = File(...),
):
    file_type = _resolve_file_type(file.filename)
    if file_type is None:
        raise HTTPException(400, "Unsupported file type. Upload a PDF, DOCX, or CSV.")

    contents = await file.read()
    size_mb = len(contents) / (1024 * 1024)
    if size_mb > settings.max_upload_mb:
        raise HTTPException(
            400, f"File is {size_mb:.1f}MB, which exceeds the {settings.max_upload_mb}MB limit."
        )

    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO documents (filename, file_type, status)
            VALUES ($1, $2, 'processing')
            RETURNING id, filename, file_type, status, error_message, uploaded_at
            """,
            file.filename,
            file_type,
        )

    # Saved regardless of how ingestion turns out, so "view original file"
    # works even for documents that later fail processing.
    _upload_path(row["id"], file_type).write_bytes(contents)

    # Returns immediately with status='processing'; extraction, chunking,
    # embedding, and storage all happen after the response is sent. The
    # frontend polls GET /documents to find out when this settles to
    # 'ready' or 'failed'. Tradeoff: a large PDF's embedding calls would
    # otherwise hold the upload request open for however long that takes —
    # background processing keeps the endpoint responsive at the cost of
    # needing a polling loop client-side instead of one round trip.
    background_tasks.add_task(ingest_document, row["id"], contents, file_type)

    return DocumentOut(**row)


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    current_user: Annotated[UserOut, Depends(get_current_user)],
):
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, filename, file_type, status, error_message, uploaded_at
            FROM documents
            ORDER BY uploaded_at DESC
            """
        )
    return [DocumentOut(**r) for r in rows]


@router.post("/clear", response_model=ClearResult)
async def clear_documents(
    current_user: Annotated[UserOut, Depends(get_current_user)],
):
    """Deletes every document except PROTECTED_FILENAME — used by the
    frontend's "Clear Data" button to reset to a known state without losing
    the seed sample."""
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "DELETE FROM documents WHERE filename != $1 RETURNING id, file_type",
            PROTECTED_FILENAME,
        )
    for row in rows:
        _upload_path(row["id"], row["file_type"]).unlink(missing_ok=True)
    return ClearResult(deleted=len(rows))


@router.api_route("/{document_id}/file", methods=["GET", "HEAD"])
async def get_document_file(
    document_id: UUID,
    current_user: Annotated[UserOut, Depends(get_current_user)],
):
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT filename, file_type FROM documents WHERE id = $1", document_id
        )
    if row is None:
        raise HTTPException(404, "Document not found")

    file_path = _upload_path(document_id, row["file_type"])
    if not file_path.exists():
        raise HTTPException(
            404,
            "Original file is not stored (it was uploaded before file "
            "storage was added).",
        )

    return FileResponse(
        file_path,
        media_type=_MEDIA_TYPES[row["file_type"]],
        filename=row["filename"],
        content_disposition_type="inline",  # renders in-tab where the browser can (PDF, CSV); DOCX still downloads — no browser renders that inline
    )


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: UUID,
    current_user: Annotated[UserOut, Depends(get_current_user)],
):
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "DELETE FROM documents WHERE id = $1 RETURNING file_type", document_id
        )
    if row is None:
        raise HTTPException(404, "Document not found")
    _upload_path(document_id, row["file_type"]).unlink(missing_ok=True)
