import cytoscape, { type Core, type ElementDefinition, type StylesheetJson } from "cytoscape";
import { useEffect, useRef } from "react";

import type { Subgraph } from "./types";

/**
 * One color per node type, in the ontology's order (graph/ontology.md). The first seven
 * slots of a fixed categorical palette, checked for color-blind separation; every node
 * also shows its name, and the legend its type, so color is never the only cue.
 */
export const TYPE_COLORS: { type: string; color: string }[] = [
  { type: "Language", color: "#257de0" },
  { type: "Module", color: "#f47230" },
  { type: "Class", color: "#00b894" },
  { type: "Function", color: "#f2a600" },
  { type: "WebFeature", color: "#ee7fac" },
  { type: "Version", color: "#008a17" },
  { type: "Concept", color: "#6a4ce2" },
];
const OTHER_TYPE_COLOR = "#9aa1ad";

const TEXT = "#1f2937";
const MUTED = "#5b6474";
const LINE = "#c3c8d1";
const ACCENT = "#1d4ed8";
const SURFACE = "#ffffff";

const STYLE: StylesheetJson = [
  {
    selector: "node",
    style: {
      "background-color": "data(color)",
      label: "data(label)",
      color: TEXT,
      "font-family": "Inter, sans-serif",
      "font-size": 11,
      "text-valign": "bottom",
      "text-margin-y": 4,
      width: 18,
      height: 18,
      "border-width": 2,
      "border-color": SURFACE,
    },
  },
  { selector: "node.centre", style: { width: 28, height: 28, "font-weight": 600 } },
  { selector: "node:selected", style: { "border-color": ACCENT, "border-width": 3 } },
  {
    selector: "edge",
    style: {
      width: 1.5,
      "line-color": LINE,
      "target-arrow-color": LINE,
      "target-arrow-shape": "triangle",
      "curve-style": "bezier",
      label: "data(type)",
      "font-family": "Inter, sans-serif",
      "font-size": 8,
      color: MUTED,
      "text-rotation": "autorotate",
      "text-background-color": SURFACE,
      "text-background-opacity": 1,
      "text-background-padding": "1px",
      // Edge labels hide when zoomed far out; a click or the text list still shows them.
      "min-zoomed-font-size": 6,
    },
  },
  {
    selector: "edge:selected",
    style: { width: 3, "line-color": ACCENT, "target-arrow-color": ACCENT, color: ACCENT },
  },
];

export type Selection = { kind: "node"; id: number } | { kind: "edge"; id: number } | null;

export function typeColor(type: string): string {
  return TYPE_COLORS.find((known) => known.type === type)?.color ?? OTHER_TYPE_COLOR;
}

function elements(graph: Subgraph, centre: number): ElementDefinition[] {
  return [
    ...graph.nodes.map((node) => ({
      group: "nodes" as const,
      data: { id: `n${node.id}`, label: node.name, color: typeColor(node.type) },
      classes: node.id === centre ? "centre" : undefined,
    })),
    ...graph.edges.map((edge) => ({
      group: "edges" as const,
      data: { id: `e${edge.id}`, source: `n${edge.source}`, target: `n${edge.target}`, type: edge.type },
    })),
  ];
}

/** The graph drawn with Cytoscape; new nodes and edges are added in place, never redrawn. */
export function GraphCanvas({
  graph,
  centre,
  onSelect,
}: {
  graph: Subgraph;
  centre: number;
  onSelect: (selection: Selection) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const select = useRef(onSelect);
  const drawn = useRef(false);

  useEffect(() => {
    select.current = onSelect;
  }, [onSelect]);

  useEffect(() => {
    if (!box.current) {
      return;
    }
    const instance = cytoscape({ container: box.current, style: STYLE, minZoom: 0.2, maxZoom: 3 });
    instance.on("tap", "node", (event) => select.current({ kind: "node", id: Number(event.target.id().slice(1)) }));
    instance.on("tap", "edge", (event) => select.current({ kind: "edge", id: Number(event.target.id().slice(1)) }));
    instance.on("tap", (event) => {
      if (event.target === instance) {
        select.current(null);
      }
    });
    cy.current = instance;
    return () => {
      instance.destroy();
      cy.current = null;
    };
  }, []);

  useEffect(() => {
    const instance = cy.current;
    if (!instance) {
      return;
    }
    const added = instance.add(elements(graph, centre).filter((element) => instance.getElementById(String(element.data.id)).empty()));
    if (added.nonempty()) {
      // A force-directed layout. The first drawing starts from random places; later ones
      // start from where the nodes already are, so a node's new neighbours settle around
      // it instead of the whole graph moving.
      instance
        .layout({
          name: "cose",
          animate: false,
          randomize: !drawn.current,
          nodeDimensionsIncludeLabels: true,
          idealEdgeLength: () => 80,
          nodeRepulsion: () => 12000,
          padding: 30,
        })
        .run();
      drawn.current = true;
      instance.fit(undefined, 30);
    }
  }, [graph, centre]);

  return <div ref={box} className="graph-canvas" role="img" aria-label="The graph around the chosen node" />;
}
