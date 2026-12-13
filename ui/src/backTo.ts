import { useLocation } from "react-router";

/** Where the document page's back link goes: the search results or the answer it was opened from. */
export interface BackTo {
  path: string; // with its query, e.g. /search?q=… or /ask?id=…
  label: string;
}

/** The page a document was opened from, kept while moving between versions and linked pages. */
export function useBackTo(): BackTo | null {
  const state: unknown = useLocation().state;
  if (
    typeof state === "object" &&
    state !== null &&
    "path" in state &&
    typeof state.path === "string" &&
    "label" in state &&
    typeof state.label === "string"
  ) {
    return { path: state.path, label: state.label };
  }
  return null;
}
