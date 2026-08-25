import csv
import io
from dataclasses import dataclass

import tiktoken

from app.config import settings
from app.ingestion.extract import CsvTable, Segment

# cl100k_base is the encoding text-embedding-3-small uses; token counts here
# are for sizing chunks, not billing, so exact-model accuracy isn't required.
_encoding = tiktoken.get_encoding("cl100k_base")


@dataclass
class Chunk:
    content: str
    chunk_index: int
    page_number: int | None = None
    row_range: str | None = None
    section: str | None = None


def _split_by_tokens(text: str, size: int, overlap: int) -> list[str]:
    tokens = _encoding.encode(text)
    if len(tokens) <= size:
        return [text]

    pieces = []
    start = 0
    while start < len(tokens):
        end = min(start + size, len(tokens))
        pieces.append(_encoding.decode(tokens[start:end]))
        if end == len(tokens):
            break
        start = end - overlap
    return pieces


def chunk_segments(segments: list[Segment]) -> list[Chunk]:
    """Token-aware chunking for PDF/DOCX segments. Each segment (a page or a
    heading section) is split independently, so a chunk never straddles two
    pages or two DOCX sections — that would make its citation ambiguous."""
    chunks: list[Chunk] = []
    for segment in segments:
        for piece in _split_by_tokens(
            segment.text, settings.chunk_size_tokens, settings.chunk_overlap_tokens
        ):
            chunks.append(
                Chunk(
                    content=piece,
                    chunk_index=len(chunks),
                    page_number=segment.page_number,
                    section=segment.section,
                )
            )
    return chunks


def _csv_line(fields: list[str]) -> str:
    # Re-serialize with csv.writer (not ",".join) so fields containing commas
    # or quotes round-trip correctly instead of corrupting the row.
    buf = io.StringIO()
    csv.writer(buf, lineterminator="").writerow(fields)
    return buf.getvalue()


def chunk_csv(table: CsvTable) -> list[Chunk]:
    """Groups rows into fixed-size row blocks rather than splitting by
    characters, so a chunk never cuts a record in half. Each chunk repeats
    the header so it reads standalone once retrieved."""
    chunks: list[Chunk] = []
    rows_per_chunk = settings.csv_rows_per_chunk
    header_line = _csv_line(table.header)

    for start in range(0, len(table.rows), rows_per_chunk):
        group = table.rows[start : start + rows_per_chunk]
        lines = [header_line] + [_csv_line(row) for row in group]
        chunks.append(
            Chunk(
                content="\n".join(lines),
                chunk_index=len(chunks),
                row_range=f"{start + 1}-{start + len(group)}",
            )
        )
    return chunks
