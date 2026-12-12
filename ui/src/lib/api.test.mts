// Run with `npm test` (Node's built-in test runner; no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { canManage, canWrite, k8sSlug } from "./api.ts";

const fixture = JSON.parse(
  readFileSync(new URL("../../../tests/fixtures/slug-cases.json", import.meta.url), "utf8"),
) as { cases: { name: string; slug: string }[] };

test("k8sSlug matches the controller's _k8s_slug for every shared case", () => {
  // The app link on a release page is only right if both build the same slug.
  for (const { name, slug } of fixture.cases) {
    assert.equal(k8sSlug(name), slug, `slug of ${JSON.stringify(name)}`);
  }
});

test("only owners, editors and admins can deploy", () => {
  assert.equal(canWrite("owner"), true);
  assert.equal(canWrite("editor"), true);
  assert.equal(canWrite("admin"), true);
  assert.equal(canWrite("viewer"), false);
  assert.equal(canWrite(undefined), false);
});

test("only owners and admins can manage a project", () => {
  assert.equal(canManage("owner"), true);
  assert.equal(canManage("admin"), true);
  assert.equal(canManage("editor"), false);
  assert.equal(canManage("viewer"), false);
});
