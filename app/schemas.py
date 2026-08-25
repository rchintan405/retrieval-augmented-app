from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

DocumentStatus = Literal["processing", "ready", "failed"]
FileType = Literal["pdf", "docx", "csv"]


class DocumentOut(BaseModel):
    id: UUID
    filename: str
    file_type: FileType
    status: DocumentStatus
    error_message: str | None
    uploaded_at: datetime


class QueryRequest(BaseModel):
    question: str


class ClearResult(BaseModel):
    deleted: int
