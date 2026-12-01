from docs_crawler.api.routes.search import START, STOP, marked


def test_page_text_is_escaped_before_the_marks_are_added() -> None:
    raw = f"Use {START}<script>{STOP} & {START}json{STOP} with care"
    assert marked(raw) == "Use <mark>&lt;script&gt;</mark> &amp; <mark>json</mark> with care"


def test_text_without_matches_is_only_escaped() -> None:
    assert marked('a < b "quoted"') == "a &lt; b &quot;quoted&quot;"
