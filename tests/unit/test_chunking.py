"""Chunking rules on small hand-built pages and on the saved fixture pages."""

import itertools
import re
from pathlib import Path

import pytest

from docs_crawler.db.models import CHUNKERS, Chunker
from docs_crawler.processing.blocks import (
    Block,
    CodeBlock,
    HeadingBlock,
    ListBlock,
    ParagraphBlock,
    TableBlock,
)
from docs_crawler.processing.clean import Site, clean_html
from docs_crawler.rag.chunking import (
    MAX_CHUNK_TOKENS,
    SECTION_TARGET_TOKENS,
    SITE_NAMES,
    WINDOW_TOKENS,
    ChunkText,
    chunk_document,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "html"
TITLE = "json — JSON encoder and decoder"
TOP = [TITLE]


def heading(text: str, level: int, path: list[str]) -> HeadingBlock:
    return HeadingBlock(level=level, text=text, heading_path=path)


def paragraph(text: str, path: list[str]) -> ParagraphBlock:
    return ParagraphBlock(text=text, heading_path=path)


def numbered_sentences(count: int, words: int = 12) -> str:
    """`count` distinct sentences of about `words` words each."""
    return " ".join(f"Sentence {n} " + "word " * words + "ends here." for n in range(count))


def chunk(blocks: list[Block], chunker: Chunker = "section") -> list[ChunkText]:
    return chunk_document(TITLE, "python_docs", blocks, chunker)


def body(chunk: ChunkText) -> str:
    """The chunk without its context line."""
    return chunk.text.split("\n\n", 1)[1]


# --- context line and sections ---


def test_each_section_is_a_chunk_starting_with_its_context_line() -> None:
    basic = [*TOP, "Basic Usage"]
    chunks = chunk(
        [
            heading(TITLE, 1, []),
            paragraph("The json module encodes and decodes JSON.", TOP),
            heading("Basic Usage", 2, TOP),
            paragraph("json.loads parses a string.", basic),
        ]
    )

    assert [c.position for c in chunks] == [0, 1]
    assert [c.heading_path for c in chunks] == [TOP, basic]
    # the title is not repeated as the first heading
    assert chunks[0].text.startswith(f"Python docs · {TITLE}\n\n# {TITLE}")
    assert chunks[1].text == (
        f"Python docs · {TITLE} · Basic Usage\n\n## Basic Usage\n\njson.loads parses a string."
    )


def test_nested_headings_are_joined_in_the_context_line() -> None:
    path = [*TOP, "Encoders and Decoders", "JSONDecoder"]
    [only] = chunk([paragraph("Simple JSON decoder.", path)])
    assert only.text.startswith(f"Python docs · {TITLE} · Encoders and Decoders > JSONDecoder\n")


def test_a_heading_followed_by_a_subheading_stays_with_it() -> None:
    sub = [*TOP, "Encoders and Decoders"]
    chunks = chunk(
        [
            heading("Encoders and Decoders", 2, TOP),
            heading("JSONDecoder", 3, sub),
            paragraph("Simple JSON decoder.", [*sub, "JSONDecoder"]),
        ]
    )
    assert len(chunks) == 1
    assert body(chunks[0]).startswith("## Encoders and Decoders\n\n### JSONDecoder\n\n")


def test_a_heading_with_nothing_under_it_makes_no_chunk() -> None:
    chunks = chunk([heading("Empty", 2, TOP), heading("Next", 2, TOP), paragraph("Text.", TOP)])
    assert [body(c) for c in chunks] == ["## Next\n\nText."]


def test_lists_and_code_keep_their_shape() -> None:
    [only] = chunk(
        [
            ListBlock(ordered=True, items=["parse", "encode"], heading_path=TOP),
            CodeBlock(language="python3", text=">>> json.loads('[]')\n[]", heading_path=TOP),
        ]
    )
    assert body(only) == "1. parse\n2. encode\n\n```python3\n>>> json.loads('[]')\n[]\n```"


# --- splitting long text ---


def sentence_numbers(chunk: ChunkText) -> list[int]:
    return [int(n) for n in re.findall(r"Sentence (\d+) ", chunk.text)]


@pytest.mark.parametrize(
    ("chunker", "size"), [("section", SECTION_TARGET_TOKENS), ("window", WINDOW_TOKENS)]
)
def test_long_text_is_split_with_overlap_and_nothing_lost(chunker: Chunker, size: int) -> None:
    chunks = chunk([paragraph(numbered_sentences(60), TOP)], chunker)

    assert len(chunks) > 2
    assert all(c.token_estimate <= size + 30 for c in chunks)  # plus the context line
    assert all(c.heading_path == TOP for c in chunks)
    for before, after in itertools.pairwise(map(sentence_numbers, chunks)):
        repeated = len(set(before) & set(after))
        assert after[:repeated] == before[-repeated:]  # the last sentences start the next
        assert 1 <= repeated <= (2 if chunker == "section" else 4)
    assert {n for c in chunks for n in sentence_numbers(c)} == set(range(60))


def test_windows_cross_section_boundaries() -> None:
    chunks = chunk(
        [
            heading("A", 2, TOP),
            paragraph("Short.", [*TOP, "A"]),
            heading("B", 2, TOP),
            paragraph("Also short.", [*TOP, "B"]),
        ],
        "window",
    )
    assert len(chunks) == 1


def test_e_g_does_not_end_a_sentence() -> None:
    text = "Use a decoder, e.g. JSONDecoder, here. " + numbered_sentences(40)
    chunks = chunk([paragraph(text, TOP)])
    assert "e.g. JSONDecoder, here." in body(chunks[0])


def test_a_huge_code_block_is_split_at_line_breaks() -> None:
    lines = [f"value_{n} = json.loads(payload_{n})" for n in range(600)]
    chunks = chunk([CodeBlock(language="python3", text="\n".join(lines), heading_path=TOP)])

    assert len(chunks) > 1
    assert all(c.token_estimate <= MAX_CHUNK_TOKENS for c in chunks)
    for c in chunks:
        assert body(c).startswith("```python3\n")
        assert body(c).endswith("\n```")
    assert all(line in "".join(c.text for c in chunks) for line in lines)


# --- tables ---


def test_a_table_is_its_own_markdown_chunk() -> None:
    table = TableBlock(
        caption="Conversions",
        headers=["JSON", "Python"],
        rows=[["object", "dict"], ["a | b", ""]],
        heading_path=[*TOP, "Encoders and Decoders"],
    )
    chunks = chunk([paragraph("Before.", TOP), table, paragraph("After.", TOP)])

    assert [body(c) for c in chunks] == [
        "Before.",
        "**Conversions**\n| JSON | Python |\n| --- | --- |\n| object | dict |\n| a \\| b |  |",
        "After.",
    ]
    assert chunks[1].heading_path == [*TOP, "Encoders and Decoders"]


def test_a_long_table_is_split_between_rows_repeating_the_header() -> None:
    rows = [[f"name_{n}", "a description of this row " * 4] for n in range(300)]
    table = TableBlock(caption=None, headers=["Name", "Meaning"], rows=rows, heading_path=TOP)

    chunks = chunk([table])

    assert len(chunks) > 1
    for c in chunks:
        assert body(c).startswith("| Name | Meaning |\n| --- | --- |\n| name_")
        assert c.token_estimate <= MAX_CHUNK_TOKENS
    assert sum(body(c).count("| name_") for c in chunks) == 300


def test_a_row_too_long_for_one_chunk_is_cut_per_cell_keeping_its_column() -> None:
    # Like Python's alphabetical index: the whole page is one table row of two huge cells.
    left = [f"left_{n}()" for n in range(3000)]
    right = [f"right_{n}()" for n in range(3000)]
    row = [" ".join(left), " ".join(right)]
    table = TableBlock(caption=None, headers=["A", "B"], rows=[row], heading_path=TOP)

    chunks = chunk([table])

    assert len(chunks) > 1
    for c in chunks:
        assert c.token_estimate <= MAX_CHUNK_TOKENS
        assert body(c).startswith("| A | B |\n| --- | --- |\n")
    lines = [line for c in chunks for line in body(c).splitlines()[2:]]
    assert all(line.startswith("| left_") and line.endswith(" |  |") for line in lines[:2])
    assert all(line.startswith("|  | right_") for line in lines[-2:])
    words = " ".join(lines).split()
    assert sorted(w for w in words if w.endswith("()")) == sorted(left + right)


def test_rows_shorter_than_the_header_are_padded() -> None:
    table = TableBlock(caption=None, headers=["A", "B", "C"], rows=[["1"]], heading_path=TOP)
    [only] = chunk([table])
    assert body(only).splitlines()[-1] == "| 1 |  |  |"


# --- real pages ---

PAGES: list[tuple[Site, str]] = [
    ("python_docs", "json.html"),
    ("python_docs", "stdtypes.html"),
    ("mdn", "input-element.html"),
    ("devdocs", "python-json.html"),
]


def content_words(blocks: list[Block]) -> set[str]:
    """Words of every block but headings (an empty section's heading is dropped on purpose)."""
    found: set[str] = set()
    for block in blocks:
        if isinstance(block, HeadingBlock):
            continue
        if isinstance(block, ListBlock):
            parts = block.items
        elif isinstance(block, TableBlock):
            parts = [cell for row in [block.headers, *block.rows] for cell in row]
        else:
            parts = [block.text]
        found.update(word for part in parts for word in part.split())
    return found


@pytest.mark.parametrize("chunker", CHUNKERS)
@pytest.mark.parametrize(("site", "name"), PAGES, ids=[name for _, name in PAGES])
def test_real_pages_keep_every_word_within_the_size_limit(
    site: Site, name: str, chunker: Chunker
) -> None:
    page = clean_html((FIXTURES / site / name).read_text(encoding="utf-8"), site)

    chunks = chunk_document(page.title, site, page.blocks, chunker)

    assert [c.position for c in chunks] == list(range(len(chunks)))
    assert all(c.token_estimate <= MAX_CHUNK_TOKENS for c in chunks)
    assert all(c.text.startswith(f"{SITE_NAMES[site]} · {page.title}") for c in chunks)
    # a "|" inside a table cell is escaped in the Markdown table
    chunk_words = {word for c in chunks for word in c.text.replace("\\|", "|").split()}
    assert content_words(page.blocks) - chunk_words == set()
