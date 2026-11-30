from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from docs_crawler.crawler.links import extract_links
from docs_crawler.crawler.robots import RobotsPolicy
from docs_crawler.processing.blocks import TableBlock
from docs_crawler.processing.clean import clean_html
from docs_crawler.testsite.app import ServerSettings, create_app

BASE = "http://testserver"  # TestClient's host
UA = "DocsCrawler/0.1 (+https://github.com/RaefKrayem/docs-crawler; mailto:you@example.com)"
PAGES = 30


@pytest.fixture
def client() -> Iterator[TestClient]:
    # Both settings given, so a TESTSITE_* value in a developer's .env cannot leak in.
    with TestClient(create_app(ServerSettings(pages=PAGES, latency_ms=0))) as client:
        yield client


def get_html(client: TestClient, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200
    return response.text


# --- docs pages ---


def test_the_last_page_has_no_next_link_and_the_one_after_is_missing(client: TestClient) -> None:
    assert 'rel="next"' not in get_html(client, f"/docs/{PAGES}")
    assert client.get(f"/docs/{PAGES + 1}").status_code == 404


def test_home_redirects_to_the_first_page(client: TestClient) -> None:
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["Location"] == "/docs/1"


def test_a_page_cleans_into_title_and_blocks_without_menus(client: TestClient) -> None:
    page = clean_html(get_html(client, "/docs/10"), "testsite")

    assert page.title == "pathlib guide, part 10"
    tables = [block for block in page.blocks if isinstance(block, TableBlock)]
    assert len(tables) == 1
    assert tables[0].headers == ["Name", "Type", "Default"]
    assert tables[0].rows == [["pathlib_timeout", "float", "1"], ["pathlib_retries", "int", "3"]]
    assert "Testsite docs" not in str(page.blocks)  # the <nav> menu is dropped


def test_only_every_tenth_page_has_a_table(client: TestClient) -> None:
    page = clean_html(get_html(client, "/docs/11"), "testsite")
    assert not any(isinstance(block, TableBlock) for block in page.blocks)


def test_a_page_links_to_see_also_previous_and_next(client: TestClient) -> None:
    links = extract_links(get_html(client, "/docs/10"), f"{BASE}/docs/10", "testsite")
    assert [link.target_url for link in links] == [
        f"{BASE}/docs/11",  # see also: (10 * 7) % 30 + 1
        f"{BASE}/docs/9",
        f"{BASE}/docs/11",
    ]
    assert [link.text for link in links] == ["page 11", "Previous", "Next"]


def test_robots_txt_disallows_only_the_hidden_page_linked_from_page_one(
    client: TestClient,
) -> None:
    robots = client.get("/robots.txt")
    policy = RobotsPolicy.from_response(robots.status_code, robots.text)
    links = extract_links(get_html(client, "/docs/1"), f"{BASE}/docs/1", "testsite")

    assert f"{BASE}/docs/hidden/1" in [link.target_url for link in links]
    assert not policy.allows(f"{BASE}/docs/hidden/1", UA)
    assert policy.allows(f"{BASE}/docs/1", UA)


def test_the_page_count_comes_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.setenv("TESTSITE_PAGES", "5")
    with TestClient(create_app()) as client:
        assert client.get("/docs/5").status_code == 200
        assert client.get("/docs/6").status_code == 404


# --- fault endpoints ---


def test_status_sends_the_code_and_retry_after(client: TestClient) -> None:
    response = client.get("/status/429", params={"retry_after": 5})
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "5"


def test_status_304_has_no_body(client: TestClient) -> None:
    response = client.get("/status/304")
    assert (response.status_code, response.content) == (304, b"")


def test_flaky_fails_the_asked_number_of_times_then_works(client: TestClient) -> None:
    codes = [client.get("/flaky/demo", params={"fail": 2}).status_code for _ in range(4)]
    assert codes == [503, 503, 200, 200]


def test_flaky_counts_each_key_separately(client: TestClient) -> None:
    client.get("/flaky/first", params={"fail": 1})
    assert client.get("/flaky/second", params={"fail": 1}).status_code == 503


@pytest.mark.parametrize(
    "path",
    [
        "/slow/61",
        "/slow/-1",
        "/status/99",
        "/status/600",
        "/docs/0",
        "/flaky/Bad_Key",
        "/flaky/ok?status=200",
    ],
)
def test_out_of_range_input_is_refused(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 422


# --- editable pages ---


def test_an_unchanged_page_answers_304_to_its_etag(client: TestClient) -> None:
    first = client.get("/editable/intro")
    again = client.get("/editable/intro", headers={"If-None-Match": first.headers["ETag"]})

    assert first.status_code == 200
    assert "Original text of intro." in first.text
    assert (again.status_code, again.content) == (304, b"")
    assert again.headers["ETag"] == first.headers["ETag"]


def test_an_unchanged_page_answers_304_to_its_last_modified(client: TestClient) -> None:
    last_modified = client.get("/editable/intro").headers["Last-Modified"]
    again = client.get("/editable/intro", headers={"If-Modified-Since": last_modified})
    assert again.status_code == 304


def test_an_edit_changes_the_text_and_the_etag(client: TestClient) -> None:
    old_etag = client.get("/editable/intro").headers["ETag"]

    edit = client.put("/editable/intro", content="New text.\n\nSecond <b>part</b>.")
    after = client.get("/editable/intro", headers={"If-None-Match": old_etag})

    assert edit.status_code == 204
    assert after.status_code == 200
    assert after.headers["ETag"] != old_etag
    assert "<p>New text.</p><p>Second &lt;b&gt;part&lt;/b&gt;.</p>" in after.text  # escaped
    assert "Original text" not in after.text


def test_an_empty_edit_is_refused(client: TestClient) -> None:
    assert client.put("/editable/intro", content="  ").status_code == 422


# --- added for retries and versions ---


def test_flaky_can_fail_with_429_and_retry_after(client: TestClient) -> None:
    params = {"fail": 2, "status": 429, "retry_after": 5}
    answers = [client.get("/flaky/limits", params=params) for _ in range(3)]

    assert [answer.status_code for answer in answers] == [429, 429, 200]
    assert [answer.headers.get("Retry-After") for answer in answers] == ["5", "5", None]


def test_a_deleted_editable_page_is_gone_until_it_is_put_back(client: TestClient) -> None:
    assert client.delete("/editable/changelog").status_code == 204
    assert client.get("/editable/changelog").status_code == 410

    client.put("/editable/changelog", content="Back again.")

    back = client.get("/editable/changelog")
    assert back.status_code == 200
    assert "Back again." in back.text


def test_page_one_links_to_the_editable_pages(client: TestClient) -> None:
    links = extract_links(get_html(client, "/docs/1"), f"{BASE}/docs/1", "testsite")
    targets = [link.target_url for link in links]
    assert f"{BASE}/editable/intro" in targets
    assert f"{BASE}/editable/changelog" in targets


def test_a_docs_page_answers_304_to_its_etag_or_last_modified(client: TestClient) -> None:
    first = client.get("/docs/3")
    by_etag = client.get("/docs/3", headers={"If-None-Match": first.headers["ETag"]})
    by_date = client.get("/docs/3", headers={"If-Modified-Since": first.headers["Last-Modified"]})

    assert (by_etag.status_code, by_etag.content) == (304, b"")
    assert by_date.status_code == 304
    assert (
        client.get("/docs/4", headers={"If-None-Match": first.headers["ETag"]}).status_code == 200
    )
