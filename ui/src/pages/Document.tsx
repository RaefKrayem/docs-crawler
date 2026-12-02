import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation, useParams } from "react-router";

import { api } from "../api";
import { Blocks } from "../Blocks";
import { formatDayTime, formatTime, siteLabel, withoutScheme } from "../format";
import type { DocumentDetail, DocumentSummary, RawPage, Version } from "../types";
import type { FromSearch } from "./Search";

/** Every version of the page that `id` is one version of, oldest first. */
function useVersions(id: string) {
  return useQuery({
    queryKey: ["versions", id],
    queryFn: () => api.get<Version[]>(`/documents/${id}/versions`),
  });
}

/** The search this page was opened from, kept while moving between versions and linked pages. */
function useFromSearch(): FromSearch | null {
  const state: unknown = useLocation().state;
  if (typeof state === "object" && state !== null && "search" in state && typeof state.search === "string") {
    return { search: state.search };
  }
  return null;
}

function Versions({ id }: { id: string }) {
  const versions = useVersions(id);
  const from = useFromSearch();
  if (versions.isError) {
    return <p className="error">{versions.error.message}</p>;
  }
  return (
    <ol className="versions" reversed>
      {[...(versions.data ?? [])].reverse().map((version) => (
        <li key={version.id}>
          <Link
            to={`/documents/${version.id}`}
            state={from}
            aria-current={version.id === id ? "page" : undefined}
          >
            <span>
              <b>Version {version.version}</b>
              <br />
              <span className="small muted">
                {formatDayTime(version.crawled_at)}
                {version.id === id ? " · shown" : version.version === 1 ? " · first seen" : ""}
              </span>
            </span>
            <span className="mono" title={version.content_hash}>
              {version.content_hash.slice(0, 4)}…
            </span>
          </Link>
        </li>
      ))}
    </ol>
  );
}

function LinkedFrom({ id }: { id: string }) {
  const from = useFromSearch();
  const sources = useQuery({
    queryKey: ["linked-from", id],
    queryFn: () => api.get<DocumentSummary[]>(`/documents/${id}/linked-from`),
  });
  return (
    <section className="card padded" aria-labelledby="linked-from">
      <h2 id="linked-from">
        Linked from{" "}
        {sources.data && (
          <span>
            · {sources.data.length} page{sources.data.length === 1 ? "" : "s"}
          </span>
        )}
      </h2>
      {sources.isError && <p className="error">{sources.error.message}</p>}
      {sources.data?.length === 0 && <p className="small muted">No stored page links here.</p>}
      {sources.data && sources.data.length > 0 && (
        <ul className="linked-from">
          {sources.data.map((source) => (
            <li key={source.id}>
              <Link to={`/documents/${source.id}`} state={from}>
                {source.title}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** The page's latest answer as the crawler received it; loaded only when opened. */
function Raw({ pageId }: { pageId: number }) {
  const [open, setOpen] = useState(false);
  const raw = useQuery({
    queryKey: ["raw", pageId],
    queryFn: () => api.get<RawPage>(`/pages/${pageId}/raw`),
    enabled: open,
  });
  return (
    <details className="raw" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Raw HTML of the latest fetch</summary>
      {raw.isError && <p className="error">{raw.error.message}</p>}
      {raw.data && (
        <>
          <p className="muted">
            Status {raw.data.status_code} · fetched {formatTime(raw.data.fetched_at)} from{" "}
            <span className="url">{raw.data.final_url}</span>
          </p>
          <pre>{raw.data.raw_html ?? "(no HTML stored: a 304, or not an HTML answer)"}</pre>
        </>
      )}
    </details>
  );
}

function VersionTag({ id, version }: { id: string; version: number }) {
  const versions = useVersions(id);
  if (!versions.data) {
    return <span className="tag accent">Version {version}</span>;
  }
  const latest = Math.max(...versions.data.map((known) => known.version));
  return (
    <span className="tag accent">
      Version {version} of {latest}
      {version === latest && " · latest"}
    </span>
  );
}

export function Document() {
  const { id = "" } = useParams();
  const from = useFromSearch();
  const doc = useQuery({
    queryKey: ["document", id],
    queryFn: () => api.get<DocumentDetail>(`/documents/${id}`),
  });

  const back = from ? (
    <Link to={`/search${from.search}`} className="back">
      ← Back to the results
    </Link>
  ) : (
    <Link to="/search" className="back">
      ← Search
    </Link>
  );

  if (doc.isError) {
    return (
      <>
        <nav aria-label="Breadcrumb">{back}</nav>
        <p className="error">{doc.error.message}</p>
      </>
    );
  }
  if (!doc.data) {
    return <p className="muted">Loading…</p>;
  }
  const { title, site, version, crawled_at, url, page_removed_at, site_fields, blocks, page_id, content_hash } =
    doc.data;
  return (
    <>
      <nav aria-label="Breadcrumb">{back}</nav>
      <header className="card doc-head">
        <div className="tags">
          <span className="tag">{siteLabel(site)}</span>
          <VersionTag id={id} version={version} />
          {page_removed_at && <span className="tag danger">removed {formatTime(page_removed_at)}</span>}
          {Object.entries(site_fields).map(([name, value]) => (
            <span key={name} className="tag">
              {name.replaceAll("_", " ")}: {value}
            </span>
          ))}
        </div>
        <h1>{title}</h1>
        <div className="doc-meta">
          <span title={formatTime(crawled_at)}>Crawled {formatDayTime(crawled_at)}</span>
          <a href={url} target="_blank" rel="noopener noreferrer">
            {withoutScheme(url)} ↗
          </a>
          <span title={content_hash}>
            Hash <span className="mono">{content_hash.slice(0, 6)}…</span>
          </span>
        </div>
      </header>
      <div className="row">
        <article className="card doc-body wide">
          <Blocks blocks={blocks} title={title} />
          <Raw pageId={page_id} />
        </article>
        <aside className="doc-side">
          <section className="card padded" aria-labelledby="versions">
            <h2 id="versions">Version history</h2>
            <Versions id={id} />
          </section>
          <LinkedFrom id={id} />
        </aside>
      </div>
    </>
  );
}
