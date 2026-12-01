import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { api } from "../api";
import { CRAWLS } from "../queryKeys";
import { type CrawlMode, type CrawlSummary, type Site, SITES } from "../types";

/** Admin only: queue a site's seeds for the workers. The API checks the role too. */
export function StartCrawl({ onStarted }: { onStarted: (crawl: CrawlSummary) => void }) {
  const queryClient = useQueryClient();
  const [site, setSite] = useState<Site>("testsite");
  const [mode, setMode] = useState<CrawlMode>("full");
  const [maxPages, setMaxPages] = useState("");
  const start = useMutation({
    mutationFn: () =>
      api.post<CrawlSummary>("/crawls", {
        site,
        mode,
        max_pages: maxPages === "" ? null : Number(maxPages),
      }),
    onSuccess: (crawl) => {
      void queryClient.invalidateQueries({ queryKey: CRAWLS });
      onStarted(crawl);
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    start.mutate();
  }

  return (
    <form className="start-crawl" onSubmit={submit}>
      <h2>Start a crawl</h2>
      <label>
        Site
        <select value={site} onChange={(e) => setSite(e.target.value as Site)}>
          {SITES.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
      <fieldset>
        <legend>Mode</legend>
        {(["full", "incremental"] as const).map((option) => (
          <label key={option}>
            <input type="radio" name="mode" checked={mode === option} onChange={() => setMode(option)} />
            {option}
          </label>
        ))}
      </fieldset>
      <label>
        Page cap
        <input
          type="number"
          min={1}
          step={1}
          placeholder="the site's own"
          value={maxPages}
          onChange={(e) => setMaxPages(e.target.value)}
        />
      </label>
      <button type="submit" disabled={start.isPending}>
        {start.isPending ? "Starting…" : "Start crawl"}
      </button>
      {start.isError && <p className="error">{start.error.message}</p>}
      {start.isSuccess && <p className="muted">Started crawl #{start.data.id}.</p>}
    </form>
  );
}
