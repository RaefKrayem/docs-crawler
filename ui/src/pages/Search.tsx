import { useQuery } from "@tanstack/react-query";
import type { FormEvent } from "react";
import { Link, useLocation, useSearchParams } from "react-router";

import { api } from "../api";
import { siteLabel, withoutScheme } from "../format";
import { Marked } from "../Marked";
import { type SearchResults, SITES } from "../types";

// The API's default number of hits; a full page means there may be more.
const MAX_HITS = 20;

/** What the document page needs to offer "Back to results". */
export interface FromSearch {
  search: string; // the results page's ?q=…&site=…
}

/** The query and the site filter live in the address, so a search can be shared or gone back to. */
export function Search() {
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const q = (params.get("q") ?? "").trim();
  const siteParam = params.get("site") ?? "";
  const site = SITES.some((known) => known.value === siteParam) ? siteParam : "";

  const results = useQuery({
    queryKey: ["search", q, site],
    queryFn: () => api.get<SearchResults>(`/search?${new URLSearchParams(site ? { q, site } : { q })}`),
    enabled: q !== "",
  });

  function show(nextQ: string, nextSite: string) {
    const next: Record<string, string> = {};
    if (nextQ.trim()) next.q = nextQ.trim();
    if (nextSite) next.site = nextSite;
    setParams(next);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    show(String(new FormData(event.currentTarget).get("q") ?? ""), site);
  }

  const from: FromSearch = { search: location.search };
  const hits = results.data?.hits ?? [];

  return (
    <>
      <h1>Search the docs</h1>
      {/* key: a new address (Back, a shared link) puts its query back in the box */}
      <form role="search" className="searchbar" onSubmit={submit} key={q}>
        <div className="search-box">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#5b6474" strokeWidth="2" aria-hidden="true">
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            name="q"
            type="search"
            defaultValue={q}
            placeholder="e.g. json encoder"
            maxLength={200}
            aria-label="Search query"
          />
          <span className="hint">try "-pickle" to exclude a word</span>
        </div>
        <button type="submit" className="button">
          Search
        </button>
      </form>

      <div className="row">
        <aside className="site-filter" aria-labelledby="site-filter">
          <h2 id="site-filter">Site</h2>
          {[{ value: "", label: "All sites" }, ...SITES].map((option) => (
            <button
              key={option.value}
              type="button"
              aria-pressed={site === option.value}
              onClick={() => show(q, option.value)}
            >
              {option.label}
            </button>
          ))}
          <p>The query and the site stay in the address, so a search can be shared.</p>
        </aside>

        <section className="results" aria-label="Results">
          {q === "" && <p>Type words to find; the latest version of every page is searched.</p>}
          {results.isFetching && !results.data && <p>Searching…</p>}
          {results.isError && <p className="error">{results.error.message}</p>}
          {results.data && (
            <p>
              {hits.length === 0
                ? `No results for “${q}”.`
                : `${hits.length === MAX_HITS ? `The ${MAX_HITS} best` : hits.length} result${hits.length === 1 ? "" : "s"} · ranked by relevance`}
            </p>
          )}
          {hits.map((hit) => (
            <article key={hit.id} className="card hit">
              <div className="hit-meta">
                <span className="tag">{siteLabel(hit.site)}</span>
                <span className="mono">{withoutScheme(hit.url)}</span>
              </div>
              <Link to={`/documents/${hit.id}`} state={from} className="hit-title">
                <Marked html={hit.title_html} />
              </Link>
              <p>
                <Marked html={hit.snippet_html} />
              </p>
            </article>
          ))}
          {hits.length === MAX_HITS && <p>Add words to narrow the search.</p>}
        </section>
      </div>
    </>
  );
}
