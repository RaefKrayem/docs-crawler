import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { api, newIdempotencyKey } from "../api";
import { CRAWLS } from "../queryKeys";
import { type CrawlMode, type CrawlSummary, type Site, SITES } from "../types";

const MODES: { value: CrawlMode; label: string }[] = [
  { value: "full", label: "Full" },
  { value: "incremental", label: "Incremental" },
];

/** Admin only: queue a site's seeds for the workers. The API checks the role too. */
export function StartCrawl({ onStarted }: { onStarted: (crawl: CrawlSummary) => void }) {
  const queryClient = useQueryClient();
  const [site, setSite] = useState<Site>("testsite");
  const [mode, setMode] = useState<CrawlMode>("full");
  const [maxPages, setMaxPages] = useState("");
  // One key per crawl the admin means to start: sending the same form again after a lost
  // answer reuses it, so the API starts the crawl once. A change to the form, or a
  // success, means a new crawl and a new key.
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);
  const start = useMutation({
    mutationFn: () =>
      api.post<CrawlSummary>(
        "/crawls",
        { site, mode, max_pages: maxPages === "" ? null : Number(maxPages) },
        { "Idempotency-Key": idempotencyKey },
      ),
    onSuccess: (crawl) => {
      setIdempotencyKey(newIdempotencyKey());
      void queryClient.invalidateQueries({ queryKey: CRAWLS });
      onStarted(crawl);
    },
  });

  function edit<T>(set: (value: T) => void): (value: T) => void {
    return (value) => {
      set(value);
      setIdempotencyKey(newIdempotencyKey());
    };
  }
  const changeSite = edit(setSite);
  const changeMode = edit(setMode);
  const changeMaxPages = edit(setMaxPages);

  function submit(event: FormEvent) {
    event.preventDefault();
    start.mutate();
  }

  return (
    <form className="card padded side" onSubmit={submit} aria-label="Start a crawl">
      <div className="card-head">
        <h2>Start a crawl</h2>
        <span className="admin-only">Admin only</span>
      </div>
      <label className="field">
        Site
        <select value={site} onChange={(e) => changeSite(e.target.value as Site)}>
          {SITES.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
      <div className="field">
        <span id="mode-label">Mode</span>
        <div role="group" aria-labelledby="mode-label" className="segmented">
          {MODES.map((option) => (
            <button
              key={option.value}
              type="button"
              aria-pressed={mode === option.value}
              onClick={() => changeMode(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>
      <label className="field">
        Page cap (optional)
        <input
          type="number"
          min={1}
          step={1}
          placeholder="the site's own"
          value={maxPages}
          onChange={(e) => changeMaxPages(e.target.value)}
        />
      </label>
      <button type="submit" className="button" disabled={start.isPending}>
        {start.isPending ? "Starting…" : "Start crawl"}
      </button>
      {start.isError && <p className="form-message error">{start.error.message}</p>}
      {start.isSuccess && <p className="form-message muted">Started crawl #{start.data.id}.</p>}
    </form>
  );
}
