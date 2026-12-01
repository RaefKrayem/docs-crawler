# Crawling compliance per site

How the crawler stays polite and within each site's rules. All facts were checked on
2026-11-30 and 2026-12-01 from the URLs given.

## Rules the crawler applies to every site

- **robots.txt**: fetched once an hour per site and shared by all workers (Redis). A link
  robots.txt disallows is never queued, and a disallowed seed stops the crawl before it
  starts. A robots.txt that fails (5xx, 429, no answer) blocks the site for 5 minutes
  (RFC 9309). A `Crawl-delay` can only slow the crawler down.
- **Rate**: at most **1 request per second per site, all workers together** (DevDocs:
  1 page every 3 seconds), enforced by a token bucket in Redis that every worker takes
  from. Adding workers never adds traffic to a site.
- **Retries**: only for answers that may pass (429, 5xx, timeouts), with growing random
  waits, never shorter than the site's `Retry-After`; at most 4 attempts, then the URL is
  set aside as a dead letter.
- **User-Agent**: `DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler; mailto:<contact>)`.
  The contact address is set in `.env` (`CRAWLER_USER_AGENT`) and never committed; the
  crawler refuses to start with a User-Agent that names no contact.
- **Scope**: each crawl stays under a few URL prefixes and stops at a page cap, so it is a
  sample of the site, not a mirror.
- **No logins, paywalls or CAPTCHAs**: none of the three sites needs them for the pages
  crawled, and the crawler sends no cookies or credentials.
- **Re-crawls**: incremental crawls send `If-None-Match` / `If-Modified-Since`, so an
  unchanged page costs the site a `304` with no body.

## Per site

| | MDN (Site A) | Python docs (Site C) | DevDocs (Site B) |
|---|---|---|---|
| **What is crawled** | `/en-US/docs/Web/JavaScript/`, `/Web/HTML/`, `/Web/HTTP/`, from their `Reference` pages; at most 300 pages | `https://docs.python.org/3/` (the current version, 3.15.2), following each page's "Next" link; at most 800 pages | `https://devdocs.io/python~3.15/` and `/javascript/`; at most 250 pages |
| **How** | HTTP | HTTP | One shared headless browser (the site needs JavaScript); its "Page not found" view counts as a 404 |
| **robots.txt** ([MDN](https://developer.mozilla.org/robots.txt), [Python](https://docs.python.org/robots.txt), [DevDocs](https://devdocs.io/robots.txt)) | Disallows `/api/`, `/*/files/`, `/media`; no Crawl-delay | Disallows `/dev`, `/release`, `/2/` and old `/3.x/` versions; `/3/` is allowed; no Crawl-delay | Disallows only `/settings`; no Crawl-delay |
| **Rate** | 1 request/s | 1 request/s | 1 page every 3 s; images, fonts, media and stylesheets are not loaded |
| **Licence of the content** | CC-BY-SA v2.5 or later; code samples since 2010 CC0 ([MDN licence page](https://developer.mozilla.org/en-US/docs/MDN/Writing_guidelines/Attrib_copyright_license)) | PSF License Version 2; code examples also Zero-Clause BSD ([History and License](https://docs.python.org/3/license.html)) | App: Mozilla Public License 2.0, and documents made with it should be attributed to DevDocs ([COPYRIGHT](https://github.com/freeCodeCamp/devdocs/blob/main/COPYRIGHT)); each documentation set keeps its own licence |
| **Validators for re-crawls** | ETag + Last-Modified | ETag + Last-Modified | None: changes are found by the content hash |
| **Login / paywall / CAPTCHA** | None | None | None |

## Use of the data

The crawled pages are used for a course project (ForwardMena Phase 1 and its Phase 2
search over the same data). The sample export in `export/` keeps each document's URL,
so every page can be attributed to its site, as the licences above require.
