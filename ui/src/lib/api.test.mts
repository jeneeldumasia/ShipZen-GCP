// Run with `npm test` (Node's built-in test runner; no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { ApiError, canManage, canWrite, isNotFound, k8sSlug, needsAttention, projectHeadline } from "./api.ts";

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

test("only a 404 or 403 from the API counts as not found", () => {
  // Anything else (API down, 500, expired sign-in) must reach the error page,
  // not tell the user their project doesn't exist.
  assert.equal(isNotFound(new ApiError("Project not found", 404)), true);
  assert.equal(isNotFound(new ApiError("No access", 403)), true);
  assert.equal(isNotFound(new ApiError("Server error", 500)), false);
  assert.equal(isNotFound(new ApiError("Unauthorized", 401)), false);
  assert.equal(isNotFound(new TypeError("fetch failed")), false);
  assert.equal(new ApiError("x", 404).message, "x");
});

test("a project list shows the project's status until it is Ready, then its app's", () => {
  assert.equal(projectHeadline({ status: "Provisioning", latest_deployment_state: null }), "Provisioning");
  assert.equal(projectHeadline({ status: "Failed", latest_deployment_state: "Running" }), "Failed");
  assert.equal(projectHeadline({ status: "Ready", latest_deployment_state: "Building" }), "Building");
  assert.equal(projectHeadline({ status: "Ready", latest_deployment_state: null }), "Ready");
});

test("a project whose newest deploy failed needs attention though it is Ready", () => {
  assert.equal(needsAttention({ status: "Ready", latest_deployment_state: "Failed" }), true);
  assert.equal(needsAttention({ status: "Provisioning", latest_deployment_state: null }), true);
  assert.equal(needsAttention({ status: "Ready", latest_deployment_state: "Running" }), false);
  assert.equal(needsAttention({ status: "Ready" }), false);
});
