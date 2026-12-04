import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { DeadLetters } from "../admin/DeadLetters";
import { StartCrawl } from "../admin/StartCrawl";
import { api, REFRESH_EVERY_MS } from "../api";
import { useMe } from "../auth";
import { formatShortTime, formatTime, siteLabel, withoutScheme } from "../format";
import { CRAWLS } from "../queryKeys";
import type { CrawlDetail, CrawlSummary, Health } from "../types";

// More squares than this would not fit the card; the number beside them is the real count.
const MAX_WORKER_SQUARES = 8;

function useHealth() {
  return useQuery({
    queryKey: ["health"],
    queryFn: () => api.get<Health>("/health"),
    refetchInterval: REFRESH_EVERY_MS,
  });
}

/** Whether the numbers below are live: green while the API answers and everything is up. */
function LiveLine() {
  const health = useHealth();
  if (health.isError) {
    return (
      <p className="live">
        <span className="dot down" />
        The API does not answer; trying again every {REFRESH_EVERY_MS / 1000} s
      </p>
    );
  }
  return (
    <p className="live">
      <span className={`dot ${health.data?.status ?? ""}`} />
      Live · updates every {REFRESH_EVERY_MS / 1000} s
    </p>
  );
}

function Light({ label, up }: { label: string; up: boolean }) {
  return (
    <div className="card">
      <div className="stat-label">{label}</div>
      <div className={`light ${up ? "up" : "down"}`}>{up ? "Up" : "Down"}</div>
    </div>
  );
}

/** Whether the crawler can work right now. */
function HealthCards() {
  const health = useHealth();
  if (!health.data) {
    return <p className="muted">{health.isError ? "The API does not answer." : "Checking…"}</p>;
  }
  const { database, redis, rabbitmq, queue_length, active_workers } = health.data;
  return (
    <section className="health" aria-label="System health">
      <Light label="Database" up={database} />
      <Light label="Redis" up={redis} />
      <Light label="RabbitMQ" up={rabbitmq} />
      <div className="card">
        <div className="stat-label">Queue length</div>
        <div className="number">{queue_length ?? "?"}</div>
        <div className="stat-label">jobs waiting</div>
      </div>
      <div className="card">
        <div className="stat-label">Active workers</div>
        <div className="workers">
          <span className="number">{active_workers}</span>
          <span className="squares" aria-hidden="true">
            {Array.from({ length: Math.min(active_workers, MAX_WORKER_SQUARES) }, (_, i) => (
              <span key={i} />
            ))}
          </span>
        </div>
        <div className="stat-label">answering ping</div>
      </div>
    </section>
  );
}

/** Pages done (saved, unchanged or given up) out of the pages queued so far. */
function Progress({ crawl }: { crawl: CrawlSummary }) {
  const done = crawl.pages_fetched + crawl.pages_failed;
  return (
    <div className="progress">
      <progress
        className={`bar ${crawl.status === "finished" ? "done" : ""}`}
        value={done}
        max={Math.max(crawl.pages_queued, 1)}
        aria-label={`Crawl ${crawl.id} progress`}
      />
      <span>
        {done} / {crawl.pages_queued}
      </span>
    </div>
  );
}

function CrawlsTable({
  crawls,
  shown,
  onSelect,
}: {
  crawls: CrawlSummary[];
  shown: number | null;
  onSelect: (id: number) => void;
}) {
  return (
    <div className="scroll-x">
      <table className="data crawls">
        <thead>
          <tr>
            <th>ID</th>
            <th>Site</th>
            <th>Mode</th>
            <th>Status</th>
            <th className="progress-cell">Progress</th>
            <th>Failed</th>
            <th>Started</th>
          </tr>
        </thead>
        <tbody>
          {crawls.map((crawl) => (
            <tr
              key={crawl.id}
              className={crawl.id === shown ? "selected" : undefined}
              onClick={() => onSelect(crawl.id)}
            >
              <td>
                <button
                  type="button"
                  className="link-button"
                  onClick={() => onSelect(crawl.id)}
                  aria-pressed={crawl.id === shown}
                >
                  #{crawl.id}
                </button>
              </td>
              <td>{siteLabel(crawl.site)}</td>
              <td>{crawl.mode}</td>
              <td>
                <span className={`pill ${crawl.status}`}>{crawl.status}</span>
              </td>
              <td className="progress-cell">
                <Progress crawl={crawl} />
              </td>
              <td className={crawl.pages_failed > 0 ? "failed" : undefined}>{crawl.pages_failed}</td>
              <td className="muted" title={formatTime(crawl.started_at)}>
                {formatShortTime(crawl.started_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** One crawl's results and problems. */
function CrawlPanel({ id }: { id: number }) {
  const crawl = useQuery({
    queryKey: ["crawl", id],
    queryFn: () => api.get<CrawlDetail>(`/crawls/${id}`),
    refetchInterval: REFRESH_EVERY_MS,
  });
  return (
    <aside className="card padded side" aria-label={`Crawl ${id} details`}>
      <div className="card-head">
        <h2>Crawl #{id}</h2>
        {crawl.data && (
          <span className="small muted">
            {siteLabel(crawl.data.site)} · {crawl.data.mode} · up to {crawl.data.max_pages}
          </span>
        )}
      </div>
      {crawl.isError && <p className="error">{crawl.error.message}</p>}
      {crawl.data && (
        <>
          <dl className="stats">
            <div>
              <dt>documents stored</dt>
              <dd>{crawl.data.documents_stored}</dd>
            </div>
            <div>
              <dt>pages fetched</dt>
              <dd>{crawl.data.pages_fetched}</dd>
            </div>
            <div className={crawl.data.rejected > 0 ? "warn" : undefined}>
              <dt>rejected</dt>
              <dd>{crawl.data.rejected}</dd>
            </div>
            <div className={crawl.data.dead_letters > 0 ? "bad" : undefined}>
              <dt>dead letters</dt>
              <dd>{crawl.data.dead_letters}</dd>
            </div>
          </dl>
          <div>
            <h3>Started from</h3>
            <p className="small mono url">{crawl.data.seeds.map(withoutScheme).join(", ")}</p>
          </div>
          <div>
            <h3>Recent rejections</h3>
            {crawl.data.last_rejections.length === 0 ? (
              <p className="small muted">None.</p>
            ) : (
              <ul className="problems">
                {crawl.data.last_rejections.map((rejection) => (
                  <li key={`${rejection.url} ${rejection.rejected_at}`}>
                    <strong>Rejected</strong>
                    <span>
                      <span className="mono url">{withoutScheme(rejection.url)}</span> · {rejection.reason}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </aside>
  );
}

export function Dashboard() {
  const me = useMe();
  const isAdmin = me.data?.role === "admin";
  const [selected, setSelected] = useState<number | null>(null);
  const crawls = useQuery({
    queryKey: CRAWLS,
    queryFn: () => api.get<CrawlSummary[]>("/crawls?limit=20"),
    refetchInterval: REFRESH_EVERY_MS,
  });
  // Until a row is clicked, the newest crawl's details are shown.
  const shown = selected ?? crawls.data?.[0]?.id ?? null;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Dashboard</h1>
          <LiveLine />
        </div>
      </div>
      <HealthCards />
      <div className="row">
        <section className="card wide" aria-label="Crawls">
          <div className="card-head">
            <h2>Crawls</h2>
            <span className="small muted">The last 20 · click a row for details</span>
          </div>
          {crawls.isError && <p className="empty error">{crawls.error.message}</p>}
          {crawls.isPending && <p className="empty muted">Loading crawls…</p>}
          {crawls.data?.length === 0 && <p className="empty muted">No crawls yet.</p>}
          {crawls.data && crawls.data.length > 0 && (
            <CrawlsTable crawls={crawls.data} shown={shown} onSelect={setSelected} />
          )}
        </section>
        {/* The form sits at the top, so an admin can start a crawl without scrolling. */}
        {(isAdmin || shown !== null) && (
          <div className="side stack">
            {isAdmin && <StartCrawl onStarted={(crawl) => setSelected(crawl.id)} />}
            {shown !== null && <CrawlPanel id={shown} />}
          </div>
        )}
      </div>
      {isAdmin && (
        <div className="row">
          <DeadLetters />
        </div>
      )}
    </>
  );
}
