/**
 * ShipZen API client.
 *
 * Server code (server components) calls the API directly with the user's
 * GitHub token from auth(). Browser code calls the same paths on
 * /api/proxy, the UI's own server, which adds the token there: the token never
 * reaches browser JavaScript.
 */

export function getBaseUrl(): string {
  if (typeof window !== "undefined") {
    if (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1") {
      return "http://localhost:8000";
    } else if (window.location.hostname === "shipzen.jeneeldumasia.codes") {
      return "https://shipzen.jeneeldumasia.codes/api/v1";
    } else {
      return "https://api." + window.location.hostname;
    }
  } else {
    if (process.env.KUBERNETES_SERVICE_HOST) {
      return "http://shipzen-api.shipzen-system.svc.cluster.local:80";
    } else {
      return process.env.API_URL ?? "http://localhost:8000";
    }
  }
}

export function getWsBaseUrl(): string {
  return getBaseUrl().replace(/^http/, "ws");
}

// Browser calls go through the same-origin proxy route.
const BASE = typeof window !== "undefined" ? "/api/proxy" : getBaseUrl();

async function serverToken(): Promise<string | undefined> {
  if (typeof window !== "undefined") return undefined; // the proxy adds it
  const { auth } = await import("@/auth");
  const session = await auth();
  return (session as { accessToken?: string })?.accessToken;
}

/** One-time ticket a browser sends as its first WebSocket message. */
export async function wsTicket(): Promise<string> {
  const res = await fetch("/api/proxy/ws-tickets", { method: "POST" });
  if (!res.ok) throw new Error(`Could not open a live connection (HTTP ${res.status})`);
  return (await res.json()).ticket;
}

/** An API response that wasn't 2xx. `status` lets pages tell "not found"
 *  apart from "the API is down" instead of treating every failure alike. */
export class ApiError extends Error {
  // A plain field, not a constructor parameter property: the unit tests run
  // this file with Node's type stripping, which doesn't support those.
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** A sentence for a failed API call, whatever shape its body has.
 *
 *  FastAPI's own errors carry a string `detail`, but a rejected request body
 *  (422) carries a list of problems, and the rate limiter answers
 *  `{"error": ...}`: both used to reach the page as "[object Object]" or a
 *  bare "HTTP 429". */
export function apiErrorMessage(status: number, body: unknown): string {
  const b = (body && typeof body === "object" ? body : {}) as Record<string, unknown>;
  if (typeof b.detail === "string" && b.detail) return b.detail;
  if (Array.isArray(b.detail) && b.detail.length) {
    const first = b.detail[0] as { msg?: unknown; loc?: unknown };
    const msg = typeof first?.msg === "string" ? first.msg : "";
    if (msg.startsWith("Value error, ")) return msg.slice("Value error, ".length);
    const loc = Array.isArray(first?.loc) ? first.loc.filter((p) => p !== "body" && p !== "query") : [];
    const field = loc.length ? String(loc[loc.length - 1]) : "";
    if (msg) return field ? `${field}: ${msg}` : msg;
  }
  if (status === 429) return "Too many requests. Wait a minute and try again.";
  if (typeof b.message === "string" && b.message) return b.message;
  if (status === 502 || status === 503 || status === 504) {
    return `ShipZen's API isn't answering right now (HTTP ${status}). Try again in a moment.`;
  }
  return `HTTP ${status}`;
}

/** True for a project or deployment the caller can't see: missing (404) or
 *  not theirs (403, which shouldn't reveal that it exists). */
export function isNotFound(e: unknown): boolean {
  return e instanceof ApiError && (e.status === 404 || e.status === 403);
}

async function request<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = await serverToken();

  const headers: Record<string, string> = { 
    "Content-Type": "application/json", 
    ...(options.headers as Record<string, string>) 
  };

  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(`${BASE}${path}`, {
    ...options,
    headers,
  });

  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {}
    throw new ApiError(apiErrorMessage(res.status, body), res.status);
  }

  // 204 No Content or empty body
  const text = await res.text();
  return text ? JSON.parse(text) : ({} as T);
}

// ── Types ─────────────────────────────────────────────────────────────────────

export interface Project {
  id: string;
  name: string;
  namespace: string;
  // "Failed": the controller hit an error; it retries automatically.
  status: "Provisioning" | "Ready" | "Terminating" | "Failed";
  // The caller's role on this project (from GET /projects/{id}).
  my_role?: ProjectRole;
  created_at: string;
  deleted_at: string | null;
  owner_id?: string;
  owner_email?: string | null;
  webhook_secret?: string;
  deployments_count?: number;
  // The release serving the project's traffic (blue-green), when known.
  live_deployment_id?: string | null;
  // GET /projects only: the newest production deployment's state, null when none.
  latest_deployment_state?: Deployment["state"] | null;
  latest_deployment_at?: string | null;
  subdomain?: string | null;
  // The repository the project deploys and the branch whose pushes deploy automatically.
  repo_url?: string | null;
  branch?: string | null;
  github_repo_full_name?: string | null;
  instance_size?: InstanceSize;
  min_instances?: number;
  max_instances?: number;
  // A push that arrived during a deployment; it deploys when that one finishes.
  pending_push?: { commit_sha: string | null; commit_message: string | null; received_at: string } | null;
  // Counts over every deployment (the list itself is paged).
  deployment_counts?: { total: number; running: number; failed: number; active: number };
}

export type InstanceSize = "small" | "medium" | "large";
export type ProjectRole = "owner" | "editor" | "viewer" | "admin";

export interface ProjectMember {
  user_id: string;
  email: string | null;
  role: "owner" | "editor" | "viewer";
}

/** The one state a project list shows: the project's own status until it is
 *  Ready (its namespace exists), then the state of its app's newest deployment. */
export function projectHeadline(p: Pick<Project, "status" | "latest_deployment_state">): string {
  if (p.status !== "Ready") return p.status;
  return p.latest_deployment_state ?? "Ready";
}

/** Still setting up, failed to set up, or its newest deployment failed. */
export function needsAttention(p: Pick<Project, "status" | "latest_deployment_state">): boolean {
  return p.status !== "Ready" || p.latest_deployment_state === "Failed";
}

/** The state to show for a deployment. An earlier production release stays
 *  "Running" in the database at 0 replicas, kept as a rollback target; it
 *  serves nothing, so it shows as "Standby". */
export function shownState(d: Pick<Deployment, "state" | "replicas" | "kind">): string {
  if (d.state === "Running" && (d.kind ?? "production") === "production" && d.replicas === 0) return "Standby";
  return d.state;
}

/** Owners, editors and admins may deploy; viewers only read. */
export function canWrite(role?: ProjectRole): boolean {
  return role === "owner" || role === "editor" || role === "admin";
}

/** Only owners and admins may delete a project or manage its members. */
export function canManage(role?: ProjectRole): boolean {
  return role === "owner" || role === "admin";
}

/** Deployments per page of a project's list (the API's default page size). */
export const DEPLOYMENTS_PAGE_SIZE = 20;

/** GET /admin/deployments' default page size. */
export interface AdminSummary {
  projects: number;
  deployments: number;
  running: number;
  users: number;
}

export interface RollbackTarget {
  deployment_id: string;
  commit_sha: string | null;
  commit_message: string | null;
  created_at: string | null;
  /** Still running in its grace period, so the switch back is immediate. */
  instant: boolean;
}

/** The Roll back confirmation: which release it returns to and how. */
export function rollbackQuestion(t: RollbackTarget): string {
  const what = t.commit_sha
    ? `${t.commit_sha.slice(0, 7)}${t.commit_message ? ` "${t.commit_message.split("\n")[0]}"` : ""}`
    : `release ${t.deployment_id.slice(0, 8)}`;
  return `Roll back to ${what}? ` + (t.instant
    ? "It's still running, so the switch is immediate."
    : "Its image is deployed again without rebuilding, which takes a minute or two.");
}

/** Projects per page on the project lists. */
export const PROJECTS_PAGE_SIZE = 50;

/** The page number from a `?page=` search param: a whole number from 1, else 1. */
export function pageNumber(raw: string | string[] | undefined): number {
  const n = Number(Array.isArray(raw) ? raw[0] : raw);
  return Number.isInteger(n) && n >= 1 ? Math.min(n, 10_000) : 1;
}

export const ADMIN_DEPLOYMENTS_PAGE_SIZE = 50;

/** The API's keyset cursor for the page after this deployment. */
export function deploymentCursor(d: Pick<Deployment, "updated_at" | "deployment_id">): string {
  return `${d.updated_at}|${d.deployment_id}`;
}

/** The address a release answers at, as the controller names its route:
 *  <first 8 of the id>-<project slug>-<app domain>. */
export function releaseUrl(deploymentId: string, projectName: string, appDomain: string): string {
  return `https://${deploymentId.slice(0, 8)}-${k8sSlug(projectName)}-${appDomain}`;
}

/** Where a project's app answers: its vanity name if it has one (that always
 *  follows the live release), else the live release's own address. Null when
 *  nothing is live. */
export function projectAppUrl(
  project: Pick<Project, "name" | "subdomain" | "live_deployment_id">,
  liveRunning: boolean,
  appDomain: string | undefined,
): string | null {
  if (!appDomain || !project.live_deployment_id || !liveRunning) return null;
  if (project.subdomain) return `https://${project.subdomain}-${appDomain}`;
  return releaseUrl(project.live_deployment_id, project.name, appDomain);
}

/** The release hostname slug, exactly as the controller builds it (_k8s_slug). */
export function k8sSlug(value: string, maxLen = 40): string {
  const slug = (value || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return slug.slice(0, maxLen).replace(/^-+|-+$/g, "") || "app";
}

export interface Deployment {
  deployment_id: string;
  project_id: string;
  repo_url: string;
  image_uri: string;
  replicas: number;
  port: number;
  // "Verifying" only appears on old rows; nothing sets it any more.
  state: "Queued" | "Building" | "Deploying" | "Verifying" | "Running" | "Failed" | "Superseded";
  updated_at: string;
  last_error: string | null;
  created_at?: string;
  branch?: string | null;
  commit_sha?: string | null;
  commit_message?: string | null;
  commit_author?: string | null;
  commit_url?: string | null;
  triggered_by?: string | null;
  kind?: "production" | "preview";
  pr_number?: number | null;
  build_context?: string | null;
  notes?: { type: "diagnosis" | "auto_fix"; code: string; message: string; suggestion?: string }[];
}

/** What started a deployment, in a word or two ("push", "manual deploy"). */
export function describeTrigger(t: string): string {
  if (t === "push") return "push";
  if (t === "rollback") return "rollback";
  if (t === "preview") return "preview";
  if (t.startsWith("redeploy:")) return "redeploy";
  if (t.startsWith("user:")) return "manual deploy";
  return t;
}

export interface DetectedService {
  name: string;
  path: string;
  type: string;
  confidence: number;
  framework?: string | null;
  port?: number | null;
  package_manager?: string | null;
  runtime_version?: string | null;
  start_command?: string | null;
  health_check_path?: string | null;
  reasons?: string[] | null;
}

export interface Build {
  build_id: string;
  deployment_id: string;
  gcs_log_uri: string | null;
  status: "Success" | "Failed" | "In Progress";
  started_at: string;
  completed_at: string | null;
}

export interface AuditLog {
  id: number;
  project_id: string;
  user_id: string;
  action: string;
  resource_type: string;
  resource_id: string;
  details: Record<string, unknown>;
  timestamp: string;
  // The email of user_id, when it is a user and the caller may see it.
  user_email?: string | null;
  // GET /audit and /admin/audit-logs: which project it happened in.
  project_name?: string | null;
  // GET /admin/audit-logs: the user a role or suspension change was about.
  target_email?: string | null;
}

/** Who did it, as a person reads it: automated actors by what they are. */
export function auditActor(e: Pick<AuditLog, "user_id" | "user_email">, myUserId?: string): string {
  if (e.user_id === "webhook" || e.user_id === "github-app") return "GitHub";
  if (myUserId && e.user_id === myUserId) return "You";
  return e.user_email || "A teammate";
}

function invitee(d: Record<string, unknown>): string {
  if (typeof d.email === "string" && d.email) return d.email;
  return typeof d.github_login === "string" && d.github_login ? `@${d.github_login}` : "";
}

/** One audit entry as a short sentence (without the actor). */
export function describeAudit(e: Pick<AuditLog, "action" | "details">): string {
  const d = e.details ?? {};
  const str = (k: string) => (typeof d[k] === "string" ? (d[k] as string) : "");
  switch (e.action) {
    case "CREATE": return "created the project";
    case "DELETE": return "deleted the project";
    case "DEPLOY": return str("branch") ? `deployed ${str("branch")}` : "started a deployment";
    case "WEBHOOK_DEPLOY": return str("branch") ? `deployed a push to ${str("branch")}` : "deployed a push";
    case "PREVIEW_DEPLOY":
      return typeof d.pr_number === "number" ? `started a preview for pull request #${d.pr_number}` : "started a preview";
    case "CANCEL_DEPLOY": return "cancelled a deployment";
    case "ROLLBACK": return "rolled back to an earlier release";
    case "RESTART": return "restarted the app";
    case "UPDATE_ENV": return `set the variable ${str("key")}`.trimEnd();
    case "DELETE_ENV": return `removed the variable ${str("key")}`.trimEnd();
    case "IMPORT_ENV": {
      const n = (k: string) => (Array.isArray(d[k]) ? (d[k] as unknown[]).length : 0);
      const total = n("added") + n("updated");
      return `imported ${total} variable${total === 1 ? "" : "s"} from a .env file`;
    }
    case "UPDATE_SECRET": return `set the secret ${str("key")}`.trimEnd();
    case "DELETE_SECRET": return `removed the secret ${str("key")}`.trimEnd();
    case "APPLY_ENV": return "redeployed to apply variables";
    case "SET_BRANCH": return `set pushes to ${str("branch") || "a branch"} to deploy automatically`;
    case "SET_SUBDOMAIN": return str("subdomain") ? `set the custom name ${str("subdomain")}` : "removed the custom name";
    case "SET_SCALING": return "changed the size and instances";
    case "ADD_MEMBER": return `added ${str("email") || "a member"}${str("role") ? ` as ${str("role")}` : ""}`;
    case "REMOVE_MEMBER": return `removed ${str("email") || "a member"}`;
    case "TRANSFER_OWNERSHIP": return `handed the project to ${str("email") || "another member"}`;
    case "UPDATE_MEMBER_ROLE": return `made ${str("email") || "a member"} ${str("role") ? `an ${str("role")}` : "a different role"}`;
    // Platform changes (admin audit log)
    case "CREATE_INVITATION": return `invited ${invitee(d) || "someone"}${str("role") ? ` as ${str("role")}` : ""}`;
    case "REVOKE_INVITATION": return `revoked the invitation for ${invitee(d) || "someone"}`;
    case "UPDATE_ROLE": return str("new_role") ? `changed a user's role to ${str("new_role")}` : "changed a user's role";
    case "SUSPEND_USER": return "suspended a user";
    case "UNSUSPEND_USER": return "lifted a user's suspension";
    case "PAUSE_DEPLOYS": return "paused all deploys";
    case "RESUME_DEPLOYS": return "resumed deploys";
    case "SET_ANNOUNCEMENT": return "posted an announcement";
    case "CLEAR_ANNOUNCEMENT": return "cleared the announcement";
    case "SYSTEM_RESTART": return "restarted the platform services";
    default: return e.action.toLowerCase().replace(/_/g, " ");
  }
}

/** A row of GET /admin/users. */
export interface AdminUser {
  id: string;
  email: string | null;
  role: "admin" | "user";
  created_at: string;
  suspended_at: string | null;
  suspended_reason: string | null;
}

/** A row of GET /admin/deployments: a deployment with its project and owner. */
export interface AdminDeployment
  extends Pick<Deployment, "deployment_id" | "project_id" | "repo_url" | "image_uri" | "replicas" | "port" | "state" | "updated_at" | "last_error" | "kind"> {
  project_name: string;
  project_namespace: string;
  owner_email: string | null;
}

/** GET /admin/metrics. */
export interface AdminMetrics {
  nodes: { total: number; active: number; cpu_usage_pct: number };
  db: { storage_pct: number; text: string };
  redis: { hit_rate_pct: number };
  argocd: { status: string };
}

// ── Projects ──────────────────────────────────────────────────────────────────

export interface RuntimeLogLine {
  ts: number; // nanoseconds
  pod: string;
  line: string;
}

export interface MetricsResponse {
  range: string;
  step: number;
  start: number;
  end: number;
  series: Record<string, [number, number | null][]>;
}

export const api = {
  analyze: (repo_url: string, branch: string) =>
    request<{ services: DetectedService[] }>("/projects/analyze", {
      method: "POST",
      body: JSON.stringify({ repo_url, branch }),
    }),
  users: {
    me: () => request<{ user_id: string; email: string | null; role: string; is_admin: boolean }>("/users/me"),
    setNotifications: (email: boolean) =>
      request<{ email_notifications: boolean }>("/users/me/notifications", {
        method: "PUT",
        body: JSON.stringify({ email }),
      }),
  },
  github: {
    branches: (repoUrl: string) =>
      request<{ branches: string[]; total: number }>(
        `/github/branches?repo_url=${encodeURIComponent(repoUrl)}`
      ),
  },

  projects: {
    /** One page of projects, newest first (the API caps a page at 100). */
    list: (offset = 0, limit = PROJECTS_PAGE_SIZE) =>
      request<Project[]>(`/projects?limit=${limit}&offset=${offset}`),
    get: (id: string) => request<Project>(`/projects/${id}`),
    metrics: (id: string, range: "1h" | "6h" | "24h" = "1h") =>
      request<MetricsResponse>(`/projects/${id}/metrics?range=${range}`),
    create: (body: { name: string; namespace: string }) =>
      request<Project>("/projects", { method: "POST", body: JSON.stringify(body) }),
    delete: (id: string) =>
      request<{ message: string }>(`/projects/${id}`, { method: "DELETE" }),
    setScaling: (id: string, body: { instance_size: InstanceSize; min_instances: number; max_instances: number }) =>
      request<Project>(`/projects/${id}/scaling`, { method: "PUT", body: JSON.stringify(body) }),
    vanityStatus: (id: string) =>
      request<{ state: "none" | "waiting_for_release" | "pending" | "live"; hostname: string | null }>(
        `/projects/${id}/subdomain/status`),
    members: (id: string) => request<ProjectMember[]>(`/projects/${id}/members`),
    addMember: (id: string, email: string, role: "editor" | "viewer") =>
      request<ProjectMember>(`/projects/${id}/members`, { method: "POST", body: JSON.stringify({ email, role }) }),
    transferOwnership: (id: string, userId: string) =>
      request<{ owner_id: string; email: string | null }>(`/projects/${id}/owner`, { method: "PUT", body: JSON.stringify({ user_id: userId }) }),
    updateMember: (id: string, userId: string, role: "editor" | "viewer") =>
      request<ProjectMember>(`/projects/${id}/members/${encodeURIComponent(userId)}`, { method: "PUT", body: JSON.stringify({ role }) }),
    removeMember: (id: string, userId: string) =>
      request<{ message: string }>(`/projects/${id}/members/${encodeURIComponent(userId)}`, { method: "DELETE" }),
    /** What Roll back would return to; 404 (ApiError) when there's nothing. */
    rollbackTarget: (id: string) => request<RollbackTarget>(`/projects/${id}/rollback`),
    rollback: (id: string) =>
      request<{ message?: string; deployment_id: string; instant?: boolean }>(`/projects/${id}/rollback`, { method: "POST" }),
    setBranch: (id: string, branch: string) =>
      request<{ branch: string }>(`/projects/${id}/branch`, { method: "PUT", body: JSON.stringify({ branch }) }),
    setSubdomain: (id: string, subdomain: string | null) =>
      request<Project & { vanity_url: string | null }>(`/projects/${id}/subdomain`, {
        method: "PUT",
        body: JSON.stringify({ subdomain }),
      }),
  },

  deployments: {
    /** One page, newest first; pass deploymentCursor(last) to get the next. */
    list: (projectId: string, cursor?: string) =>
      request<Deployment[]>(`/projects/${projectId}/deployments` +
        (cursor ? `?cursor=${encodeURIComponent(cursor)}` : "")),
    get: (projectId: string, deploymentId: string) =>
      request<Deployment>(`/projects/${projectId}/deployments/${deploymentId}`),
    create: (
      projectId: string,
      body: { repo_url: string; port?: number; branch?: string; build_context?: string }
    ) =>
      request<Deployment>(`/projects/${projectId}/deployments`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    cancel: (projectId: string, deploymentId: string) =>
      request<{ status: string }>(`/projects/${projectId}/deployments/${deploymentId}/cancel`, {
        method: "POST",
      }),
    redeploy: (projectId: string, deploymentId: string) =>
      request<Deployment>(`/projects/${projectId}/deployments/${deploymentId}/redeploy`, {
        method: "POST",
      }),
    runtimeLogs: (projectId: string, deploymentId: string, opts: { since?: number; q?: string } = {}) => {
      const qs = new URLSearchParams();
      if (opts.since != null) qs.set("since", String(opts.since));
      if (opts.q) qs.set("q", opts.q);
      const tail = qs.toString() ? `?${qs}` : "";
      return request<{ lines: RuntimeLogLine[]; last: number | null }>(
        `/projects/${projectId}/deployments/${deploymentId}/runtime-logs${tail}`);
    },
    restart: (projectId: string, deploymentId: string) =>
      request<{ status: string }>(`/projects/${projectId}/deployments/${deploymentId}/restart`, {
        method: "POST",
      }),
  },

  builds: {
    list: (projectId: string, deploymentId: string) =>
      request<Build[]>(
        `/projects/${projectId}/deployments/${deploymentId}/builds`
      ),
    logs: async (projectId: string, deploymentId: string, buildId: string): Promise<string> => {
      // Logs endpoint streams plain text directly — no presigned URL needed.
      const token = await serverToken();
      const headers: Record<string, string> = {};
      if (token) headers["Authorization"] = `Bearer ${token}`;
      const res = await fetch(
        `${BASE}/projects/${projectId}/deployments/${deploymentId}/builds/${buildId}/logs`,
        { headers }
      );
      if (!res.ok) throw new Error(`Server returned ${res.status}`);
      return res.text();
    },
  },

  audit: {
    list: (projectId: string, limit = 50) =>
      request<AuditLog[]>(`/projects/${projectId}/audit?limit=${limit}`),
    /** Newest entries from every project you can see. */
    listGlobal: (limit = 20) =>
      request<AuditLog[]>(`/audit?limit=${limit}`),
  },

  env: {
    list: (projectId: string) =>
      request<{ keys: string[] }>(`/projects/${projectId}/env`),
    put: (projectId: string, key: string, value: string) =>
      request<{ message: string }>(`/projects/${projectId}/env`, {
        method: "PUT",
        body: JSON.stringify({ key, value }),
      }),
    /** Add or update several variables in one change (e.g. a pasted .env file). */
    import: (projectId: string, vars: Record<string, string>) =>
      request<{ added: string[]; updated: string[] }>(`/projects/${projectId}/env/import`, {
        method: "POST",
        body: JSON.stringify({ vars }),
      }),
    delete: (projectId: string, key: string) =>
      request<{ message: string }>(`/projects/${projectId}/env/${key}`, {
        method: "DELETE",
      }),
    apply: (projectId: string) =>
      request<{ message: string; deployment_id: string }>(`/projects/${projectId}/env/apply`, {
        method: "POST",
      }),
  },

  admin: {
    users: () => request<AdminUser[]>("/admin/users"),
    /** Platform-wide totals; the lists above are pages, not counts. */
    summary: () => request<AdminSummary>("/admin/summary"),
    /** One page of every project's deployments, newest first. */
    deployments: (cursor?: string) =>
      request<AdminDeployment[]>("/admin/deployments" +
        (cursor ? `?cursor=${encodeURIComponent(cursor)}` : "")),
    auditLogs: () => request<AuditLog[]>("/admin/audit-logs"),
    metrics: () => request<AdminMetrics>("/admin/metrics"),
    restartSystem: () =>
      request<{ status: string }>("/admin/system/restart", { method: "POST" }),
    setAnnouncement: (message: string, level: AnnouncementLevel) =>
      request<{ announcement: Announcement | null }>("/admin/platform/announcement", {
        method: "PUT",
        body: JSON.stringify({ message, level }),
      }),
    setDeployFreeze: (paused: boolean, reason = "") =>
      request<{ deploys_paused: boolean; pause_reason: string | null }>("/admin/platform/deploy-freeze", {
        method: "PUT",
        body: JSON.stringify({ paused, reason }),
      }),
    setSuspension: (userId: string, suspended: boolean, reason = "") =>
      request<{ user_id: string; suspended: boolean; reason: string | null }>(
        `/admin/users/${encodeURIComponent(userId)}/suspension`,
        { method: "PUT", body: JSON.stringify({ suspended, reason }) }),
    cost: () => request<SessionCost>("/admin/cost"),
    invitations: () => request<Invitation[]>("/admin/invitations"),
    createInvitation: (body: NewInvitation) =>
      // emailed: the API sent them a sign-in link (only for an email address, with email set up).
      request<Invitation & { emailed: boolean }>("/admin/invitations", { method: "POST", body: JSON.stringify(body) }),
    revokeInvitation: (id: string) =>
      request<{ message: string }>(`/admin/invitations/${encodeURIComponent(id)}`, { method: "DELETE" }),
  },

  platform: {
    status: () => request<PlatformStatus>("/platform/status"),
  },
};

export interface Invitation {
  id: string;
  github_login: string | null;
  email: string | null;
  role: "user" | "admin";
  created_by: string;
  created_at: string;
  expires_at: string | null;
  accepted_at: string | null;
  accepted_by: string | null;
}
export interface NewInvitation {
  github_login?: string;
  email?: string;
  role: "user" | "admin";
  expires_in_days: number | null;
}

export type AnnouncementLevel = "info" | "warning" | "critical";
export interface Announcement {
  message: string;
  level: AnnouncementLevel;
  updated_at?: string;
}
export interface PlatformStatus {
  announcement: Announcement | null;
  deploys_paused: boolean;
  pause_reason: string | null;
}
export interface SessionCost {
  session_started: string | null;
  uptime_hours: number;
  hourly_usd: number;
  session_usd: number;
  unpriced_nodes: string[];
  teardown: { idle_after_hours: number; hard_cap_hours: number; hours_to_hard_cap: number };
  nodes: {
    name: string;
    pool: string | null;
    machine_type: string | null;
    spot: boolean;
    hourly_usd: number | null;
    hours: number;
    cost_usd: number | null;
  }[];
}
