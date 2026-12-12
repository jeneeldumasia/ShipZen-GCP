/**
 * Times from the API, shown in the viewer's own time zone.
 *
 * Most database columns are TIMESTAMP without a zone, holding UTC, so the API
 * sends them with no offset ("2026-12-12T07:00:00"). JavaScript reads such a
 * string as local time, which put every time shown in the browser off by the
 * viewer's offset (5h30 in India), and pages rendered on the server showed UTC
 * with no hint that it was UTC.
 */

/** An API timestamp as a Date: a string with no offset is UTC. */
export function parseApiTime(iso: string): Date {
  const hasZone = /(?:[zZ]|[+-]\d\d:?\d\d)$/.test(iso);
  return new Date(hasZone ? iso : `${iso}Z`);
}

export type TimeStyle = "datetime" | "date" | "longdate";

const FORMATS: Record<TimeStyle, Intl.DateTimeFormatOptions> = {
  datetime: { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" },
  date: { year: "numeric", month: "short", day: "numeric" },
  longdate: { year: "numeric", month: "long", day: "numeric" },
};

/** Formatted in timeZone, or the runtime's own zone when none is given. */
export function formatApiTime(iso: string, style: TimeStyle = "datetime", timeZone?: string): string {
  return parseApiTime(iso).toLocaleString("en-US", { ...FORMATS[style], timeZone });
}
