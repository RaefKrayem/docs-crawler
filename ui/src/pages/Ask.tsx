import { useMutation, useQuery } from "@tanstack/react-query";
import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { api, REFRESH_EVERY_MS } from "../api";
import type { BackTo } from "../backTo";
import { BrandMark } from "../Brand";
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

const MODES: { value: AskMode; label: string; hint: string }[] = [
  { value: "rag", label: "RAG", hint: "RAG: keyword and vector search over the pages." },
  { value: "graph", label: "GraphRAG", hint: "GraphRAG: also follows the knowledge graph, for chains of facts." },
];

// Questions from the evaluation set that are answered well, one of each kind.
const EXAMPLES = [
  "In which Python version was the tomllib module added?",
  "How do you parse a JSON string into a value in Python and in JavaScript?",
  "json.loads raises an error when the input is not valid JSON; what is that error's base class, and what is the base class of that one?",
];

// The thread lives in the address (?id=…&id=…); a cap keeps the address short.
const MAX_THREAD = 20;

/**
 * Ask questions like in a chat: each question and its answer appear in a thread, with
 * the box to ask in at the bottom. The asks' ids live in the address, so the thread can
 * be shared, or come back to after a reload. Each question is answered on its own: the
 * model is not shown the earlier questions.
 */
export function Ask() {
  const [params, setParams] = useSearchParams();
  const ids = [...new Set(params.getAll("id"))];
  const [question, setQuestion] = useState("");
  // The question just asked, so its exchange brings itself into view once it loads.
  const [latest, setLatest] = useState<string | null>(null);

  function addToThread(created: AskCreated) {
    setLatest(created.id);
    const next = [...ids, created.id].slice(-MAX_THREAD);
    setParams(new URLSearchParams(next.map((id) => ["id", id])));
  }

  const backTo: BackTo = { path: `/ask?${params.toString()}`, label: "Back to the answer" };

  return (
    <div className="chat">
      <div className="page-head">
        <h1>Ask the docs</h1>
        {ids.length > 0 && (
          <button type="button" className="button secondary" onClick={() => setParams({})}>
            New chat
          </button>
        )}
      </div>
      {ids.length === 0 ? (
        <Welcome onPick={setQuestion} />
      ) : (
        <section className="thread" aria-label="Questions and answers">
          {ids.map((id) => (
            <Exchange key={id} id={id} backTo={backTo} scrollOnLoad={id === latest} />
          ))}
        </section>
      )}
      <Composer question={question} setQuestion={setQuestion} onAsked={addToThread} />
    </div>
  );
}

function Welcome({ onPick }: { onPick: (question: string) => void }) {
  return (
    <section className="welcome" aria-labelledby="welcome-title">
      <span className="avatar large">
        <BrandMark size={28} />
      </span>
      <h2 id="welcome-title">What do you want to know?</h2>
      <p className="muted">
        Ask about Python, JavaScript, HTML or HTTP. The answer comes only from the crawled pages, and every sentence
        cites the page it comes from.
      </p>
      <ul className="examples" aria-label="Example questions">
        {EXAMPLES.map((example) => (
          <li key={example}>
            <button type="button" onClick={() => onPick(example)}>
              {example}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Composer({
  question,
  setQuestion,
  onAsked,
}: {
  question: string;
  setQuestion: (question: string) => void;
  onAsked: (created: AskCreated) => void;
}) {
  const [mode, setMode] = useState<AskMode>("rag");
  const [site, setSite] = useState<Site | "">("");
  const send = useMutation({
    mutationFn: () =>
      api.post<AskCreated>("/ask", { question: question.trim(), mode, site: site === "" ? null : site }),
    onSuccess: (created) => {
      setQuestion("");
      onAsked(created);
    },
  });
  const ready = !send.isPending && question.trim().length >= 3;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (ready) send.mutate();
  }

  // Enter asks and Shift+Enter starts a new line, as in chat apps; not while an input
  // method is still composing a character.
  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }

  return (
    <div className="composer-dock">
      <form className="composer" onSubmit={submit} aria-label="Ask a question">
        <label htmlFor="ask-question" className="visually-hidden">
          Question
        </label>
        <textarea
          id="ask-question"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={onKeyDown}
          rows={2}
          minLength={3}
          maxLength={500}
          required
          placeholder="Ask about Python, JavaScript, HTML or HTTP…"
        />
        <div className="composer-bar">
          <div role="group" aria-label="Mode" className="segmented compact">
            {MODES.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-pressed={mode === option.value}
                title={option.hint}
                onClick={() => setMode(option.value)}
              >
                {option.label}
              </button>
            ))}
          </div>
          <label htmlFor="ask-site" className="visually-hidden">
            Site
          </label>
          <select id="ask-site" className="compact" value={site} onChange={(e) => setSite(e.target.value as Site | "")}>
            <option value="">All sites</option>
            {SITES.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <button type="submit" className="button send" disabled={!ready} aria-label={send.isPending ? "Asking" : "Ask"}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
              <path d="M12 19V5M5 12l7-7 7 7" />
            </svg>
          </button>
        </div>
        {send.isError && <p className="form-message error">{send.error.message}</p>}
      </form>
      <p className="small muted composer-note">
        {MODES.find((option) => option.value === mode)?.hint} Each question is answered on its own. Enter asks,
        Shift+Enter adds a line.
      </p>
    </div>
  );
}

/** One question on the right and its answer on the left; the answer is asked for every 2 s until it is ready. */
function Exchange({ id, backTo, scrollOnLoad }: { id: string; backTo: BackTo; scrollOnLoad: boolean }) {
  const ask = useQuery({
    queryKey: ["ask", id],
    queryFn: () => api.get<AskData>(`/ask/${encodeURIComponent(id)}`),
    refetchInterval: (query) => (query.state.data?.status === "pending" ? REFRESH_EVERY_MS : false),
  });
  const question = useRef<HTMLElement>(null);
  const loaded = ask.data !== undefined;

  useEffect(() => {
    if (scrollOnLoad && loaded) question.current?.scrollIntoView({ block: "start", behavior: "smooth" });
  }, [scrollOnLoad, loaded]);

  if (ask.isError) return <p className="error">{ask.error.message}</p>;
  if (!ask.data) return <p className="muted small">Loading…</p>;
  const data = ask.data;
  return (
    <>
      <article ref={question} className="message from-person" aria-label="Question">
        <p className="bubble">{data.question}</p>
        <p className="small muted">
          {data.mode === "graph" ? "GraphRAG" : "RAG"} · {data.site ? siteLabel(data.site) : "all sites"} ·{" "}
          {formatTime(data.created_at)}
        </p>
      </article>
      <article className="message from-model" aria-label="Answer">
        <span className="avatar">
          <BrandMark size={18} />
        </span>
        <div className="message-body">
          <Reply ask={data} backTo={backTo} />
        </div>
      </article>
    </>
  );
}

function Reply({ ask, backTo }: { ask: AskData; backTo: BackTo }) {
  if (ask.status === "pending") {
    return (
      <p className="live typing">
        <span className="typing-dots" aria-hidden="true">
          <span />
          <span />
          <span />
        </span>
        A model worker is writing the answer…
      </p>
    );
  }
  if (ask.status === "refused") {
    return (
      <p className="alert notice">Not answered: {ask.refusal_reason ?? "the sources do not answer the question"}.</p>
    );
  }
  if (ask.status === "failed") return <p className="error">The answer failed: {ask.error ?? "unknown error"}.</p>;
  if (!ask.answer) return null;
  return (
    <>
      <AnswerText askId={ask.id} answer={ask.answer} />
      {ask.answer.sentences.length > 0 && (
        <Sources askId={ask.id} answer={ask.answer} retrieved={ask.retrieved ?? []} backTo={backTo} />
      )}
      {ask.subgraph && ask.subgraph.edges.length > 0 && <Facts subgraph={ask.subgraph} />}
      {ask.answer.removed.length > 0 && (
        <details className="fold">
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

function sourceAnchor(askId: string, number: number): string {
  return `source-${askId}-${number}`;
}

/** Each sentence with the numbers of its sources; a number jumps to that source below. */
function AnswerText({ askId, answer }: { askId: string; answer: Answer }) {
  return (
    <div className="answer">
      {answer.sentences.map((sentence, index) => (
        <p key={index}>
          {sentence.text}
          {sourceNumbers(sentence.citations).map((number) => (
            <a key={number} href={`#${sourceAnchor(askId, number)}`} className="cite" aria-label={`Source ${number}`}>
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

function Sources({
  askId,
  answer,
  retrieved,
  backTo,
}: {
  askId: string;
  answer: Answer;
  retrieved: RetrievedChunk[];
  backTo: BackTo;
}) {
  const titleId = `sources-${askId}`;
  return (
    <section aria-labelledby={titleId}>
      <h3 id={titleId}>Sources</h3>
      <ol className="source-cards">
        {citedSources(answer, retrieved).map((source) => (
          <li key={source.number} id={sourceAnchor(askId, source.number)} className="card">
            <div className="source-head">
              <span className="cite static">{source.number}</span>
              <a href={source.url} target="_blank" rel="noopener noreferrer" className="mono url small">
                {withoutScheme(source.url)}
              </a>
            </div>
            {source.headingPath.length > 0 && <p className="small muted">{source.headingPath.join(" › ")}</p>}
            {source.quotes.map((quote) => (
              <blockquote key={quote}>{quote}</blockquote>
            ))}
            {source.documentId && (
              <Link to={`/documents/${source.documentId}`} state={backTo} className="small">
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
    <details className="fold">
      <summary>
        {subgraph.edges.length} graph {subgraph.edges.length === 1 ? "fact" : "facts"} used
      </summary>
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
    </details>
  );
}
