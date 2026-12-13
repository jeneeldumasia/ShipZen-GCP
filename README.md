<div align="center">

# ShipZen

**A self-hosted, Heroku-style platform on Google Kubernetes Engine.**

Point it at a GitHub repository. ShipZen builds a container, runs it in its own isolated
namespace and gives it an HTTPS URL, with live build logs, blue-green releases,
instant rollback, per-app secrets and monitoring.

[![Tests](https://github.com/jeneeldumasia/ShipZen-GCP/actions/workflows/tests.yaml/badge.svg)](https://github.com/jeneeldumasia/ShipZen-GCP/actions/workflows/tests.yaml)
[![Security scan](https://github.com/jeneeldumasia/ShipZen-GCP/actions/workflows/security-scan.yaml/badge.svg)](https://github.com/jeneeldumasia/ShipZen-GCP/actions/workflows/security-scan.yaml)
![GKE](https://img.shields.io/badge/runs%20on-GKE-4285F4?logo=googlecloud&logoColor=white)
![Terraform](https://img.shields.io/badge/IaC-Terraform-844FBA?logo=terraform&logoColor=white)
![ArgoCD](https://img.shields.io/badge/GitOps-ArgoCD-EF7B4D?logo=argo&logoColor=white)

[Live instance](https://shipzen.jeneeldumasia.codes) · [Using ShipZen](docs/using-shipzen.md) · [Architecture](docs/architecture.md) · [Security](docs/security.md) · [Runbook](docs/operations/runbook.md)

</div>

---

## Why ShipZen

Platforms like Heroku, Render and Vercel hide a lot of infrastructure behind a
`git push`. ShipZen is that infrastructure, built in the open on Kubernetes: a
multi-tenant internal developer platform where every layer (build, queue, GitOps,
networking, secrets, observability, cost control) is code in this repository.

> Sign-in on the live instance is limited to an allowlist.

## Features

| | |
|---|---|
| 🔨 **Builds anything** | A `Dockerfile` is built with Kaniko. Without one, Cloud Native Buildpacks (Paketo) detect Node, Python, Go and more and build the image as an unprivileged user, inside a gVisor sandbox. A plain static site gets a small Node server. |
| 🧱 **Isolated tenants** | Each project gets its own namespace with resource quotas, restricted Pod Security, NetworkPolicies (GKE Dataplane V2) and its own RBAC. |
| 🔁 **GitOps delivery** | Postgres holds the desired state. The controller renders it into manifests in a Git repo, and ArgoCD applies them, so every change to a running app is a commit. |
| 🟢 **Blue-green and rollback** | Every deploy is a new release that has to pass readiness checks before traffic switches. Rolling back inside the grace window is instant. |
| 📬 **Reliable queue** | A transactional outbox feeds Redis Streams consumer groups, with retries and a dead-letter queue, so a deploy is never queued without being recorded. |
| 🔐 **No long-lived credentials** | CI uses Workload Identity Federation, pods use GKE Workload Identity, Git access goes through a GitHub App, and secrets come from Secret Manager via External Secrets. |
| 🎟️ **Invite-only access** | GitHub sign-in, limited to an allowlist plus invitations admins create and revoke from the console, with no redeploy. Grafana and ArgoCD can use GitHub sign-in too. |
| 👀 **Pull-request previews** | PRs can get their own preview deployment, and a push to the tracked branch deploys automatically (unless the commit says `[skip deploy]`). |
| 👥 **Built for teams** | Each project has owners, editors and viewers, an activity log, and deploy emails. Variables can be pasted from a `.env` file, and a project can be handed to another member. |
| 📊 **Readable monitoring** | Grafana dashboards generated from code, logs per app (Loki), and alerts to Telegram, with email as an optional second channel. |
| 💸 **Costs nothing when idle** | Everything is Terraform. The cluster tears itself down when unused ($0 while down) and rebuilds in about 20 minutes. |

## Architecture

```mermaid
flowchart LR
    dev([GitHub repo]) --> api[API<br/>FastAPI]
    api --> db[(Cloud SQL<br/>Postgres)]
    api -->|outbox| q[(Redis Stream)] --> worker[Worker]
    worker --> build[Kaniko / Buildpacks Job<br/>gVisor sandbox] --> reg[(Artifact Registry)]
    ctrl[Controller<br/>leader-elected] --> db
    ctrl -->|commits manifests| git[(shipzen-tenants repo)] --> argo[ArgoCD] --> app[Your app<br/>own namespace]
    user([Visitor]) --> cf[Cloudflare] --> gw[Envoy Gateway] --> app
```

**A deploy, step by step:** the UI calls the API → the API writes the deployment and
an outbox row in one transaction → the outbox relay pushes it to Redis → a worker runs
a build Job and pushes the image → the controller commits the release's manifests to
Git → ArgoCD syncs them → once the pods are ready, traffic switches to the new release.

States: `Queued → Building → Deploying → Running`, plus `Failed` and `Superseded`;
failed builds also land in a dead-letter queue. The full picture is in [docs/architecture.md](docs/architecture.md).

## Tech stack

| Layer | Technology |
|---|---|
| Services | FastAPI (API), Python (worker, controller), Next.js 16 + NextAuth (UI) |
| Runtime | GKE (Dataplane V2), Envoy Gateway (Gateway API), Cloudflare |
| Build | Kaniko, Cloud Native Buildpacks, gVisor |
| Data | Cloud SQL Postgres, Redis Streams, GCS, Artifact Registry, Secret Manager |
| Delivery | GitHub Actions, Terraform (state in GCS), ArgoCD |
| Platform | External Secrets, Kyverno, ExternalDNS, Velero |
| Observability | Prometheus, Grafana, Loki, Alertmanager |

## Repository layout

```text
api/               FastAPI service: auth, projects, deployments, webhooks, admin
  migrations/      numbered SQL migrations, applied at startup
worker/            queue consumer + build Job builder (Kaniko / Buildpacks)
controller/        reconciler: Postgres → Jinja2 manifests → tenants Git repo
  templates/       per-tenant Kubernetes manifests
shipzen_common/    code shared by the services (GitHub App, hostnames, notifications)
ui/                Next.js dashboard
infra/             platform Kubernetes manifests, synced by ArgoCD
terraform/         GKE, Cloud SQL, Redis, ArgoCD, operators, monitoring
terraform-devbox/  optional remote development VM
observability/     generator for the Grafana dashboards
scripts/           operational helpers (verification, cleanup, snapshots)
tests/             pytest suite (unit, API contract, security regressions)
docs/              user guide, architecture, security, operations runbooks
.github/workflows/ CI, image builds, infrastructure deploy/destroy
```

## Getting started

### Deploy an app on ShipZen

Your app has to listen on `0.0.0.0` and on the port in `$PORT`. Add an optional
`shipzen.yaml` for monorepos or a custom health check:

```yaml
buildContext: services/web
port: 3000
health_check_path: /healthz
```

Then create a project in the UI, pick a branch and deploy. See [docs/using-shipzen.md](docs/using-shipzen.md).

### Run it locally

```bash
# Python services and tests
pip install --require-hashes -r tests/requirements.txt   # all services + test tools, pinned
pytest    # Docker/Postgres-backed tests skip themselves when Docker isn't available

# UI checks and unit tests
cd ui && npm ci && npm run lint && npm run typecheck && npm test && cd ..

# Postgres, Redis and the API with stub auth (no Kubernetes needed)
docker compose -f docker-compose.local.yml up
```

## How changes reach production

Every pull request to `main` runs:

- **Python:** flake8 and the pytest suite, installed from hashed lock files (and a check that the locks match `requirements.in`).
- **UI:** ESLint, a TypeScript check, unit tests (Node's built-in runner) and a production `next build`.
- **Images:** all four platform images are built (not pushed) and smoke-tested; the UI is started with a read-only root filesystem, as Kubernetes runs it. The local stack (`docker-compose.local.yml`) is started too, and its API must answer.
- **Infrastructure:** `terraform validate` for both stacks, every kustomization rendered and checked against Kubernetes and CRD schemas (kubeconform), and a Trivy misconfiguration scan of Terraform, manifests and Dockerfiles.

On merge, the tests run again; only then do images build, get scanned by Trivy and
roll out, and Kubernetes manifests sync through ArgoCD. Terraform
changes go out with the **Apply Infrastructure Changes** workflow, and infrastructure
workflows only run when started by hand.

## Documentation

| Doc | What's in it |
|---|---|
| [Using ShipZen](docs/using-shipzen.md) | Repo layout, `PORT`, `shipzen.yaml`, env vars, rollback |
| [Architecture](docs/architecture.md) | Components, deploy flow, data, tenancy, identities |
| [Security](docs/security.md) | Threat model, controls, how to verify them, known gaps |
| [Design decisions](docs/decisions.md) | Why it's built this way |
| [Runbook](docs/operations/runbook.md) | Workflows, common tasks, troubleshooting |
| [Monitoring](docs/operations/monitoring.md) · [Telegram alerts](docs/operations/telegram-alerts.md) | Dashboards, alerts, phone notifications |
| [Incidents](docs/operations/incidents.md) | Problems hit so far and how they were fixed |
| [DevBox](docs/operations/devbox.md) | Optional remote development VM |
| [Roadmap](docs/roadmap.md) · [History](docs/history.md) | What's next, and how it got here |

## About this repository

ShipZen is a personal project, run as a single instance at
[shipzen.jeneeldumasia.codes](https://shipzen.jeneeldumasia.codes). It is
published to show how the platform is built and operated, not packaged for
self-hosting: the domain, cloud project and GitHub accounts are specific to that
instance. The operations docs describe how this instance is run.

No license is granted: the code is visible for reading and review, and all
rights are reserved.

## Author

Built by **Jeneel Dumasia** · [jeneeldumasia.dev](https://jeneeldumasia.dev) · [GitHub](https://github.com/jeneeldumasia)
