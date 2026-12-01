import pytest

from docs_crawler.crawler.browser_fetch import should_block


@pytest.mark.parametrize("resource", ["image", "font", "media", "stylesheet"])
def test_files_the_content_does_not_need_are_never_loaded(resource: str) -> None:
    assert should_block(resource)


@pytest.mark.parametrize("resource", ["document", "script", "xhr", "fetch"])
def test_the_page_its_scripts_and_their_data_are_loaded(resource: str) -> None:
    assert not should_block(resource)
