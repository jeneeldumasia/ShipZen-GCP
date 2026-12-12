"use client";

import { useSyncExternalStore } from "react";
import { formatApiTime, parseApiTime, type TimeStyle } from "@/lib/time";

const subscribeNever = () => () => {};

/** An API timestamp in the viewer's time zone. The server (and hydration)
 *  render it in UTC, labelled as such, then the browser shows local time. */
export function LocalTime({ iso, style = "datetime" }: { iso: string; style?: TimeStyle }) {
  const inBrowser = useSyncExternalStore(subscribeNever, () => true, () => false);
  const text = inBrowser ? formatApiTime(iso, style) : formatApiTime(iso, style, "UTC");
  return (
    <time dateTime={parseApiTime(iso).toISOString()}>
      {text}{!inBrowser && style === "datetime" ? " UTC" : ""}
    </time>
  );
}
