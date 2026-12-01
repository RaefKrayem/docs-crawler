"""Link extraction: the links a page's article points to, as canonical URLs.

The crawler stores these as (source page, target URL, link text) and later follows the
in-scope ones. Only links inside the article count: menus and sidebars link to the whole
site and say nothing about the page. The one exception is a paginated site's "next" link,
which may sit outside the article (the Python docs put it in the page head).
"""

from bs4 import BeautifulSoup
from bs4.element import Tag
from pydantic import BaseModel, ConfigDict

from docs_crawler.crawler.urls import InvalidURLError, normalize_url
from docs_crawler.processing.clean import (
    Site,
    element_text,
    find_content_area,
    normalize_text,
    remove_noise,
)


class Link(BaseModel):
    """One link from a page's article. `text` is empty for links without text (images)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target_url: str
    text: str


# The page's pagination link: <link rel="next"> in the head, or <a rel="next"> in the page.
NEXT_SELECTOR = 'link[rel~="next"][href], a[rel~="next"][href]'


def extract_links(html: str, page_url: str, site: Site, *, follow_next: bool = False) -> list[Link]:
    """Return the article's links in page order, with canonical target URLs.

    `page_url` must be the URL the page was finally served from (after redirects), because
    relative links are resolved against it. Links that cannot be crawled (mailto:,
    javascript:, ...) and links back to the page itself (#section anchors) are skipped;
    the same target with the same text is kept once.

    With `follow_next`, the page's "next" link comes last, wherever it is in the page:
    that is how a paginated site (Site C) leads from one page to the next.

    Raises ContentNotFoundError if the page has no content area for `site`.
    """
    soup = BeautifulSoup(html, "lxml")
    content = find_content_area(soup, site)
    page = normalize_url(page_url)
    next_link = _next_link(soup, page) if follow_next else None  # before noise is removed
    remove_noise(content)

    links: list[Link] = []
    seen: set[Link] = set()
    for anchor in content.find_all("a", href=True):
        try:
            target = normalize_url(str(anchor["href"]), base=page)
        except InvalidURLError:
            continue
        link = Link(target_url=target, text=normalize_text(element_text(anchor)))
        if target != page and link not in seen:
            seen.add(link)
            links.append(link)
    if next_link is not None and next_link not in seen:
        links.append(next_link)
    return links


def _next_link(soup: BeautifulSoup, page: str) -> Link | None:
    """The page's "next" link, named by its title (head) or its text (anchor)."""
    element = soup.select_one(NEXT_SELECTOR)
    if element is None:
        return None
    try:
        target = normalize_url(str(element["href"]), base=page)
    except InvalidURLError:
        return None
    if target == page:
        return None
    return Link(target_url=target, text=_next_text(element))


def _next_text(element: Tag) -> str:
    if element.name == "link":
        return normalize_text(str(element.get("title") or "Next"))
    return normalize_text(element_text(element))
