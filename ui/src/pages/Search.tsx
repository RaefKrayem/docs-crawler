import { useQuery } from "@tanstack/react-query";
import type { FormEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { api } from "../api";
import { siteLabel } from "../format";
import { Marked } from "../Marked";
import { type SearchResults, SITES } from "../types";

/** The query and the site filter live in the address, so a search can be shared or gone back to. */
export function Search() {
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

  return (
    <>
      <h1>Search</h1>
      {/* key: a new address (Back, a shared link) puts its query back in the box */}
      <form className="search" onSubmit={submit} key={q}>
        <input name="q" type="search" defaultValue={q} placeholder="e.g. json encoder" maxLength={200} aria-label="Search" />
        <select value={site} onChange={(e) => show(q, e.target.value)} aria-label="Site">
          <option value="">All sites</option>
          {SITES.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <button type="submit">Search</button>
      </form>

      {q === "" && <p className="muted">Type words to find; the latest version of every page is searched.</p>}
      {results.isFetching && !results.data && <p className="muted">Searching…</p>}
      {results.isError && <p className="error">{results.error.message}</p>}
      {results.data?.hits.length === 0 && <p className="muted">No results for “{q}”.</p>}
      {results.data && results.data.hits.length > 0 && (
        <ol className="hits">
          {results.data.hits.map((hit) => (
            <li key={hit.id}>
              <Link to={`/documents/${hit.id}`} className="hit-title">
                <Marked html={hit.title_html} />
              </Link>
              <div className="muted">
                {siteLabel(hit.site)} · <span className="url">{hit.url}</span>
              </div>
              <p>
                <Marked html={hit.snippet_html} />
              </p>
            </li>
          ))}
        </ol>
      )}
    </>
  );
}
