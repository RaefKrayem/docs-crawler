import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { DeadLetters } from "../admin/DeadLetters";
import { StartCrawl } from "../admin/StartCrawl";
import { api, REFRESH_EVERY_MS } from "../api";
import { useMe } from "../auth";
import { formatTime, siteLabel } from "../format";
import { CRAWLS } from "../queryKeys";
import type { CrawlDetail, CrawlSummary, Health } from "../types";

function Light({ label, up }: { label: string; up: boolean }) {
  return <span className={`light ${up ? "up" : "down"}`}>{label}: {up ? "up" : "down"}</span>;
}

/** Whether the crawler can work right now. */
function HealthStrip() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api.get<Health>("/health"),
    refetchInterval: REFRESH_EVERY_MS,
  });
  if (!health.data) {
    return <p className="muted">{health.isError ? "The API does not answer." : "Checking…"}</p>;
  }
  const { database, redis, rabbitmq, queue_length, active_workers } = health.data;
  return (
    <section className="health">
      <Light label="Database" up={database} />
      <Light label="Redis" up={redis} />
      <Light label="RabbitMQ" up={rabbitmq} />
      <span>Queue: {queue_length ?? "?"} waiting</span>
      <span>Workers: {active_workers}</span>
    </section>
  );
}

/** Pages done (saved, unchanged or given up) out of the pages queued so far. */
function Progress({ crawl }: { crawl: CrawlSummary }) {
  const done = crawl.pages_fetched + crawl.pages_failed;
  return (
    <span className="progress">
      <progress value={done} max={Math.max(crawl.pages_queued, 1)} />
      {done} / {crawl.pages_queued}
      {crawl.pages_failed > 0 && <span className="error"> ({crawl.pages_failed} failed)</span>}
    </span>
  );
}

function CrawlsTable({ selected, onSelect }: { selected: number | null; onSelect: (id: number) => void }) {
  const crawls = useQuery({
    queryKey: CRAWLS,
    queryFn: () => api.get<CrawlSummary[]>("/crawls?limit=20"),
    refetchInterval: REFRESH_EVERY_MS,
  });
  if (crawls.isError) {
    return <p className="error">{crawls.error.message}</p>;
  }
  if (!crawls.data) {
    return <p className="muted">Loading crawls…</p>;
  }
  if (crawls.data.length === 0) {
    return <p className="muted">No crawls yet.</p>;
  }
  return (
    <table className="crawls">
      <thead>
        <tr>
          <th>Crawl</th>
          <th>Site</th>
          <th>Mode</th>
          <th>Status</th>
          <th>Progress</th>
          <th>Started</th>
          <th>Finished</th>
        </tr>
      </thead>
      <tbody>
        {crawls.data.map((crawl) => (
          <tr
            key={crawl.id}
            className={crawl.id === selected ? "selected" : undefined}
            onClick={() => onSelect(crawl.id)}
          >
            <td>
              <button type="button" className="link" onClick={() => onSelect(crawl.id)}>
                #{crawl.id}
              </button>
            </td>
            <td>{siteLabel(crawl.site)}</td>
            <td>{crawl.mode}</td>
            <td>
              <span className={`status ${crawl.status}`}>{crawl.status}</span>
            </td>
            <td>
              <Progress crawl={crawl} />
            </td>
            <td>{formatTime(crawl.started_at)}</td>
            <td>{formatTime(crawl.finished_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** One crawl's results and problems. */
function CrawlPanel({ id, onClose }: { id: number; onClose: () => void }) {
  const crawl = useQuery({
    queryKey: ["crawl", id],
    queryFn: () => api.get<CrawlDetail>(`/crawls/${id}`),
    refetchInterval: REFRESH_EVERY_MS,
  });
  return (
    <section className="panel">
      <header>
        <h2>Crawl #{id}</h2>
        <button type="button" onClick={onClose}>
          Close
        </button>
      </header>
      {crawl.isError && <p className="error">{crawl.error.message}</p>}
      {crawl.data && (
        <>
          <p>
            {siteLabel(crawl.data.site)}, {crawl.data.mode}, up to {crawl.data.max_pages} pages, from{" "}
            {crawl.data.seeds.join(", ")}
          </p>
          <ul className="counts">
            <li>
              <strong>{crawl.data.documents_stored}</strong> documents stored (new pages and new versions)
            </li>
            <li>
              <strong>{crawl.data.rejected}</strong> rejected by the schema
            </li>
            <li>
              <strong>{crawl.data.dead_letters}</strong> dead letters (URLs that kept failing)
            </li>
          </ul>
          {crawl.data.last_rejections.length > 0 && (
            <>
              <h3>Last rejections</h3>
              <ul>
                {crawl.data.last_rejections.map((rejection) => (
                  <li key={`${rejection.url} ${rejection.rejected_at}`}>
                    <span className="url">{rejection.url}</span>: {rejection.reason}
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
  );
}

export function Dashboard() {
  const me = useMe();
  const [selected, setSelected] = useState<number | null>(null);
  const isAdmin = me.data?.role === "admin";
  return (
    <>
      <h1>Dashboard</h1>
      <HealthStrip />
      {isAdmin && <StartCrawl onStarted={(crawl) => setSelected(crawl.id)} />}
      <h2>Crawls</h2>
      <CrawlsTable selected={selected} onSelect={setSelected} />
      {selected !== null && <CrawlPanel id={selected} onClose={() => setSelected(null)} />}
      {isAdmin && <DeadLetters />}
    </>
  );
}
