import { SITES, type Site } from "./types";

/** A time from the API (ISO 8601, UTC) in the reader's own time zone. */
export function formatTime(iso: string | null): string {
  return iso === null ? "–" : new Date(iso).toLocaleString();
}

/** For tables: the hour and minute if it was today, otherwise the day ("Dec 1"). */
export function formatShortTime(iso: string | null): string {
  if (iso === null) {
    return "–";
  }
  const time = new Date(iso);
  return time.toDateString() === new Date().toDateString()
    ? time.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : time.toLocaleDateString([], { month: "short", day: "numeric" });
}

/** A day and time, short enough for a side panel ("Nov 30, 08:30 PM"). */
export function formatDayTime(iso: string): string {
  return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function siteLabel(site: Site): string {
  return SITES.find((known) => known.value === site)?.label ?? site;
}

/** A URL without "https://", which every crawled URL has. */
export function withoutScheme(url: string): string {
  return url.replace(/^https?:\/\//, "");
}
