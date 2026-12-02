import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { api } from "../api";
import { Blocks } from "../Blocks";
import { formatTime, siteLabel } from "../format";
import type { DocumentDetail, DocumentSummary, RawPage, Version } from "../types";

function Versions({ id }: { id: string }) {
  const versions = useQuery({
    queryKey: ["versions", id],
    queryFn: () => api.get<Version[]>(`/documents/${id}/versions`),
  });
  if (versions.isError) {
    return <p className="error">{versions.error.message}</p>;
  }
  return (
    <ol className="versions" reversed>
      {[...(versions.data ?? [])].reverse().map((version) => (
        <li key={version.id} className={version.id === id ? "current" : undefined}>
          {version.id === id ? (
            <strong>Version {version.version} (shown)</strong>
          ) : (
            <Link to={`/documents/${version.id}`}>Version {version.version}</Link>
          )}
          <div className="muted">
            {formatTime(version.crawled_at)} · <code>{version.content_hash.slice(0, 10)}</code>
          </div>
        </li>
      ))}
    </ol>
  );
}

function LinkedFrom({ id }: { id: string }) {
  const sources = useQuery({
    queryKey: ["linked-from", id],
    queryFn: () => api.get<DocumentSummary[]>(`/documents/${id}/linked-from`),
  });
  if (sources.isError) {
    return <p className="error">{sources.error.message}</p>;
  }
  if (sources.data?.length === 0) {
    return <p className="muted">No stored page links here.</p>;
  }
  return (
    <ul className="linked-from">
      {sources.data?.map((source) => (
        <li key={source.id}>
          <Link to={`/documents/${source.id}`}>{source.title}</Link>
        </li>
      ))}
    </ul>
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
            HTTP {raw.data.status_code}, fetched {formatTime(raw.data.fetched_at)} from{" "}
            <span className="url">{raw.data.final_url}</span>
          </p>
          <pre>{raw.data.raw_html ?? "(no HTML stored: a 304, or not an HTML answer)"}</pre>
        </>
      )}
    </details>
  );
}

export function Document() {
  const { id = "" } = useParams();
  const doc = useQuery({
    queryKey: ["document", id],
    queryFn: () => api.get<DocumentDetail>(`/documents/${id}`),
  });

  if (doc.isError) {
    return <p className="error">{doc.error.message}</p>;
  }
  if (!doc.data) {
    return <p className="muted">Loading…</p>;
  }
  const { title, site, version, crawled_at, url, page_removed_at, site_fields, blocks, page_id } = doc.data;
  return (
    <div className="document">
      <article>
        <header>
          <h1>{title}</h1>
          <p className="muted">
            {siteLabel(site)} · version {version} · crawled {formatTime(crawled_at)}
            {page_removed_at && <span className="removed"> removed {formatTime(page_removed_at)}</span>}
          </p>
          <p>
            Source:{" "}
            <a href={url} target="_blank" rel="noopener noreferrer" className="url">
              {url}
            </a>
          </p>
          {Object.keys(site_fields).length > 0 && (
            <dl className="site-fields">
              {Object.entries(site_fields).map(([name, value]) => (
                <div key={name}>
                  <dt>{name.replaceAll("_", " ")}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
          )}
        </header>
        <Blocks blocks={blocks} title={title} />
        <Raw pageId={page_id} />
      </article>
      <aside>
        <h2>Versions</h2>
        <Versions id={id} />
        <h2>Linked from</h2>
        <LinkedFrom id={id} />
      </aside>
    </div>
  );
}
