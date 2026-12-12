// Run with `npm test` (Node's built-in test runner; no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  ApiError, apiErrorMessage, auditActor, describeTrigger, projectAppUrl, releaseUrl, rollbackQuestion, pageNumber, shownState, canManage, canWrite, describeAudit, isNotFound, k8sSlug, needsAttention, projectHeadline,
} from "./api.ts";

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

test("activity entries read as sentences", () => {
  assert.equal(describeAudit({ action: "DEPLOY", details: { branch: "main" } }), "deployed main");
  assert.equal(describeAudit({ action: "TRANSFER_OWNERSHIP", details: { email: "a@b.co" } }), "handed the project to a@b.co");
  assert.equal(describeAudit({ action: "SET_BRANCH", details: { branch: "dev", from: "main" } }), "set pushes to dev to deploy automatically");
  assert.equal(describeAudit({ action: "UPDATE_MEMBER_ROLE", details: { email: "a@b.co", from: "viewer", role: "editor" } }), "made a@b.co an editor");
  assert.equal(describeAudit({ action: "IMPORT_ENV", details: { added: ["A", "B"], updated: ["C"] } }), "imported 3 variables from a .env file");
  assert.equal(describeAudit({ action: "WEBHOOK_DEPLOY", details: { branch: "dev" } }), "deployed a push to dev");
  assert.equal(describeAudit({ action: "PREVIEW_DEPLOY", details: { pr_number: 12 } }), "started a preview for pull request #12");
  assert.equal(describeAudit({ action: "UPDATE_SECRET", details: { key: "DB_URL" } }), "set the secret DB_URL");
  assert.equal(describeAudit({ action: "SET_SUBDOMAIN", details: { subdomain: null } }), "removed the custom name");
  assert.equal(describeAudit({ action: "ADD_MEMBER", details: { email: "b@example.com", role: "editor" } }),
               "added b@example.com as editor");
  assert.equal(describeAudit({ action: "REMOVE_MEMBER", details: { email: null } }), "removed a member");
  assert.equal(describeAudit({ action: "SOMETHING_NEW", details: {} }), "something new");
});

test("activity names people by email and GitHub's actions as GitHub", () => {
  assert.equal(auditActor({ user_id: "u1", user_email: "a@example.com" }), "a@example.com");
  assert.equal(auditActor({ user_id: "webhook", user_email: null }), "GitHub");
  assert.equal(auditActor({ user_id: "github-app" }), "GitHub");
  assert.equal(auditActor({ user_id: "other", user_email: null }), "A teammate");
});

test("an earlier release kept at 0 replicas shows as Standby", () => {
  assert.equal(shownState({ state: "Running", replicas: 0, kind: "production" }), "Standby");
  assert.equal(shownState({ state: "Running", replicas: 0 }), "Standby");
  assert.equal(shownState({ state: "Running", replicas: 1, kind: "production" }), "Running");
  assert.equal(shownState({ state: "Running", replicas: 0, kind: "preview" }), "Running");
  assert.equal(shownState({ state: "Failed", replicas: 0 }), "Failed");
});

test("a ?page= value becomes a page number from 1", () => {
  assert.equal(pageNumber(undefined), 1);
  assert.equal(pageNumber("3"), 3);
  assert.equal(pageNumber(["2", "5"]), 2);
  for (const bad of ["0", "-1", "2.5", "abc", ""]) assert.equal(pageNumber(bad), 1);
  assert.equal(pageNumber("99999999"), 10000);
});

test("a project's app address: vanity name first, else the live release's", () => {
  const p = { name: "My App", subdomain: null, live_deployment_id: "abcdef1234567890" };
  assert.equal(releaseUrl("abcdef1234567890", "My App", "shipzen.example.com"),
    "https://abcdef12-my-app-shipzen.example.com");
  assert.equal(projectAppUrl(p, true, "shipzen.example.com"), "https://abcdef12-my-app-shipzen.example.com");
  assert.equal(projectAppUrl({ ...p, subdomain: "myapp" }, true, "shipzen.example.com"),
    "https://myapp-shipzen.example.com");
  assert.equal(projectAppUrl(p, false, "shipzen.example.com"), null);
  assert.equal(projectAppUrl({ ...p, live_deployment_id: null }, true, "shipzen.example.com"), null);
  assert.equal(projectAppUrl(p, true, undefined), null);
});

test("the Roll back question names the release and says how long it takes", () => {
  assert.equal(
    rollbackQuestion({ deployment_id: "abcdef1234", commit_sha: "1234567890", commit_message: "Fix login\n\nbody",
      created_at: null, instant: true }),
    'Roll back to 1234567 "Fix login"? It\'s still running, so the switch is immediate.');
  assert.match(
    rollbackQuestion({ deployment_id: "abcdef1234", commit_sha: null, commit_message: null, created_at: null, instant: false }),
    /^Roll back to release abcdef12\? Its image is deployed again without rebuilding/);
});

test("your own activity reads as You", () => {
  assert.equal(auditActor({ user_id: "u1", user_email: "a@example.com" }, "u1"), "You");
  assert.equal(auditActor({ user_id: "u2", user_email: "b@example.com" }, "u1"), "b@example.com");
  assert.equal(auditActor({ user_id: "github-app", user_email: null }, "github-app"), "GitHub");
});

test("a failed call reads as a sentence, whatever the API sent", () => {
  assert.equal(apiErrorMessage(404, { detail: "Project not found" }), "Project not found");
  // A rejected body: FastAPI sends a list. This used to show "[object Object]".
  assert.equal(apiErrorMessage(422, { detail: [{ type: "value_error", loc: ["body", "key"],
    msg: "Value error, key must be a valid env var name" }] }), "key must be a valid env var name");
  assert.equal(apiErrorMessage(422, { detail: [{ type: "missing", loc: ["body", "port"], msg: "Field required" }] }),
    "port: Field required");
  assert.equal(apiErrorMessage(429, { error: "Rate limit exceeded: 20 per 1 minute" }),
    "Too many requests. Wait a minute and try again.");
  assert.match(apiErrorMessage(502, null), /isn't answering right now \(HTTP 502\)/);
  assert.equal(apiErrorMessage(500, null), "HTTP 500");
  assert.equal(apiErrorMessage(400, { message: "bad" }), "bad");
});

test("platform changes in the admin audit log read as sentences", () => {
  assert.equal(describeAudit({ action: "CREATE_INVITATION", details: { github_login: "octo", role: "user" } }),
    "invited @octo as user");
  assert.equal(describeAudit({ action: "REVOKE_INVITATION", details: { email: "a@example.com" } }),
    "revoked the invitation for a@example.com");
  assert.equal(describeAudit({ action: "UPDATE_ROLE", details: { new_role: "admin" } }), "changed a user's role to admin");
  assert.equal(describeAudit({ action: "PAUSE_DEPLOYS", details: {} }), "paused all deploys");
  assert.equal(describeAudit({ action: "SOMETHING_NEW", details: {} }), "something new");
});

test("describeTrigger names what started a deployment", () => {
  assert.equal(describeTrigger("push"), "push");
  assert.equal(describeTrigger("user:abc"), "manual deploy");
  assert.equal(describeTrigger("redeploy:dep-1"), "redeploy");
  assert.equal(describeTrigger("something-new"), "something-new");
});
