import { createElement } from "react";

import type { Block } from "./types";

type HeadingTag = "h2" | "h3" | "h4" | "h5" | "h6";

/** The page's own h1 is the document title, so content headings start at h2. */
function headingTag(level: number): HeadingTag {
  return `h${Math.min(Math.max(level, 2), 6)}` as HeadingTag;
}

function BlockView({ block }: { block: Block }) {
  switch (block.type) {
    case "heading":
      return createElement(headingTag(block.level), null, block.text);
    case "paragraph":
      return <p>{block.text}</p>;
    case "list": {
      const items = block.items.map((item, i) => <li key={i}>{item}</li>);
      return block.ordered ? <ol>{items}</ol> : <ul>{items}</ul>;
    }
    case "code":
      return (
        <figure className="code">
          {block.language && <figcaption>{block.language}</figcaption>}
          <pre>
            <code>{block.text}</code>
          </pre>
        </figure>
      );
    case "table":
      return (
        <div className="table-scroll">
          <table className="content-table">
            {block.caption && <caption>{block.caption}</caption>}
            {block.headers.length > 0 && (
              <thead>
                <tr>
                  {block.headers.map((header, i) => (
                    <th key={i}>{header}</th>
                  ))}
                </tr>
              </thead>
            )}
            <tbody>
              {block.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, c) => (
                    <td key={c}>{cell}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
  }
}

/** A cleaned page, block by block. Every text is rendered as text, never as HTML. */
export function Blocks({ blocks, title }: { blocks: Block[]; title: string }) {
  const [first] = blocks;
  const repeatsTitle = first?.type === "heading" && first.level === 1 && first.text === title;
  return (
    <div className="blocks">
      {(repeatsTitle ? blocks.slice(1) : blocks).map((block, i) => (
        <BlockView key={i} block={block} />
      ))}
    </div>
  );
}
