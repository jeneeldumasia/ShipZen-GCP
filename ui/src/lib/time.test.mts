import { test } from "node:test";
import assert from "node:assert/strict";

import { formatApiTime, parseApiTime } from "./time.ts";

test("an API timestamp with no offset is UTC", () => {
  assert.equal(parseApiTime("2026-12-12T07:00:00").toISOString(), "2026-12-12T07:00:00.000Z");
  assert.equal(parseApiTime("2026-12-12T07:00:00.123456").toISOString(), "2026-12-12T07:00:00.123Z");
});

test("an API timestamp with an offset keeps it", () => {
  assert.equal(parseApiTime("2026-12-12T07:00:00+00:00").toISOString(), "2026-12-12T07:00:00.000Z");
  assert.equal(parseApiTime("2026-12-12T12:30:00+05:30").toISOString(), "2026-12-12T07:00:00.000Z");
  assert.equal(parseApiTime("2026-12-12T07:00:00Z").toISOString(), "2026-12-12T07:00:00.000Z");
});

test("times are shown in the viewer's zone", () => {
  assert.equal(formatApiTime("2026-12-12T07:00:00", "datetime", "Asia/Kolkata"), "Dec 12, 12:30 PM");
  assert.equal(formatApiTime("2026-12-12T20:00:00", "date", "Asia/Kolkata"), "Dec 13, 2026");
  assert.equal(formatApiTime("2026-12-12T07:00:00", "longdate", "UTC"), "December 12, 2026");
});
