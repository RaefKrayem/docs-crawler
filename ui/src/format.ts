import { SITES, type Site } from "./types";

/** A time from the API (ISO 8601, UTC) in the reader's own time zone. */
export function formatTime(iso: string | null): string {
  return iso === null ? "–" : new Date(iso).toLocaleString();
}

export function siteLabel(site: Site): string {
  return SITES.find((known) => known.value === site)?.label ?? site;
}
