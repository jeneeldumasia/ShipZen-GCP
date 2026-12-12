"use client";

import { useSyncExternalStore } from "react";

const subscribeNever = () => () => {};

function greetingFor(hour: number): string {
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

/** Greeting by the viewer's own clock. The page renders on the server, whose
 *  clock is UTC in the cluster, so it used to greet someone in India "Good
 *  morning" at 5 PM. The server and hydration render a neutral "Welcome back". */
export function Greeting() {
  const hour = useSyncExternalStore(subscribeNever, () => new Date().getHours(), () => null);
  return <>{hour === null ? "Welcome back" : greetingFor(hour)}.</>;
}
