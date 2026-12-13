import { useMutation, useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { api, REFRESH_EVERY_MS } from "../api";
import type { BackTo } from "../backTo";
import { formatTime, siteLabel, withoutScheme } from "../format";
import {
  type Answer,
  type Ask as AskData,
  type AskCreated,
  type AskMode,
  type Citation,
  type RetrievedChunk,
  type Site,
  SITES,
  type Subgraph,
} from "../types";

const MODES: { value: AskMode; label: string }[] = [
  { value: "rag", label: "RAG" },
  { value: "graph", label: "GraphRAG" },
];

/**
 * Ask a question; a model worker answers it with citations. The ask's id lives in the
 * address (?id=…), so an answer can be shared, or come back to after a reload, and the
 * page asks the API again every 2 s until the answer is ready.
 */
export function Ask() {
  const [params, setParams] = useSearchParams();
  const id = params.get("id") ?? "";
  const ask = useQuery({
    queryKey: ["ask", id],
    queryFn: () => api.get<AskData>(`/ask/${encodeURIComponent(id)}`),
    enabled: id !== "",
    refetchInterval: (query) => (query.state.data?.status === "pending" ? REFRESH_EVERY_MS : false),
  });

  return (
    <>
      <h1>Ask the docs</h1>
      <div className="row">
        <AskForm onAsked={(created) => setParams({ id: created.id })} />
        <section className="wide stack" aria-label="Answer">
          {id === "" && (
            <p className="muted">
              Ask about Python, JavaScript, HTML or HTTP. The answer comes only from the crawled pages, and every
              sentence cites the page it comes from.
            </p>
          )}
          {ask.isError && <p className="error">{ask.error.message}</p>}
          {ask.data && <AskView ask={ask.data} />}
        </section>
      </div>
    </>
  );
}

function AskForm({ onAsked }: { onAsked: (created: AskCreated) => void }) {
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<AskMode>("rag");
  const [site, setSite] = useState<Site | "">("");
  const send = useMutation({
    mutationFn: () =>
      api.post<AskCreated>("/ask", { question: question.trim(), mode, site: site === "" ? null : site }),
    onSuccess: onAsked,
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    send.mutate();
  }

  return (
    <form className="card padded side" onSubmit={submit} aria-label="Ask a question">
      <label className="field">
        Question
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          rows={4}
          minLength={3}
          maxLength={500}
          required
          placeholder="e.g. What does json.loads raise for invalid JSON, and what is its base class?"
        />
      </label>
      <div className="field">
        <span id="ask-mode-label">Mode</span>
        <div role="group" aria-labelledby="ask-mode-label" className="segmented">
          {MODES.map((option) => (
            <button key={option.value} type="button" aria-pressed={mode === option.value} onClick={() => setMode(option.value)}>
              {option.label}
            </button>
          ))}
        </div>
        {/* two lines for both texts, so switching the mode does not move the form */}
        <span className="small mode-hint">
          {mode === "rag"
            ? "Keyword and vector search over the pages."
            : "Also follows the knowledge graph, for chains of facts across pages."}
        </span>
      </div>
      <label className="field">
        Site
        <select value={site} onChange={(e) => setSite(e.target.value as Site | "")}>
          <option value="">All sites</option>
          {SITES.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" className="button" disabled={send.isPending || question.trim().length < 3}>
        {send.isPending ? "Asking…" : "Ask"}
      </button>
      {send.isError && <p className="form-message error">{send.error.message}</p>}
    </form>
  );
}

function AskView({ ask }: { ask: AskData }) {
  return (
    <>
      <article className="card padded ask-question">
        <div className="card-head">
          <h2>{ask.question}</h2>
          <span className={`pill ${ask.status === "done" ? "ok" : ask.status}`}>{ask.status}</span>
        </div>
        <p className="small muted">
          {ask.mode === "graph" ? "GraphRAG" : "RAG"} · {ask.site ? siteLabel(ask.site) : "all sites"} · asked{" "}
          {formatTime(ask.created_at)}
        </p>
        {ask.status === "pending" && <p className="live">A model worker is writing the answer…</p>}
        {ask.status === "refused" && (
          <p className="alert notice">Not answered: {ask.refusal_reason ?? "the sources do not answer the question"}.</p>
        )}
        {ask.status === "failed" && <p className="error">The answer failed: {ask.error ?? "unknown error"}.</p>}
        {ask.status === "done" && ask.answer && <AnswerText answer={ask.answer} />}
      </article>
      {ask.answer && ask.answer.sentences.length > 0 && (
        <Sources askId={ask.id} answer={ask.answer} retrieved={ask.retrieved ?? []} />
      )}
      {ask.subgraph && ask.subgraph.edges.length > 0 && <Facts subgraph={ask.subgraph} />}
      {ask.answer && ask.answer.removed.length > 0 && (
        <details className="card padded removed">
          <summary>
            {ask.answer.removed.length} {ask.answer.removed.length === 1 ? "thing" : "things"} removed by the citation
            checks
          </summary>
          <ul>
            {ask.answer.removed.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

/** Each sentence with the numbers of its sources; a number jumps to that source below. */
function AnswerText({ answer }: { answer: Answer }) {
  return (
    <div className="answer">
      {answer.sentences.map((sentence, index) => (
        <p key={index}>
          {sentence.text}
          {sourceNumbers(sentence.citations).map((number) => (
            <a key={number} href={`#source-${number}`} className="cite" aria-label={`Source ${number}`}>
              {number}
            </a>
          ))}
        </p>
      ))}
    </div>
  );
}

function sourceNumbers(citations: Citation[]): number[] {
  return [...new Set(citations.map((citation) => citation.source))].sort((a, b) => a - b);
}

interface Source {
  number: number;
  url: string;
  headingPath: string[];
  quotes: string[];
  documentId: string | null;
}

/** The cited sources in number order, each with every quote taken from it. */
function citedSources(answer: Answer, retrieved: RetrievedChunk[]): Source[] {
  const byNumber = new Map<number, Source>();
  for (const citation of answer.sentences.flatMap((sentence) => sentence.citations)) {
    const known = byNumber.get(citation.source);
    if (known) {
      if (!known.quotes.includes(citation.quote)) {
        byNumber.set(citation.source, { ...known, quotes: [...known.quotes, citation.quote] });
      }
      continue;
    }
    const chunk = retrieved.find((hit) => hit.chunk_id === citation.chunk_id);
    byNumber.set(citation.source, {
      number: citation.source,
      url: citation.url,
      headingPath: citation.heading_path,
      quotes: [citation.quote],
      documentId: chunk?.document_id ?? null,
    });
  }
  return [...byNumber.values()].sort((a, b) => a.number - b.number);
}

function backToAnswer(askId: string): BackTo {
  return { path: `/ask?id=${encodeURIComponent(askId)}`, label: "Back to the answer" };
}

function Sources({ askId, answer, retrieved }: { askId: string; answer: Answer; retrieved: RetrievedChunk[] }) {
  return (
    <section className="card padded" aria-labelledby="sources-title">
      <h2 id="sources-title">Sources</h2>
      <ol className="sources">
        {citedSources(answer, retrieved).map((source) => (
          <li key={source.number} id={`source-${source.number}`} value={source.number}>
            <a href={source.url} target="_blank" rel="noopener noreferrer" className="mono url">
              {withoutScheme(source.url)}
            </a>
            {source.headingPath.length > 0 && <p className="small muted">{source.headingPath.join(" › ")}</p>}
            {source.quotes.map((quote) => (
              <blockquote key={quote}>{quote}</blockquote>
            ))}
            {source.documentId && (
              <Link to={`/documents/${source.documentId}`} state={backToAnswer(askId)} className="small">
                Open the crawled copy
              </Link>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}

/** GraphRAG: the facts the model was shown, each with the page that states it. */
function Facts({ subgraph }: { subgraph: Subgraph }) {
  const names = new Map(subgraph.nodes.map((node) => [node.id, node.name]));
  return (
    <section className="card padded" aria-labelledby="facts-title">
      <h2 id="facts-title">Graph facts used</h2>
      <p className="small muted">
        Started from {subgraph.nodes.filter((node) => node.start).map((node) => node.name).join(", ") || "no name"}, the names
        found in the question, following up to 3 hops.
      </p>
      <ul className="facts">
        {subgraph.edges.map((edge) => {
          const proof = edge.proofs[0];
          return (
            <li key={edge.id}>
              <span className="mono">{names.get(edge.source)}</span> <span className="tag">{edge.type}</span>{" "}
              <span className="mono">{names.get(edge.target)}</span>
              {edge.confidence !== null && (
                <span className="small muted"> · confidence {edge.confidence.toFixed(1)}</span>
              )}
              {proof && (
                <>
                  {" · "}
                  <a href={proof.url} target="_blank" rel="noopener noreferrer" className="small" title={proof.span}>
                    {withoutScheme(proof.url)}
                  </a>
                </>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
