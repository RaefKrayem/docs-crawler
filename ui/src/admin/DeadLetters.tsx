import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, REFRESH_EVERY_MS } from "../api";
import { formatShortTime, formatTime, withoutScheme } from "../format";
import { CRAWLS } from "../queryKeys";
import type { DeadLetter, Retried } from "../types";

const DEAD_LETTERS = ["dead-letters"];

/** Admin only: jobs that kept failing, each with a button to send it back to the workers. */
export function DeadLetters() {
  const queryClient = useQueryClient();
  const letters = useQuery({
    queryKey: DEAD_LETTERS,
    queryFn: () => api.get<DeadLetter[]>("/dlq?limit=20"),
    refetchInterval: REFRESH_EVERY_MS,
  });
  const retry = useMutation({
    mutationFn: (id: number) => api.post<Retried>(`/dlq/${id}/retry`),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: DEAD_LETTERS });
      void queryClient.invalidateQueries({ queryKey: CRAWLS });
    },
  });

  return (
    <section className="card wide" aria-label="Dead letters">
      <div className="card-head">
        <h2>Dead letters</h2>
        <span className="admin-only">Admin only</span>
      </div>
      {retry.isError && (
        <p className="empty error">
          Dead letter #{retry.variables}: {retry.error.message}
        </p>
      )}
      {letters.isError && <p className="empty error">{letters.error.message}</p>}
      {letters.data?.length === 0 && <p className="empty muted">No dead letters: every job worked in the end.</p>}
      {letters.data && letters.data.length > 0 && (
        <div className="scroll-x">
          <table className="data dead-letters">
            <thead>
              <tr>
                <th>URL or job</th>
                <th>Job</th>
                <th>Last error</th>
                <th>Tries</th>
                <th>Failed at</th>
                <th>
                  <span className="visually-hidden">Action</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {letters.data.map((letter) => (
                <tr key={letter.id}>
                  <td className="url">{letter.url ? withoutScheme(letter.url) : letter.job_key}</td>
                  <td>{letter.crawl_id === null ? letter.kind : `crawl #${letter.crawl_id}`}</td>
                  <td className="error-text">{letter.last_error}</td>
                  <td>{letter.attempts}</td>
                  <td className="muted" title={formatTime(letter.created_at)}>
                    {formatShortTime(letter.created_at)}
                  </td>
                  <td>
                    {letter.retried_at === null ? (
                      <button
                        type="button"
                        className="button secondary"
                        onClick={() => retry.mutate(letter.id)}
                        disabled={retry.isPending && retry.variables === letter.id}
                      >
                        Retry
                      </button>
                    ) : (
                      <span className="pill ok" title={formatTime(letter.retried_at)}>
                        sent back
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
