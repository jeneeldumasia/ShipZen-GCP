# Security

What ShipZen protects, how, how to check it, and what is still open. Keep this
page honest: a control that exists in the repo but does not take effect belongs
under [Known gaps](#known-gaps), not under controls.

## What we are protecting against

| Threat | Why it matters here |
|---|---|
| A user's app or Dockerfile is malicious | ShipZen builds and runs code it did not write. A build must not be able to reach other tenants, platform secrets or platform images. |
| Someone who is not allowed signs in | Anyone with a GitHub account can reach the login page. |
| A project member does more than their role allows | Projects are shared between users with different roles. |
| Credentials leak | GitHub tokens, GCP tokens and the GitHub App key all pass through CI and logs. |
| Someone bypasses Cloudflare | Hitting the load balancer directly would skip Cloudflare's TLS and DDoS protection. |

## Controls in place

**Sign-in and roles**
- GitHub OAuth only, invite-only. A user gets in if their login is in `ALLOWED_GITHUB_USERS` or an admin has invited them (Admin → Invitations, `POST /admin/invitations`, by GitHub login or verified email). The API decides on every request; the UI's `signIn` callback asks the API about anyone not on the static list, and refuses if the API says no or can't be reached.
- An invitation is accepted at the first matching sign-in and then stays the user's access until it is revoked; revoking it cuts them off at once (their cached sign-in is evicted on every API replica). Pending invitations expire (14 days by default).
- The API checks the user's GitHub token with GitHub on every request (cached briefly) and reports GitHub outages and rate limits as such, rather than "invalid token".
- Platform admins come only from `ADMIN_GITHUB_USERS` / `ADMIN_EMAILS`, an admin invitation, or promotion by another admin. The old "first user becomes admin" rule is gone.
- Per project: owners and editors can change things; viewers can only read. Write endpoints use `verify_project_write_access`.
- Every change is written to the append-only `audit_logs` table, including admin restarts of the platform.
- An admin can't remove their own admin role, and the last admin can't be demoted.
- **Security alerts** (`infra/system/shipzen-alerts.yaml`, group `shipzen-security`) go to Telegram: a burst of refused sign-ins or bad tokens, a burst of 401/403 API responses, and every admin change (role, invitation, suspension, deploy freeze, restart). They count `shipzen_security_events_total` (`api/security_events.py`).

**Builds (untrusted code)**
- Each build is a single-use Job in its own namespace, `shipzen-build`, deleted afterwards.
- Build pods have **no Google identity** and can't reach the metadata server. The worker mints a 1-hour token for `shipzen-builder-sa`, which can push only to the `shipzen-staging` registry, and gives Kaniko just that. Kaniko reports the digest it pushed; the worker copies exactly that digest into `shipzen-builds` (which only the platform can write), and apps run **by digest**, so no build can swap another project's image. The shared remote layer cache is off, because any build could poison it. Each project's repository is checked against the user's own GitHub access and bound to the project, so nobody can build a private repository they can't read. **Security Check** verifies build pods have no identity.
- Kaniko builds without a Docker daemon and without privileged mode (`allowPrivilegeEscalation: false`, `RuntimeDefault` seccomp), with all capabilities dropped except Docker's usual build set minus `NET_RAW` and `MKNOD`. `shipzen-build` enforces Pod Security `baseline`, with no Kyverno exceptions.
- Build output is redacted (tokens, URL credentials, auth headers) before it is streamed live or stored in GCS.
- The clone and setup containers run as an unprivileged user (UID 1000) and the buildpacks container as the builder image's own non-root user (UID 1001), all capabilities dropped; only Kaniko, for repos with their own Dockerfile, runs as root. Nothing is installed during a build: a static site's start command is passed to the buildpacks (`BP_LAUNCHPOINT`) instead of patching `package.json` after `apk add python3`. The injected static server serves only files inside the site folder, never dotfiles, and `.git` is removed before the build.
- Build-pod images are set in one place (`worker/builder.py`) and can be pinned by digest: the **Pin build images** workflow resolves each tag's current digest and opens a PR; `GIT_CLONE_IMAGE`, `NIXPACKS_RUNNER_IMAGE` and `KANIKO_IMAGE` on the worker override them.
- Registry credentials go to `crane` over stdin, and CI log output is passed through a redaction filter, so tokens don't reach logs or annotations.

**Platform**
- No long-lived keys: GitHub Actions uses Workload Identity Federation, pods use GKE Workload Identity, ArgoCD and the controller use a GitHub App.
- The platform services share `shipzen-platform-sa`, separate from the builder's identity (see [architecture.md](architecture.md#identities-and-permissions)).
- Kyverno policies are enforced cluster-wide, observability and velero included. Exceptions are narrow and named: node-exporter and promtail need host access, and each exception matches only objects named after that DaemonSet.
- RBAC is least privilege: the API can restart releases and refresh ExternalSecrets only in tenant namespaces (a RoleBinding in each), and restart only itself and the worker in `shipzen-system`; the controller can read state and delete a release's Service/HTTPRoute, nothing more.
- The ESO platform store's identity can read only the listed platform secrets (`eso_platform_secrets` in `terraform/operators.tf`), not every secret in the project. The Cloudflare token lives in its own Secret, not in helm values.
- Platform images are pushed once under an immutable `sha-<commit>` tag (no `:latest`) and scanned by Trivy before the push (CRITICAL with a fix blocks it). The origin certificate covers every ShipZen host, so Cloudflare can use "Full (strict)".
- **Dependencies are pinned.** Python packages are locked with hashes (`*/requirements.txt`, generated from `requirements.in` by `scripts/lock-python-deps.sh`), so pip refuses any file that changed upstream; CI fails if a lock is out of date. GitHub Actions are pinned to commit SHAs. Dependabot opens weekly PRs for actions and monthly PRs for the UI's npm packages (minor and patch versions; majors are upgraded deliberately); Python upgrades are a re-run of the lock script.
- CI runs flake8, ESLint and `tsc`, validates every kustomization against Kubernetes and CRD schemas (kubeconform), and blocks HIGH/CRITICAL misconfigurations in Terraform, Kubernetes and Dockerfiles (`trivy config`; accepted findings are listed with reasons in `.trivyignore.yaml`).
- Grafana can't be framed by other sites, and only loads dashboards from the observability namespace.
- The gateway's load balancer accepts traffic only from Cloudflare's IP ranges (`infra/system/gateway.yaml`), so the raw IP doesn't answer.
- `/metrics` refuses any request that came through Cloudflare. The API rate-limits per user, or per real client IP from `CF-Connecting-IP`.
- Tenant namespaces run Pod Security `restricted`, with quotas and no service-account token.
- **Network isolation** (GKE Dataplane V2, which enforces NetworkPolicies):
  - tenants and build Jobs can reach DNS, their own pods and the public internet only, never other tenants, `shipzen-system`, monitoring, nodes, Cloud SQL or the metadata server;
  - build Jobs reach the internet on HTTP, HTTPS and SSH only; tenants on any port, or only the TCP ports in the controller's `TENANT_EGRESS_PORTS` (for example `80,443,5432,3306,6379,27017,465,587`) when it is set;
  - `shipzen-system` accepts connections only from itself, the gateway and Prometheus; Grafana may reach Loki and nothing else;
  - the API may only open DNS, Postgres, Redis, the metadata server and HTTPS;
  - the worker may only open DNS, Postgres, Redis, the metadata server, the Kubernetes API and the public internet on ports 22/80/443 (it clones user-supplied URLs, so private ranges stay closed);
  - the alert relay accepts connections only from Alertmanager.
- Container images are scanned by Trivy on demand (**Container Security Scan**, run manually; fails on HIGH/CRITICAL).

## How to check

| Check | How |
|---|---|
| Build pods have no Google identity | Run **Security Check** (Actions). Every identity probe must say PASS. |
| Tenant policies are enforced | The same run sends good and bad HTTPRoutes and ExternalSecrets to a tenant namespace as server-side dry runs; Kyverno must refuse the bad ones (`scripts/policy-probe.sh`). |
| Network isolation holds | The same run starts a pod in a tenant namespace and one in `shipzen-build`; every connection must be blocked or allowed as expected (`scripts/netpolicy-probe.sh`). It first checks that Dataplane V2 (`anetd`) is running, and that builds can't use an odd port. Terraform also warns on every plan while the cluster lacks Dataplane V2. |
| Raw gateway IP is closed | `curl -m 5 http://<gateway IP>/` should time out; the site should still load. |
| Nobody else can sign in | Sign in with another GitHub account: expect "Access denied". Invite it, sign in again (works), revoke, and the next page load fails. |
| Images are clean | Look at the latest **Container Security Scan** run. |

## Sessions and the API

- **The GitHub token never reaches browser JavaScript.** The browser calls the API through `/api/proxy`, a same-origin route that adds the token on the server and refuses cross-site writes. `/api/auth/session` has the token stripped out. WebSockets authenticate with a one-time, 60-second ticket from `POST /ws-tickets`, not the token.
- **Browser security headers on every UI page** (`ui/next.config.mjs`): the console can't be framed by another site (clickjacking), browsers don't guess content types, referrers stop at the origin, camera, microphone and location are off, and HSTS keeps browsers on HTTPS. There is no full Content-Security-Policy yet, because Next.js's inline scripts would need nonces.
- **No `git` in the API pod.** Branch listing and repository analysis use the GitHub API with the user's own token. The analysis download is size-capped and extracted without links or path traversal.
- **Admins:**
  - only GitHub-verified emails count;
  - admins granted through `ADMIN_GITHUB_USERS` / `ADMIN_EMAILS` lose the role at their next sign-in once they're removed from those lists;
  - admins promoted by another admin keep it;
  - admins made by an admin invitation lose the role when the invitation is revoked.
- **WebSocket limits:** at most `WS_MAX_PER_USER` (10) open sockets per user per API process, each closed after `WS_MAX_SECONDS` (1 h).
- **Env vars and secrets:** writes are serialised per project with a Postgres advisory lock, so two edits can't overwrite each other.
- **Webhook secrets at rest:** per-project webhook secrets are encrypted in Postgres when `SHIPZEN_DATA_KEY` is set (runbook).

## Isolation of untrusted code

- **Separate, sandboxed node pools.** Builds run on `build-nodes` and tenant apps on `tenant-nodes`. Both are tainted, use GKE Sandbox (gVisor), have no public IPs, and scale to zero. Nothing from the platform runs there. If Kaniko ever misbehaves under gVisor, set `BUILD_RUNTIME_CLASS=""` on the worker to keep the separate pool without the sandbox.
- **Tenant manifests are capped twice:**
  - the ArgoCD project `tenants` allows only tenant kinds and no cluster-wide objects except the tenant's Namespace;
  - Kyverno lets a tenant ExternalSecret read only `shipzen-project-<its id>` through the tenant store, and lets a tenant route claim only `*-<its slug>-shipzen.jeneeldumasia.codes`.
- **Secrets are split:**
  - the platform service account can manage only `shipzen-project-*` secrets (IAM condition);
  - tenant ExternalSecrets use their own store and identity, which can read only `shipzen-project-*`;
  - the platform store serves only `shipzen-system` and `observability`.
- **Abuse limits:**
  - at most 3 deployments in progress per user (`MAX_ACTIVE_DEPLOYS_PER_USER`);
  - 300 deploys per project per month (`MAX_DEPLOYS_PER_PROJECT_PER_MONTH`);
  - a ResourceQuota on `shipzen-build`;
  - Nixpacks is a pinned release verified by SHA-256.

## Known gaps

1. **Network isolation needs a cluster built after this change.** Dataplane V2 can only be chosen when a cluster is created, so a cluster created earlier has the policies but doesn't enforce them. **Security Check** fails until the next rebuild.
2. **Kaniko runs as root inside its container** (`runAsUser: 0`; it has to, to unpack images and run `RUN` steps). It is the only build container that does, inside a gVisor sandbox on a build-only node, with capabilities trimmed (December 2026). If a Dockerfile's `RUN` step needs a capability outside that set, the build fails; add it to `KANIKO_CAPABILITIES` in `worker/builder.py` only after checking why.
3. **Alerts depend on one relay.** Platform alerts go to Telegram (official Bot API) and, with `ALERT_EMAIL` set, also by email, so either one being down is covered; both go through `alert-relay`, so if the relay itself is down nothing arrives. Teardown alerts from GitHub Actions are Telegram only. The bot token can post to that chat, so keep it secret.
4. **Build images and the alert relay's image are tag-pinned until the Pin build images workflow is run** (and re-run after each tag bump). Nixpacks and crane are pinned releases checked by SHA-256.
5. **Grafana and ArgoCD fall back to admin passwords.** GitHub sign-in is built in (`terraform/sso.tf`) but off until their OAuth apps are configured (runbook); the passwords stay as break-glass. Cloudflare Access can add an email login in front of both.
6. **The GKE control plane endpoint is public** (IAM-authenticated; nodes are private). Closing it needs the DNS-based endpoint, which needs google provider 6.x.
7. ~~Hostname slugs can overlap.~~ Closed: tenant routes must have exactly 8 characters before the project slug (a release ID), and vanity names can't take that shape, so no project's pattern matches another project's hostnames.
