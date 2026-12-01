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


@pytest.mark.parametrize("argv", [["devdocs"], [], ["testsite", "--max-pages", "ten"]])
def test_an_unknown_site_or_a_bad_number_is_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(argv, CONFIGS)


# --- seeds ---


def test_without_seeds_the_sites_own_are_used() -> None:
    assert parse_args(["testsite"], CONFIGS).seeds == ()


def test_seeds_are_made_canonical_and_kept_once() -> None:
    argv = [
        "testsite",
        "--seed",
        "http://TESTSITE:8000/flaky/demo?status=429&fail=2#top",
        "--seed",
        "http://testsite:8000/flaky/demo?fail=2&status=429",
        "--seed",
        "http://testsite:8000/hang",
    ]
    assert parse_args(argv, CONFIGS).seeds == (
        "http://testsite:8000/flaky/demo?fail=2&status=429",
        "http://testsite:8000/hang",
    )


@pytest.mark.parametrize(
    ("seed", "message"),
    [
        pytest.param("https://docs.python.org/3/", "is not part of testsite", id="other-site"),
        pytest.param("mailto:you@example.com", "--seed mailto", id="not-a-web-page"),
    ],
)
def test_a_seed_outside_the_site_is_refused(
    seed: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        parse_args(["testsite", "--seed", seed], CONFIGS)
    assert message in capsys.readouterr().err


def test_a_crawl_is_full_unless_incremental_is_asked_for() -> None:
    assert parse_args(["testsite"], CONFIGS).mode == "full"
    assert parse_args(["testsite", "--mode", "incremental"], CONFIGS).mode == "incremental"


def test_an_unknown_mode_is_refused() -> None:
    with pytest.raises(SystemExit):
        parse_args(["testsite", "--mode", "partial"], CONFIGS)
