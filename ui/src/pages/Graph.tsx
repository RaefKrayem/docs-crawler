import { useQueries, useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { api } from "../api";
import { withoutScheme } from "../format";
import { GraphCanvas, type Selection, TYPE_COLORS, typeColor } from "../GraphCanvas";
import type { GraphNode, Subgraph, SubgraphEdge } from "../types";

const DEPTHS = [1, 2] as const;
type Depth = (typeof DEPTHS)[number];

// Edges taken from each node, the strongest first: at depth 2 every neighbour adds its
// own, so fewer per node keep the drawing readable.
const FAN_OUT: Record<Depth, number> = { 1: 15, 2: 6 };
const EXPAND_FAN_OUT = 10;

function neighbours(id: number, depth: Depth | 1, fanOut: number) {
  return {
    queryKey: ["graph-neighbours", id, depth, fanOut],
    queryFn: () => api.get<Subgraph>(`/graph/nodes/${id}/neighbors?depth=${depth}&fan_out=${fanOut}`),
  };
}

/** The search, the chosen node and the depth live in the address, so a view can be shared. */
export function Graph() {
  const [params, setParams] = useSearchParams();
  const q = (params.get("q") ?? "").trim();
  const node = Number(params.get("node") ?? "") || null;
  const depth: Depth = params.get("depth") === "2" ? 2 : 1;

  const found = useQuery({
    queryKey: ["graph-nodes", q],
    queryFn: () => api.get<GraphNode[]>(`/graph/nodes?${new URLSearchParams({ q })}`),
    enabled: q !== "",
  });

  function show(next: { q?: string; node?: number | null; depth?: Depth }) {
    const values: Record<string, string> = {};
    const nextQ = next.q ?? q;
    const nextNode = next.node === undefined ? node : next.node;
    if (nextQ) values.q = nextQ;
    if (nextNode) values.node = String(nextNode);
    values.depth = String(next.depth ?? depth);
    setParams(values);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    show({ q: String(new FormData(event.currentTarget).get("q") ?? "").trim() });
  }

  return (
    <>
      <h1>Knowledge graph</h1>
      <div className="row">
        <aside className="side stack">
          {/* key: a new address (Back, a shared link) puts its query back in the box */}
          <form role="search" className="card padded" onSubmit={submit} key={q} aria-label="Find a node">
            <label className="field">
              Find a node by name
              <input name="q" type="search" defaultValue={q} placeholder="e.g. json.loads" maxLength={200} />
            </label>
            <button type="submit" className="button">
              Find
            </button>
            {found.isError && <p className="form-message error">{found.error.message}</p>}
            {found.data && found.data.length === 0 && <p className="form-message muted">No node has that name.</p>}
            {found.data && found.data.length > 0 && (
              <ul className="node-results">
                {found.data.map((hit) => (
                  <li key={hit.id}>
                    <button type="button" aria-pressed={hit.id === node} onClick={() => show({ node: hit.id })}>
                      <span className="swatch" style={{ background: typeColor(hit.type) }} aria-hidden="true" />
                      <span className="mono">{hit.name}</span>
                      <span className="small muted">{hit.type}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </form>
          <div className="card padded">
            <div className="field">
              <span id="depth-label">Hops from the node</span>
              <div role="group" aria-labelledby="depth-label" className="segmented">
                {DEPTHS.map((value) => (
                  <button key={value} type="button" aria-pressed={depth === value} onClick={() => show({ depth: value })}>
                    {value}
                  </button>
                ))}
              </div>
            </div>
            <Legend />
          </div>
        </aside>
        <section className="wide stack" aria-label="Graph">
          {node === null ? (
            <p className="muted">
              Find a node, then pick it to see its neighbourhood. Click a node to add its own neighbours; click an edge to
              see the pages that state it.
            </p>
          ) : (
            // key: another node or depth starts a new drawing, without the old one's additions
            <GraphView key={`${node}-${depth}`} centre={node} depth={depth} />
          )}
        </section>
      </div>
    </>
  );
}

function Legend() {
  return (
    <ul className="legend" aria-label="Node types">
      {TYPE_COLORS.map(({ type, color }) => (
        <li key={type}>
          <span className="swatch" style={{ background: color }} aria-hidden="true" />
          {type}
        </li>
      ))}
    </ul>
  );
}

/** Nodes and edges of several subgraphs, each once. */
function merge(parts: Subgraph[]): Subgraph {
  const nodes = new Map(parts.flatMap((part) => part.nodes.map((n) => [n.id, n] as const)));
  const edges = new Map(parts.flatMap((part) => part.edges.map((e) => [e.id, e] as const)));
  return { nodes: [...nodes.values()], edges: [...edges.values()] };
}

function GraphView({ centre, depth }: { centre: number; depth: Depth }) {
  const base = useQuery(neighbours(centre, depth, FAN_OUT[depth]));
  const [expanded, setExpanded] = useState<number[]>([]);
  const added = useQueries({ queries: expanded.map((id) => neighbours(id, 1, EXPAND_FAN_OUT)) });
  const [selection, setSelection] = useState<Selection>(null);

  if (base.isError) {
    return <p className="error">{base.error.message}</p>;
  }
  if (!base.data) {
    return <p className="muted">Loading the graph…</p>;
  }
  const graph = merge([base.data, ...added.flatMap((query) => (query.data ? [query.data] : []))]);
  const names = new Map(graph.nodes.map((n) => [n.id, n.name]));
  const centreNode = graph.nodes.find((n) => n.id === centre);
  const expanding = added.some((query) => query.isFetching);

  function choose(next: Selection) {
    setSelection(next);
    if (next?.kind === "node" && next.id !== centre) {
      setExpanded((ids) => (ids.includes(next.id) ? ids : [...ids, next.id]));
    }
  }

  return (
    <>
      <div className="card graph-card">
        <div className="card-head">
          <h2>
            {centreNode?.name ?? `Node ${centre}`} <span className="small muted">{centreNode?.type}</span>
          </h2>
          <span className="small muted">
            {expanding ? "Adding neighbours…" : `${graph.nodes.length} nodes · ${graph.edges.length} facts`}
          </span>
        </div>
        {graph.edges.length === 0 && <p className="empty muted">No facts were found around this node.</p>}
        <GraphCanvas graph={graph} centre={centre} onSelect={choose} />
      </div>
      {selection?.kind === "edge" && <EdgeDetails edge={graph.edges.find((e) => e.id === selection.id)} names={names} />}
      {selection?.kind === "node" && (
        <NodeDetails node={graph.nodes.find((n) => n.id === selection.id)} centre={centre} depth={depth} />
      )}
      <details className="card padded facts-list">
        <summary>All {graph.edges.length} facts as text</summary>
        <ul>
          {graph.edges.map((edge) => (
            <li key={edge.id}>
              <button type="button" className="link-button" onClick={() => setSelection({ kind: "edge", id: edge.id })}>
                {names.get(edge.source)} <span className="tag">{edge.type}</span> {names.get(edge.target)}
              </button>
              {Object.entries(edge.props).map(([key, value]) => (
                <span key={key} className="small muted">
                  {" "}
                  · {key}: {value}
                </span>
              ))}
            </li>
          ))}
        </ul>
      </details>
    </>
  );
}

function EdgeDetails({ edge, names }: { edge: SubgraphEdge | undefined; names: Map<number, string> }) {
  if (!edge) {
    return null;
  }
  const props = Object.entries(edge.props);
  return (
    <section className="card padded" aria-labelledby="edge-title">
      <h2 id="edge-title">
        <span className="mono">{names.get(edge.source)}</span> <span className="tag">{edge.type}</span>{" "}
        <span className="mono">{names.get(edge.target)}</span>
      </h2>
      <p className="small muted">
        {edge.confidence === null
          ? "Made by code from the page's own fields or structure, not by the model."
          : `Confidence ${edge.confidence.toFixed(1)}: how clearly the strongest text below states it.`}
        {props.length > 0 && ` · ${props.map(([key, value]) => `${key}: ${value}`).join(" · ")}`}
      </p>
      <ol className="sources">
        {edge.proofs.map((proof) => (
          <li key={`${proof.url}|${proof.span}`}>
            <a href={proof.url} target="_blank" rel="noopener noreferrer" className="mono url">
              {withoutScheme(proof.url)}
            </a>
            <blockquote>{proof.span}</blockquote>
            {proof.strength !== null && <p className="small muted">Strength {proof.strength} of 10</p>}
          </li>
        ))}
      </ol>
    </section>
  );
}

function NodeDetails({
  node,
  centre,
  depth,
}: {
  node: Subgraph["nodes"][number] | undefined;
  centre: number;
  depth: Depth;
}) {
  if (!node) {
    return null;
  }
  return (
    <section className="card padded" aria-labelledby="node-title">
      <h2 id="node-title" className="mono">
        {node.name}
      </h2>
      <p className="small muted">
        <span className="tag">{node.type}</span> key <span className="mono">{node.key}</span>
        {node.id !== centre && " · its neighbours were added to the drawing"}
      </p>
      {node.id !== centre && (
        <Link to={`/graph?node=${node.id}&depth=${depth}`} className="small">
          Start the graph from this node
        </Link>
      )}
    </section>
  );
}
