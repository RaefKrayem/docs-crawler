from pathlib import Path

import pytest

from docs_crawler.crawler.robots import RobotsPolicy
from docs_crawler.crawler.sites import SiteConfig, in_scope, site_configs
from docs_crawler.processing.clean import Site

TESTSITE = site_configs("http://testsite:8000", 20.0)["testsite"]


def test_the_testsite_starts_at_page_one_and_covers_the_whole_site() -> None:
    assert TESTSITE.seeds == ("http://testsite:8000/docs/1",)
    assert TESTSITE.allowed_prefixes == ("http://testsite:8000/",)


def test_the_testsite_address_is_made_canonical() -> None:
    config = site_configs("http://TestSite:80/", 20.0)["testsite"]
    assert config.seeds == ("http://testsite/docs/1",)
    assert config.allowed_prefixes == ("http://testsite/",)


def test_the_testsite_speed_comes_from_the_setting() -> None:
    config = site_configs("http://testsite:8000", 1.5)["testsite"]
    assert (config.requests_per_second, config.burst) == (1.5, 1)


@pytest.mark.parametrize(
    "url",
    [
        "http://testsite:8000/docs/5",
        "http://testsite:8000/docs/hidden/1",  # in scope; robots.txt keeps it out
        "http://testsite:8000/slow/5",  # demos may seed fault pages
    ],
)
def test_pages_under_the_prefix_are_in_scope(url: str) -> None:
    assert in_scope(url, 1, TESTSITE)


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://docs.python.org/3/library/json.html", id="other-host"),
        pytest.param("http://testsite:8000.evil.com/docs/1", id="lookalike-host"),
        pytest.param("https://testsite:8000/docs/1", id="other-scheme"),
        pytest.param("http://testsite:8001/docs/1", id="other-port"),
    ],
)
def test_urls_outside_the_prefix_are_out_of_scope(url: str) -> None:
    assert not in_scope(url, 1, TESTSITE)


def test_links_deeper_than_the_limit_are_out_of_scope() -> None:
    url = "http://testsite:8000/docs/5"
    assert in_scope(url, TESTSITE.max_depth, TESTSITE)
    assert not in_scope(url, TESTSITE.max_depth + 1, TESTSITE)


def make_config(**changes: object) -> SiteConfig:
    values: dict[str, object] = {
        "site": "testsite",
        "seeds": ("http://testsite/docs/1",),
        "allowed_prefixes": ("http://testsite/docs/",),
        "max_pages": 10,
        "max_depth": 5,
        "requests_per_second": 1.0,
    }
    # mypy cannot type a **dict of mixed values; SiteConfig checks them itself.
    return SiteConfig(**(values | changes))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("http://testsite/docsearch", id="lookalike-path"),
        pytest.param("http://testsite/docs", id="prefix-without-slash"),
    ],
)
def test_a_path_prefix_does_not_match_lookalike_paths(url: str) -> None:
    config = make_config()  # allowed prefix http://testsite/docs/
    assert in_scope("http://testsite/docs/1", 1, config)
    assert not in_scope(url, 1, config)


def test_a_valid_config_is_accepted() -> None:
    assert make_config().max_pages == 10


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        pytest.param({"seeds": ()}, "at least one seed", id="no-seed"),
        pytest.param({"max_pages": 0}, "max_pages", id="no-pages"),
        pytest.param({"max_depth": -1}, "max_depth", id="negative-depth"),
        pytest.param({"allowed_prefixes": ("http://testsite/docs",)}, "ending in /", id="no-slash"),
        pytest.param(
            {"allowed_prefixes": ("http://TESTSITE/docs/",)}, "canonical", id="not-canonical"
        ),
        pytest.param({"seeds": ("http://testsite/slow/1",)}, "outside", id="seed-out-of-scope"),
        pytest.param({"requests_per_second": 0}, "requests_per_second", id="no-speed"),
        pytest.param({"burst": 0}, "burst", id="no-burst"),
    ],
)
def test_a_broken_config_fails_when_it_is_built(changes: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        make_config(**changes)


# --- the real sites ---

CONFIGS = site_configs("http://testsite:8000", 20.0)
REAL_SITES: list[Site] = ["mdn", "python_docs", "devdocs"]
ROBOTS = Path(__file__).parent.parent / "fixtures" / "robots"
UA = "DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler; mailto:you@example.com)"


def saved_robots(site: str) -> RobotsPolicy:
    return RobotsPolicy.from_response(200, (ROBOTS / f"{site}.txt").read_text(encoding="utf-8"))


@pytest.mark.parametrize("site", REAL_SITES)
def test_every_seed_of_a_real_site_is_allowed_by_its_robots_txt(site: Site) -> None:
    config = CONFIGS[site]
    for seed in config.seeds:
        assert in_scope(seed, 0, config)
        assert saved_robots(site).allows(seed, UA), seed


@pytest.mark.parametrize("site", REAL_SITES)
def test_real_sites_get_at_most_one_request_per_second(site: Site) -> None:
    config = CONFIGS[site]
    assert config.requests_per_second <= 1
    assert config.burst == 1


def test_mdn_covers_three_reference_sections_and_robots_txt_keeps_files_out() -> None:
    mdn = CONFIGS["mdn"]
    assert in_scope(
        "https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Status/404", 1, mdn
    )
    assert not in_scope("https://developer.mozilla.org/en-US/docs/Web/CSS/color", 1, mdn)
    assert not in_scope("https://developer.mozilla.org/fr/docs/Web/HTML/Reference", 1, mdn)
    assert not saved_robots("mdn").allows(
        "https://developer.mozilla.org/en-US/docs/Web/HTML/files/16031/x.png", UA
    )


def test_only_the_python_docs_follow_next_links_and_only_the_current_version() -> None:
    python = CONFIGS["python_docs"]
    assert python.follow_next is True
    assert CONFIGS["mdn"].follow_next is False
    assert in_scope("https://docs.python.org/3/library/json.html", 500, python)
    assert not in_scope("https://docs.python.org/3.9/library/json.html", 1, python)
    assert not saved_robots("python_docs").allows("https://docs.python.org/3.9/", UA)


def test_devdocs_is_rendered_in_the_browser_more_slowly() -> None:
    devdocs = CONFIGS["devdocs"]
    assert (devdocs.render, devdocs.wait_for, devdocs.not_found) == (
        "browser",
        "div._page h1",
        "._error",
    )
    assert devdocs.requests_per_second <= 1 / 3
    assert devdocs.seeds == ("https://devdocs.io/python~3.15/", "https://devdocs.io/javascript/")
    assert in_scope("https://devdocs.io/python~3.15/library/json", 2, devdocs)
    assert not in_scope("https://devdocs.io/python~3.9/library/json", 2, devdocs)
    assert not saved_robots("devdocs").allows("https://devdocs.io/settings", UA)


def test_only_devdocs_needs_the_browser() -> None:
    assert {site for site, config in CONFIGS.items() if config.render == "browser"} == {"devdocs"}


def test_a_browser_site_without_a_selector_to_wait_for_is_refused() -> None:
    with pytest.raises(ValueError, match="wait_for"):
        make_config(render="browser")
