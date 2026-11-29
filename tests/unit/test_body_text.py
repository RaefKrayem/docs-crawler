from docs_crawler.db.repository import body_text
from docs_crawler.processing.blocks import (
    Block,
    CodeBlock,
    HeadingBlock,
    ListBlock,
    ParagraphBlock,
    TableBlock,
)

PATH = ["json"]


def test_every_block_type_contributes_its_text_in_order() -> None:
    blocks: list[Block] = [
        HeadingBlock(heading_path=PATH, level=2, text="Basic Usage"),
        ParagraphBlock(heading_path=PATH, text="Serialize obj as a JSON formatted stream."),
        ListBlock(heading_path=PATH, ordered=False, items=["skipkeys", "ensure_ascii"]),
        CodeBlock(heading_path=PATH, language="python", text="json.dumps([1, 2])"),
        TableBlock(
            heading_path=PATH,
            caption="Conversion table",
            headers=["JSON", "Python"],
            rows=[["object", "dict"], ["array", "list"]],
        ),
    ]
    assert body_text(blocks).splitlines() == [
        "Basic Usage",
        "Serialize obj as a JSON formatted stream.",
        "skipkeys",
        "ensure_ascii",
        "json.dumps([1, 2])",
        "Conversion table",
        "JSON",
        "Python",
        "object",
        "dict",
        "array",
        "list",
    ]


def test_table_without_caption_or_headers_skips_empty_cells() -> None:
    table = TableBlock(heading_path=[], caption=None, headers=[], rows=[["a", ""], ["", "b"]])
    assert body_text([table]) == "a\nb"


def test_code_keeps_its_own_line_breaks() -> None:
    code = CodeBlock(heading_path=[], language=None, text="x = 1\ny = 2")
    assert body_text([code]) == "x = 1\ny = 2"
