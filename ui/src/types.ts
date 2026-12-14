// The API's answers, as the OpenAPI document at /api/docs describes them.

export type Role = "admin" | "viewer";
export type Site = "mdn" | "python_docs" | "devdocs" | "testsite";
export type CrawlMode = "full" | "incremental";

export const SITES: { value: Site; label: string }[] = [
  { value: "mdn", label: "MDN" },
  { value: "python_docs", label: "Python docs" },
  { value: "devdocs", label: "DevDocs" },
  { value: "testsite", label: "Test site" },
];

export interface Me {
  id: number;
  username: string;
  role: Role;
}

export interface Health {
  status: "ok" | "degraded" | "down";
  database: boolean;
  redis: boolean;
  rabbitmq: boolean;
  queue_length: number | null;
  active_workers: number;
}

export interface CrawlSummary {
  id: number;
  site: Site;
  mode: CrawlMode;
  status: "pending" | "running" | "finished" | "failed";
  max_pages: number;
  pages_queued: number;
  pages_fetched: number;
  pages_failed: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface CrawlDetail extends CrawlSummary {
  seeds: string[];
  documents_stored: number;
  rejected: number;
  last_rejections: { url: string; reason: string; rejected_at: string }[];
  dead_letters: number;
}

export type DeadLetterKind = "crawl" | "index" | "extract" | "ask";

export interface DeadLetter {
  id: number;
  kind: DeadLetterKind;
  crawl_id: number | null;
  url: string | null;
  job_key: string | null;
  last_error: string;
  attempts: number;
  created_at: string;
  retried_at: string | null;
}

export interface Retried {
  dead_letter_id: number;
  kind: DeadLetterKind;
  crawl_id: number | null;
  url: string | null;
}

export interface DocumentSummary {
  id: string;
  page_id: number;
  url: string;
  site: Site;
  title: string;
  version: number;
  crawled_at: string;
}

export interface DocumentList {
  total: number;
  items: DocumentSummary[];
}

export type Block =
  | { type: "heading"; heading_path: string[]; level: number; text: string }
  | { type: "paragraph"; heading_path: string[]; text: string }
  | { type: "list"; heading_path: string[]; ordered: boolean; items: string[] }
  | { type: "code"; heading_path: string[]; language: string | null; text: string }
  | {
      type: "table";
      heading_path: string[];
      caption: string | null;
      headers: string[];
      rows: string[][];
    };

export interface DocumentDetail extends DocumentSummary {
  content_hash: string;
  blocks: Block[];
  site_fields: Record<string, string>;
  links: { target_url: string; text: string }[];
  page_removed_at: string | null;
}

export interface Version {
  id: string;
  version: number;
  content_hash: string;
  crawled_at: string;
}

export interface RawPage {
  page_id: number;
  url: string;
  final_url: string;
  status_code: number;
  fetched_at: string;
  raw_html: string | null;
}

export interface SearchHit {
  id: string;
  url: string;
  site: Site;
  title: string;
  title_html: string; // HTML-escaped by the API, matches in <mark>
  snippet_html: string; // HTML-escaped by the API, matches in <mark>
  rank: number;
}

export interface SearchResults {
  query: string;
  hits: SearchHit[];
}

export type AskMode = "rag" | "graph";
export type AskStatus = "pending" | "done" | "refused" | "failed";

export interface AskCreated {
  id: string;
  status: AskStatus;
}

export interface Citation {
  source: number; // the source's number in the prompt, the same in every sentence
  chunk_id: number;
  url: string;
  heading_path: string[];
  quote: string;
}

export interface Answer {
  sentences: { text: string; citations: Citation[] }[];
  removed: string[]; // what the citation checks took out, and why
  refusal: string | null;
}

export interface RetrievedChunk {
  chunk_id: number;
  document_id: string;
  url: string;
  site: Site;
  heading_path: string[];
  distance: number | null;
  source: number | null; // its number in the answer's citations, if it was sent
}

export interface SubgraphNode {
  id: number;
  type: string;
  key: string;
  name: string;
  start: boolean; // found from a name in the question
}

export interface SubgraphEdge {
  id: number;
  type: string;
  source: number; // node ids
  target: number;
  props: Record<string, string>;
  confidence: number | null;
  proofs: { url: string; span: string; strength: number | null }[];
}

export interface Subgraph {
  nodes: SubgraphNode[];
  edges: SubgraphEdge[];
}

export interface Ask {
  id: string;
  question: string;
  mode: AskMode;
  site: Site | null;
  status: AskStatus;
  answer: Answer | null;
  refusal_reason: string | null;
  error: string | null;
  retrieved: RetrievedChunk[] | null;
  subgraph: Subgraph | null;
  created_at: string;
  answered_at: string | null;
}

/** A node found by name or alias (GET /graph/nodes). */
export interface GraphNode {
  id: number;
  type: string;
  key: string;
  name: string;
}
