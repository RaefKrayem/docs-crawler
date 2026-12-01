# Sample export

A slice of each crawled site, made with `python -m docs_crawler.export_sample`.

| Site | File | Pages | Lines (document versions) | Size |
|---|---|---|---|---|
| `mdn` | `mdn.jsonl` | 120 | 120 | 3.4 MB |
| `python_docs` | `python_docs.jsonl` | 120 | 120 | 4.3 MB |
| `devdocs` | `devdocs.jsonl` | 120 | 120 | 2.1 MB |
| `testsite` | `testsite.jsonl` | 2 | 5 | 4 KB |

Each real site holds its first 120 pages by URL with every stored version (for
DevDocs that is its JavaScript docs, which sort before its Python docs). The
`testsite` file holds only the test site's pages that have several versions, the
local copies used to show versioning.

## Documents with several versions

- `http://testsite:8000/docs/1`: versions 1 to 2
- `http://testsite:8000/editable/intro`: versions 1 to 3

## One line

One JSON object per line (`.jsonl`; `.jsonl.gz` is the same, gzipped):

- `id`: the document version's id, the same for the same URL and version every time
- `url`, `site`, `title`, `version`, `crawled_at`, `content_hash` (SHA-256 of the
  cleaned title and blocks)
- `blocks`: the cleaned content in page order. Each block has a `type` (`heading`,
  `paragraph`, `list`, `code`, `table`) and the `heading_path` it sits under; tables keep
  their `headers` and `rows`
- `site_fields`: what the site's pages state clearly (MDN: `section`, `last_modified`;
  Python docs: `module`, `docs_version`; DevDocs: `doc_slug`, `doc_version`)
- `links`: the article's links (`target_url`, `text`)
- `page_removed_at`: when the page was found gone, or `null`

Every line was checked against the `CleanDocument` schema before it was written. Content
licences per site are in `docs/compliance.md`.
