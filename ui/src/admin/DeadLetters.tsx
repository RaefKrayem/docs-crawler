import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, REFRESH_EVERY_MS } from "../api";
import { formatTime } from "../format";
import { CRAWLS } from "../queryKeys";
import type { DeadLetter, Retried } from "../types";

const DEAD_LETTERS = ["dead-letters"];

/** Admin only: URLs that kept failing, each with a button to send it back to the workers. */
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
    <section>
      <h2>Dead letters</h2>
      {retry.isError && (
        <p className="error">
          Dead letter #{retry.variables}: {retry.error.message}
        </p>
      )}
      {letters.isError && <p className="error">{letters.error.message}</p>}
      {letters.data?.length === 0 && <p className="muted">No dead letters.</p>}
      {letters.data && letters.data.length > 0 && (
        <table className="dead-letters">
          <thead>
            <tr>
              <th>#</th>
              <th>Crawl</th>
              <th>URL</th>
              <th>Last error</th>
              <th>Attempts</th>
              <th>Failed at</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {letters.data.map((letter) => (
              <tr key={letter.id}>
                <td>{letter.id}</td>
                <td>#{letter.crawl_id}</td>
                <td className="url">{letter.url}</td>
                <td>{letter.last_error}</td>
                <td>{letter.attempts}</td>
                <td>{formatTime(letter.created_at)}</td>
                <td>
                  {letter.retried_at === null ? (
                    <button
                      type="button"
                      onClick={() => retry.mutate(letter.id)}
                      disabled={retry.isPending && retry.variables === letter.id}
                    >
                      Retry
                    </button>
                  ) : (
                    <span className="muted">sent back {formatTime(letter.retried_at)}</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
