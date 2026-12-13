# Design decisions

Why ShipZen is built the way it is. Each entry: what was decided, why, and what
it costs. Add a new entry rather than rewriting history; mark replaced ones as
superseded.

## 1. Postgres is the source of truth
**Decision.** Projects, deployments, members and audit logs live in PostgreSQL:
Cloud SQL now, an in-cluster Postgres before that. Kubernetes and Git are derived
from it.
**Why.** Schema validation, transactions and foreign keys. MongoDB was proposed
first and dropped for those reasons.
**Cost.** Cloud SQL is a separate bill and a single `db-f1-micro` instance; there
is no HA.

## 2. Deploys go through a Redis Stream, via an outbox
**Decision.** The API writes the deployment and an `outbox_events` row in one
transaction; a relay moves it to the `deploy_stream` Redis Stream. Workers use a
consumer group with explicit ACKs, reclaim stalled messages, retry, and finally
dead-letter. No Redis Lists.
**Why.** A deploy is never queued without being recorded, or recorded without
being queued, and a crashed worker doesn't lose builds.
**Cost.** Redis is in-cluster (AOF on), so the queue lives and dies with the cluster.

## 3. Every build is a throwaway Job
**Decision.** Each build is a single-use Job in `shipzen-build`: Kaniko for a
Dockerfile, otherwise Cloud Native Buildpacks (Paketo, lifecycle `creator`) build
it as user 1000 with no capabilities. Nixpacks did this until Dec 2026: the Nix
it runs can't start builds under gVisor (its pseudoterminal read fails with EIO,
Nix issue #15181), and Railpack needs rootless BuildKit, which needs user
namespaces gVisor doesn't give it.
**Why.** User code never shares an environment with other builds or the
platform. Buildpacks with long-lived KEDA-scaled builder pods were tried first
(June) and replaced.
**Cost.** Cold-start per build. Kaniko runs as root inside its container (gVisor,
capabilities trimmed to Docker's build set minus NET_RAW and MKNOD, namespace at
Pod Security "baseline"). Paketo's Node.js supports LTS lines only, so a
repo pinned to an odd Node release must change its pin (see
[security.md](security.md#known-gaps)).

## 4. Builders get their own identity
**Decision.** Build pods have no Google identity of their own. The worker mints a
one-hour token for `shipzen-builder-sa`, which can only push to
`shipzen-staging`; the worker then copies the image by digest into
`shipzen-builds`, and releases run that digest. The platform services use
`shipzen-platform-sa`. (October 2026, #15; staging + digest promotion November 2026)
**Why.** Builds run untrusted Dockerfiles; previously they ran with the platform's
permissions, including Secret Manager admin.
**Cost.** Two identities to maintain. The **Security Check** workflow guards the
boundary.

## 5. One namespace per project
**Decision.** Each project gets its own namespace with quota, limits, restricted
Pod Security and its own RBAC. Never shared namespaces.
**Why.** Quota and blast-radius isolation between tenants.
**Cost.** Isolation also depends on NetworkPolicy enforcement (decision 13). The
API acts inside a tenant namespace only through the `shipzen-api` RoleBinding
that the namespace's own manifests carry.

## 6. The controller writes Git; ArgoCD applies it
**Decision.** The controller renders manifests from Postgres and commits them to
`shipzen-tenants` through a GitHub App; an ArgoCD ApplicationSet syncs one app
per tenant folder, with prune and self-heal. The platform itself is the
`shipzen-platform` app syncing `infra/`.
**Why.** Every change to running apps is a commit you can read and revert; manual
`kubectl` edits are undone. Postgres stays authoritative because the controller
re-renders from it.
**Cost.** A GitHub round-trip per change, GitHub API rate limits, and two places to
look (Postgres for intent, Git for what was rendered).

## 7. Gateway API with Envoy Gateway, behind Cloudflare
**Decision.** One Envoy Gateway, one HTTPRoute per deployment, hostnames under
`shipzen.jeneeldumasia.codes`, DNS by ExternalDNS. The load balancer accepts only
Cloudflare's IP ranges. No Ingress objects and no NodePorts.
**Why.** A standard routing API, a single load balancer, and Cloudflare's
TLS/DDoS protection that can't be bypassed.
**Cost.** If Cloudflare publishes new ranges, `infra/system/gateway.yaml` must be
updated.

## 8. Secrets live in Secret Manager
**Decision.** Platform secrets and each project's environment variables are in
Google Secret Manager; External Secrets Operator syncs them into the cluster.
Nothing secret goes in Postgres or Git.
**Why.** One audited store, and a rebuilt cluster gets its secrets back
automatically.
**Cost.** Secret Manager costs per secret version and access; ESO is one more
moving part.

## 9. No long-lived credentials anywhere
**Decision.** GitHub Actions → GCP uses Workload Identity Federation; pods use
GKE Workload Identity; ArgoCD and the controller use a GitHub App. No service
account keys and no personal access tokens.
**Why.** Nothing to leak that stays valid.

## 10. The cluster is disposable
**Decision.** Everything is Terraform; Auto-Destroy tears the cluster down once it
has been up 9 h and idle for 60 minutes, and always at 12 h; teardown exports the
database to GCS and cleans up network leftovers, DNS records and orphaned disks;
redeploy rebuilds it (restoring the database) in about 20 minutes.
**Why.** It runs on credits. A cluster nobody is using should cost nothing.
**Cost.** Prometheus history and Redis contents don't survive a rebuild (the
database does, through the export). The first deploy of the day takes 20 minutes.

## 11. Observability: Prometheus, Loki, Grafana as code
**Decision.** kube-prometheus-stack for metrics and alerts, Loki for logs, and
dashboards generated from `observability/dashboards.py`, aimed at people who
don't run Kubernetes. Avoid unbounded labels; per-project labels are acceptable
at this scale.
**Why.** The stock dashboards answered questions nobody here asks. Dashboards as
code are reviewable and tested against the metrics that actually exist.
**Cost.** Dashboard edits made in the Grafana UI don't stick.

## 12. Single zone, small nodes
**Decision.** A zonal cluster in `us-central1-c`: one `e2-standard-4` platform
node scaling to three, plus build and tenant pools that scale to zero.
**Why.** Cost: three zones roughly tripled the node bill.
**Cost.** A zone outage takes the platform down. Fine for a personal platform,
not for paying customers.

## 13. Network isolation with Dataplane V2
**Decision.** GKE Dataplane V2 enforces NetworkPolicies. Tenants and build Jobs
are confined to DNS, their own pods and the public internet; `shipzen-system`
accepts only itself, the gateway and Prometheus (Grafana may reach Loki only).
The worker, which clones user-supplied URLs, may reach only its dependencies
and the public internet on git/web ports. (October 2026; worker and
observability tightened December 2026)
**Why.** The policies existed but nothing enforced them. The Security Check probe
showed a tenant pod could reach the API, Redis, Grafana, Cloud SQL and the
metadata server.
**Cost.** Any new platform-to-tenant or tenant-to-platform path needs a policy
change first.

## 14. Alerts go to Telegram through a webhook relay
**Decision.** Alertmanager's webhook calls a ~100-line relay in the cluster,
which sends one plain-language message per alert group with a Telegram bot.
Teardown workflows send their alerts to the same chat (`scripts/notify.sh`).
**Why.** Telegram's Bot API is official, free and private to your chat.
Alertmanager could send to Telegram natively, but only raw alert names; the
relay keeps Grafana's plain words. (Until 2026-11 this went to WhatsApp through
CallMeBot, a free third-party service that stopped accepting new users.)
**Cost.** One more bot token to keep secret. If Telegram is down, Alertmanager
retries.
**Update (2026-12).** The relay can also email each alert through Resend (the
account deploy emails already use), turned on by an `ALERT_EMAIL` repository
secret, so a Telegram outage no longer means silence. It reports success when
either channel got the message, so a retry never repeats an alert on the
channel that worked. Both still depend on the relay.

## 15. Every change is checked before it merges, and versions are pinned
**Decision.** Pull requests run Python lint and tests, UI lint, type check, unit
tests and build, a build and smoke test of all four images, `terraform validate`,
schema validation of every kustomization (kubeconform) and a Trivy configuration
scan. On `main`, images are built only after the same checks pass. Python
dependencies are hashed lock files generated with uv
(`scripts/lock-python-deps.sh`), actions are pinned to commit SHAs, and
Dependabot proposes only minor and patch versions.
**Why.** The platform is torn down most of the time, so Build and Push usually
skips building, and a broken Dockerfile, manifest or dependency used to surface
only while bringing the platform back up. One did: the teardown kustomization
couldn't render, so ArgoCD's teardown sync had been failing unnoticed.
Unpinned `>=` requirements meant each build could install different code.
**Cost.** CI takes a few minutes longer. Major upgrades (React, ESLint, the GCP
actions) are done by hand, and Python upgrades are a re-run of the lock script.

## 16. Terraform state lives in a GCS bucket in the project
**Decision.** The platform's state is in `gs://<project>-shipzen-tfstate` under
the prefix `shipzen-platform`, with GCS's built-in locking. The bucket is outside
Terraform, created on first use by `scripts/terraform-init.sh`, versioned, and
keeps the last 10 older states.
**Why.** HashiCorp suspended HCP Terraform in December 2026 after finding
unauthorized access, and every deploy stopped at `terraform init`. A bucket in
the same project removes that outside dependency and the `TF_API_TOKEN` secret;
the workflows already sign in to GCP. The old state couldn't be read, so the
first apply started empty and `adopt-orphaned-resources.sh` imported whatever
the last teardown had kept.
**Cost.** A few KB, inside the GCS free tier. Locks are cleared with
`terraform force-unlock` instead of a web page. The DevBox in
`terraform-devbox/` still uses HCP Terraform.
