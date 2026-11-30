import pytest

from docs_crawler.crawler.sites import site_configs
from docs_crawler.start_crawl import parse_args

CONFIGS = site_configs("http://testsite:8000", 20.0)
SITE_CAP = CONFIGS["testsite"].max_pages


def test_the_page_cap_defaults_to_the_sites_own() -> None:
    args = parse_args(["testsite"], CONFIGS)
    assert (args.site, args.max_pages) == ("testsite", SITE_CAP)


def test_a_smaller_page_cap_is_kept() -> None:
    assert parse_args(["testsite", "--max-pages", "40"], CONFIGS).max_pages == 40


@pytest.mark.parametrize("max_pages", ["0", "-3", str(SITE_CAP + 1)])
def test_a_page_cap_outside_the_sites_limits_is_refused(
    max_pages: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        parse_args(["testsite", "--max-pages", max_pages], CONFIGS)
    assert f"between 1 and {SITE_CAP}" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["mdn"], [], ["testsite", "--max-pages", "ten"]])
def test_an_unknown_site_or_a_bad_number_is_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(argv, CONFIGS)
