import csv
import io
from dataclasses import dataclass

from docx import Document as DocxDocument
from pypdf import PdfReader

from app.config import settings


class ExtractionError(Exception):
    """Raised for anything that should surface as documents.status = 'failed'
    with a readable message — bad file, page-limit breach, no text found."""


@dataclass
class Segment:
    """One unit of extracted text plus its citation metadata, before chunking.
    PDF: one segment per page. DOCX: one segment per heading section."""

    text: str
    page_number: int | None = None
    section: str | None = None


@dataclass
class CsvTable:
    header: list[str]
    rows: list[list[str]]


def extract_pdf(contents: bytes) -> list[Segment]:
    reader = PdfReader(io.BytesIO(contents))

    if len(reader.pages) > settings.max_upload_pages:
        raise ExtractionError(
            f"PDF has {len(reader.pages)} pages, which exceeds the "
            f"{settings.max_upload_pages}-page limit."
        )

    segments = [
        Segment(text=text, page_number=i)
        for i, page in enumerate(reader.pages, start=1)
        if (text := (page.extract_text() or "").strip())
    ]
    if not segments:
        raise ExtractionError(
            "No extractable text found in this PDF (it may be scanned/image-only)."
        )
    return segments


def extract_docx(contents: bytes) -> list[Segment]:
    doc = DocxDocument(io.BytesIO(contents))
    segments: list[Segment] = []
    current_section = "Document"
    current_text: list[str] = []

    def flush() -> None:
        text = "\n".join(current_text).strip()
        if text:
            segments.append(Segment(text=text, section=current_section))

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        # style can be None for some malformed/unusual runs — guard before .name
        if para.style and para.style.name.startswith("Heading"):
            flush()
            current_section = text
            current_text = []
        else:
            current_text.append(text)
    flush()

    if not segments:
        raise ExtractionError("No extractable text found in this DOCX file.")
    return segments


def extract_csv(contents: bytes) -> CsvTable:
    # utf-8-sig strips a BOM if Excel added one; harmless if there isn't one
    text = contents.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))

    if not rows:
        raise ExtractionError("CSV file is empty.")
    header, *data_rows = rows
    if not data_rows:
        raise ExtractionError("CSV has a header row but no data rows.")
    return CsvTable(header=header, rows=data_rows)
