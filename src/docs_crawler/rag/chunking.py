"""Cut a document's blocks into chunks, the pieces that are embedded, searched and cited.

Two settings, compared in the evaluation (task E4):

- `section`: one chunk per heading section, aiming for about 500 tokens. A longer section
  is split at sentence or block boundaries, and each new piece repeats the last one or
  two sentences of the previous one, so an idea cut at the split is not lost.
- `window`: about 300 tokens, overlapping the previous window by about 50 tokens, cut at
  sentence and block boundaries whatever the headings.

In both, every chunk starts with a context line (`site · page title · heading path`) so it
makes sense on its own, and every table is its own chunk, written as a Markdown table that
is split between rows, repeating its header row. Chunks stay under 1,500 tokens: long
sentences, code and table rows are cut further (a row too long on its own, like the single
row of Python's alphabetical index, becomes one row per part of each cell). Rules from the
RAG handbook (sections 4.3-4.10).
"""

import math
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Final

from docs_crawler.db.models import Chunker
from docs_crawler.processing.blocks import (
    Block,
    CodeBlock,
    HeadingBlock,
    ListBlock,
    ParagraphBlock,
    TableBlock,
)
from docs_crawler.processing.clean import Site

SECTION_TARGET_TOKENS: Final = 500
WINDOW_TOKENS: Final = 300
WINDOW_OVERLAP_TOKENS: Final = 50
MAX_CHUNK_TOKENS: Final = 1500
# A single sentence, code block or table part longer than this is split further, which
# leaves room under MAX_CHUNK_TOKENS for the context line and the overlap.
MAX_PIECE_TOKENS: Final = 1000
SECTION_OVERLAP_SENTENCES: Final = 2
MAX_OVERLAP_TOKENS: Final = 100
CHARS_PER_TOKEN: Final = 4  # a common estimate for English text and code

SITE_NAMES: Final[dict[Site, str]] = {
    "python_docs": "Python docs",
    "devdocs": "DevDocs",
    "mdn": "MDN",
    "testsite": "Test site",
}
# A sentence ends at . ! or ? followed by whitespace, except after "e.g." and "i.e.".
SENTENCE_END = re.compile(r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<=[.!?])\s+")


@dataclass(frozen=True)
class ChunkText:
    """One chunk of a document version, ready to be stored and embedded."""

    position: int
    heading_path: list[str]
    text: str
    token_estimate: int


@dataclass(frozen=True)
class Piece:
    """The smallest unit chunks are built from: a sentence, list item, code part or heading.

    `block` is the index of the block it came from, and `joiner` how it is joined to the
    piece before it from the same block (a space between sentences, a new line between
    list items); pieces from different blocks are separated by a blank line.
    """

    text: str
    heading_path: tuple[str, ...]
    block: int
    joiner: str
    prose: bool  # a sentence, which may be repeated as overlap
    heading: bool = False


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / CHARS_PER_TOKEN))


def chunk_document(
    title: str, site: Site, blocks: Sequence[Block], chunker: Chunker
) -> list[ChunkText]:
    """Return the document's chunks for one setting, in reading order, numbered from 0."""
    groups: list[tuple[tuple[str, ...], list[Piece]]] = []
    for segment in segments(blocks, by_section=chunker == "section"):
        if isinstance(segment, TableBlock):
            groups.extend((tuple(segment.heading_path), [piece]) for piece in table_parts(segment))
        else:
            for packed, carried in pack(list(text_pieces(segment)), chunker):
                new = packed[carried:]
                if not all(piece.heading for piece in new):  # a heading alone says nothing
                    groups.append((new[0].heading_path, packed))
    return [
        make_chunk(position, title, site, path, pieces)
        for position, (path, pieces) in enumerate(groups)
    ]


# --- segments: sections (or runs of text) and tables ---

Segment = TableBlock | list[tuple[int, Block]]


def segments(blocks: Sequence[Block], *, by_section: bool) -> Iterator[Segment]:
    """Yield runs of text blocks (with their indexes) and, separately, each table.

    With `by_section`, a run also ends where a new heading starts, unless it is a
    subheading directly under the run's headings (they stay together).
    """
    run: list[tuple[int, Block]] = []
    for index, block in enumerate(blocks):
        if isinstance(block, TableBlock):
            if run:
                yield run
            run = []
            yield block
            continue
        if by_section and isinstance(block, HeadingBlock) and run and not is_subheading(block, run):
            yield run
            run = []
        run.append((index, block))
    if run:
        yield run


def is_subheading(heading: HeadingBlock, run: list[tuple[int, Block]]) -> bool:
    """True when the run so far holds only headings and `heading` sits under the last one."""
    last = run[-1][1]
    only_headings = all(isinstance(block, HeadingBlock) for _, block in run)
    return only_headings and isinstance(last, HeadingBlock) and heading.level > last.level


# --- pieces: blocks cut at sentence, item and line boundaries ---


def text_pieces(run: list[tuple[int, Block]]) -> Iterator[Piece]:
    for index, block in run:
        path = tuple(block.heading_path)
        if isinstance(block, HeadingBlock):
            own_path = (*path, block.text)
            text = f"{'#' * block.level} {block.text}"
            yield Piece(text, own_path, index, "\n\n", prose=False, heading=True)
        elif isinstance(block, ParagraphBlock):
            for sentence in split_long(sentences(block.text)):
                yield Piece(sentence, path, index, " ", prose=True)
        elif isinstance(block, ListBlock):
            items = [
                f"{n}. {item}" if block.ordered else f"- {item}"
                for n, item in enumerate(block.items, start=1)
            ]
            for item in split_long(items):
                yield Piece(item, path, index, "\n", prose=False)
        elif isinstance(block, CodeBlock):
            fence = f"```{block.language or ''}"
            for part in split_long([block.text], by="\n"):
                yield Piece(f"{fence}\n{part}\n```", path, index, "\n\n", prose=False)


def sentences(text: str) -> list[str]:
    return [part for part in SENTENCE_END.split(text.strip()) if part]


def split_long(parts: list[str], by: str = " ") -> Iterator[str]:
    """Yield the parts, cutting any part over MAX_PIECE_TOKENS at `by` (words or lines)."""
    max_chars = MAX_PIECE_TOKENS * CHARS_PER_TOKEN
    for part in parts:
        if len(part) <= max_chars:
            yield part
            continue
        current: list[str] = []
        length = 0  # of by.join(current)
        for word in part.split(by):
            if current and length + len(by) + len(word) > max_chars:
                yield by.join(current)
                current, length = [], 0
            length += len(word) + (len(by) if current else 0)
            current.append(word)
        if current:
            yield by.join(current)


# --- tables: Markdown, split between rows ---


def table_parts(table: TableBlock) -> Iterator[Piece]:
    """The table as Markdown, in parts of rows that each repeat the header row."""
    width = max([len(table.headers), *(len(row) for row in table.rows)])
    header = [
        markdown_row(table.headers, width),
        "|" + " --- |" * width,
    ]
    caption = [f"**{table.caption}**"] if table.caption else []
    rows: list[str] = []
    for line in (line for row in table.rows for line in row_lines(row, width)):
        candidate = "\n".join([*caption, *header, *rows, line])
        if rows and estimate_tokens(candidate) > MAX_PIECE_TOKENS:
            yield table_piece(table, [*caption, *header, *rows])
            rows = []
        rows.append(line)
    yield table_piece(table, [*caption, *header, *rows])


def row_lines(row: Sequence[str], width: int) -> Iterator[str]:
    """The row as one Markdown line, or several if it is too long for one chunk on its own.

    Python's alphabetical index is a single row of ~116,000 characters. Such a row becomes
    one line per part of each cell (cut at spaces), in the cell's own column, so the
    embedding model accepts every chunk and no word is lost.
    """
    line = markdown_row(row, width)
    if estimate_tokens(line) <= MAX_PIECE_TOKENS:
        yield line
        return
    for column, cell in enumerate(row):
        for part in split_long([" ".join(cell.split())]) if cell.strip() else []:
            yield markdown_row([*[""] * column, part], width)


def table_piece(table: TableBlock, lines: list[str]) -> Piece:
    return Piece("\n".join(lines), tuple(table.heading_path), -1, "\n\n", False)


def markdown_row(cells: Sequence[str], width: int) -> str:
    padded = [*cells, *[""] * (width - len(cells))]
    return "| " + " | ".join(markdown_cell(cell) for cell in padded) + " |"


def markdown_cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


# --- packing pieces into chunks ---


def pack(pieces: list[Piece], chunker: Chunker) -> Iterator[tuple[list[Piece], int]]:
    """Group pieces into chunks under the setting's size, each starting with an overlap.

    Yields each chunk's pieces with the number of overlap pieces at its start.
    """
    limit = SECTION_TARGET_TOKENS if chunker == "section" else WINDOW_TOKENS
    overlap: Callable[[list[Piece]], list[Piece]] = (
        section_overlap if chunker == "section" else window_overlap
    )
    current: list[Piece] = []
    carried = 0  # pieces at the start of `current` repeated from the previous chunk
    for piece in pieces:
        if len(current) > carried and body_tokens([*current, piece]) > limit:
            yield current, carried
            current = overlap(current)
            carried = len(current)
        current.append(piece)
    if len(current) > carried:
        yield current, carried


def section_overlap(previous: list[Piece]) -> list[Piece]:
    """The last one or two sentences of the previous chunk (none after code or a list)."""
    tail = trailing_prose(previous)[-SECTION_OVERLAP_SENTENCES:]
    while tail and body_tokens(tail) > MAX_OVERLAP_TOKENS:
        tail = tail[1:]
    return tail


def window_overlap(previous: list[Piece]) -> list[Piece]:
    """Trailing sentences of the previous window, about WINDOW_OVERLAP_TOKENS long."""
    tail: list[Piece] = []
    for piece in reversed(trailing_prose(previous)):
        if body_tokens([piece, *tail]) > MAX_OVERLAP_TOKENS:
            break
        tail.insert(0, piece)
        if body_tokens(tail) >= WINDOW_OVERLAP_TOKENS:
            break
    return tail


def trailing_prose(pieces: list[Piece]) -> list[Piece]:
    tail: list[Piece] = []
    for piece in reversed(pieces):
        if not piece.prose:
            break
        tail.insert(0, piece)
    return tail


def body(pieces: list[Piece]) -> str:
    parts: list[str] = []
    for previous, piece in zip([None, *pieces], pieces, strict=False):
        if previous is not None:
            same_block = previous.block == piece.block and piece.block >= 0
            parts.append(piece.joiner if same_block else "\n\n")
        parts.append(piece.text)
    return "".join(parts)


def body_tokens(pieces: list[Piece]) -> int:
    return estimate_tokens(body(pieces))


def context_line(site: Site, title: str, path: Sequence[str]) -> str:
    """`site · page title · heading path`, without repeating the title as the first heading."""
    headings = list(path[1:] if path and path[0] == title else path)
    parts = [SITE_NAMES[site], title, *([" > ".join(headings)] if headings else [])]
    return " · ".join(parts)


def make_chunk(
    position: int, title: str, site: Site, path: tuple[str, ...], pieces: list[Piece]
) -> ChunkText:
    text = f"{context_line(site, title, path)}\n\n{body(pieces)}"
    return ChunkText(
        position=position,
        heading_path=list(path),
        text=text,
        token_estimate=estimate_tokens(text),
    )
