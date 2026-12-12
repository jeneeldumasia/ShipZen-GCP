import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, Terminal, ExternalLink, GitCommitHorizontal, GitBranch, User, Clock, Hash, Plug, Radio } from "lucide-react";
import { StatusBadge } from "@/components/StatusBadge";
import type { Metadata } from "next";
import { api, canWrite, describeTrigger, isNotFound, releaseUrl, shownState } from "@/lib/api";
import { LocalTime } from "@/components/LocalTime";
import { getDeployment, getProject } from "@/lib/cached";
import { AutoRefresh } from "./AutoRefresh";
import { RedeployButton } from "./RedeployButton";
import { RestartAppButton } from "./RestartAppButton";
import { CancelDeployButton } from "./CancelDeployButton";
import { ProgressBar } from "./ProgressBar";
import { LiveLogPanel } from "./LiveLogPanel";
import { LogViewer } from "./LogViewer";
import { CopyErrorButton } from "./CopyErrorButton";
import { RuntimeLogs } from "./RuntimeLogs";
import { AppMetrics } from "./AppMetrics";

export const dynamic = "force-dynamic";

// The tab shows the state ("Building · my-app"), and it updates with the
// page's live refresh, so a build can be watched from another tab.
export async function generateMetadata(props: { params: Promise<{ id: string; depId: string }> }): Promise<Metadata> {
  const params = await props.params;
  try {
    const [deployment, project] = await Promise.all([getDeployment(params.id, params.depId), getProject(params.id)]);
    return { title: `${deployment.state} · ${project.name}` };
  } catch {
    return { title: "Deployment" };
  }
}

export default async function DeploymentPage(props: { params: Promise<{ id: string; depId: string }> }) {
  const params = await props.params;
  let deployment;
  let project;
  try { 
    deployment = await getDeployment(params.id, params.depId);
    project = await getProject(params.id);
  }
  catch (e) { if (isNotFound(e)) notFound(); throw e; }

  const isActive = ["Queued", "Building", "Deploying", "Verifying"].includes(deployment.state);
  const needsLiveUpdates = isActive;
  const shortId = deployment.deployment_id.slice(0, 8);
  const appDomain = process.env.NEXT_PUBLIC_APP_DOMAIN;
  // Same slug the controller uses for the release hostname (the raw name broke
  // the link for names with capitals, spaces or dots).
  const appUrl = appDomain ? releaseUrl(deployment.deployment_id, project.name, appDomain) : `http://localhost:${deployment.port}`;
  const writable = canWrite(project.my_role);
  // An earlier production release: still 'Running' in the database, scaled to
  // zero once a newer one went live and kept as a rollback target. Its address
  // doesn't answer, so it gets no link and no live metrics.
  const standby = shownState(deployment) === "Standby";
  const isLiveRelease = project.live_deployment_id === deployment.deployment_id;
  // The stored log of the newest build, once the build is over (rollbacks have none).
  const lastBuild = isActive
    ? undefined
    : (await api.builds.list(params.id, params.depId).catch(() => []))[0];

  const shown = shownState(deployment);
  const isRunning = deployment.state === "Running" && !standby;
  const title = deployment.commit_message?.split("\n")[0] || deployment.repo_url.replace(/^https?:\/\/(www\.)?github\.com\//, "");

  return (
    <div className="w-full animate-fade-in relative">
      {needsLiveUpdates && <AutoRefresh projectId={params.id} deploymentId={params.depId} />}

      <Link href={`/projects/${params.id}`} className="inline-flex items-center gap-1.5 text-sm text-text-secondary hover:text-text-primary mb-5 group">
        <ArrowLeft size={14} className="group-hover:-translate-x-0.5 transition-transform" />
        {project.name}
      </Link>

      {/* Header */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between mb-6">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-semibold tracking-tight text-text-primary truncate max-w-full" title={deployment.commit_message ?? undefined}>
              {title}
            </h1>
            <StatusBadge status={shown} size="md" />
            {isLiveRelease && (
              <span className="inline-flex items-center gap-1 rounded-full border border-brand/30 bg-brand/10 px-2 py-0.5 text-xs font-medium text-brand">
                <Radio size={12} /> Live release
              </span>
            )}
            {deployment.kind === "preview" && (
              <span className="rounded-full border border-canvas-border px-2 py-0.5 text-xs text-text-secondary">
                Preview{deployment.pr_number ? ` · PR #${deployment.pr_number}` : ""}
              </span>
            )}
          </div>
          <p className="mt-1.5 font-mono text-sm text-text-muted truncate">{deployment.repo_url}</p>
        </div>

        {writable && (
          <div className="flex items-center gap-2 shrink-0">
            {isActive ? (
              <CancelDeployButton projectId={params.id} deploymentId={params.depId} />
            ) : (
              <RestartAppButton projectId={params.id} deploymentId={params.depId} />
            )}

            <RedeployButton projectId={params.id} deploymentId={params.depId} />
          </div>
        )}
      </div>

      {/* Summary: progress and the app's address, then the details */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 items-start">
        <section className="card lg:col-span-2 p-6 flex flex-col gap-6">
          <ProgressBar state={deployment.state} />

          {isRunning && (
            <div className="flex flex-col gap-3 rounded-lg border border-emerald-500/25 bg-emerald-500/5 p-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0">
                <p className="flex items-center gap-2 text-xs font-medium text-emerald-600 dark:text-emerald-400">
                  <span className="relative flex h-2 w-2">
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-500 opacity-60" />
                    <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
                  </span>
                  Running
                </p>
                <p className="mt-1 truncate font-mono text-sm text-text-primary">{appUrl.replace(/^https?:\/\//, "")}</p>
              </div>
              <a href={appUrl} target="_blank" rel="noopener noreferrer" className="btn-primary shrink-0">
                Visit app <ExternalLink size={14} aria-hidden="true" />
                <span className="sr-only">(opens in a new tab)</span>
              </a>
            </div>
          )}

          {standby && (
            <div className="rounded-lg border border-canvas-border bg-canvas-raised/50 p-4 text-sm text-text-secondary">
              <p className="font-semibold text-text-primary mb-1">Earlier release, not running</p>
              <p>
                A newer release went live, so this one was scaled down and its address no longer answers.
                It&apos;s kept as a rollback target: Rollback on the project page returns to the most recent
                earlier release.
              </p>
            </div>
          )}

          {isActive && (
            <p className="text-sm text-text-secondary">
              {deployment.state === "Queued" ? "Waiting for a builder. " : `${deployment.state}... `}
              This page updates by itself.
            </p>
          )}
        </section>

        <section className="card p-5">
          <h2 className="text-sm font-semibold text-text-primary mb-4">Details</h2>
          <dl className="space-y-3 text-sm">
            {deployment.commit_sha && (
              <Detail icon={GitCommitHorizontal} label="Commit">
                {deployment.commit_url
                  ? <a href={deployment.commit_url} target="_blank" rel="noopener noreferrer" className="font-mono text-brand hover:underline">{deployment.commit_sha.slice(0, 7)}</a>
                  : <span className="font-mono">{deployment.commit_sha.slice(0, 7)}</span>}
              </Detail>
            )}
            {deployment.branch && <Detail icon={GitBranch} label="Branch"><span className="font-mono">{deployment.branch}</span></Detail>}
            {(deployment.commit_author || deployment.triggered_by) && (
              <Detail icon={User} label="By">
                {deployment.commit_author ?? ""}
                {deployment.triggered_by && deployment.kind !== "preview" && (
                  <span className="text-text-muted">{deployment.commit_author ? " · " : ""}{describeTrigger(deployment.triggered_by)}</span>
                )}
              </Detail>
            )}
            {deployment.created_at && <Detail icon={Clock} label="Started"><LocalTime iso={deployment.created_at} /></Detail>}
            <Detail icon={Plug} label="Port"><span className="font-mono">{deployment.port}</span></Detail>
            <Detail icon={Hash} label="ID"><span className="font-mono text-text-secondary" title={deployment.deployment_id}>{shortId}</span></Detail>
          </dl>
        </section>
      </div>

      {/* Error state */}
      {deployment.state === "Failed" && deployment.last_error && (
        <div className="mt-6 rounded-xl border border-red-500/30 bg-red-500/5 overflow-hidden">
          <div className="flex items-center gap-2 px-5 py-3 border-b border-red-500/20 text-sm font-semibold text-red-600 dark:text-red-400">
            <Terminal size={15} /> Why it failed
            <span className="ml-auto"><CopyErrorButton text={deployment.last_error} /></span>
          </div>
          <div className="px-5 py-4 whitespace-pre-wrap font-mono text-sm text-red-700 dark:text-red-300">{deployment.last_error}</div>
        </div>
      )}

      {/* What ShipZen worked out about this build (diagnosis, automatic fixes) */}
      {deployment.notes && deployment.notes.length > 0 && (
        <div className="mt-6 space-y-2">
          {deployment.notes.map((n, i) => (
            <div key={i} className={`p-4 rounded-xl border text-sm ${n.type === "auto_fix" ? "border-brand/30 bg-brand/5" : "border-amber-500/30 bg-amber-500/10"}`}>
              <div className="font-semibold text-text-primary">{n.message}</div>
              {n.suggestion && <div className="text-text-secondary mt-1">Fix: {n.suggestion}</div>}
            </div>
          ))}
        </div>
      )}

      {lastBuild && (
        <div className="mt-6">
          <LogViewer
            projectId={params.id}
            deploymentId={params.depId}
            buildId={lastBuild.build_id}
            deploymentState={deployment.state}
          />
        </div>
      )}

      {/* The running app: what it prints, and how it's doing */}
      {(deployment.state === "Running" || deployment.state === "Failed") && (
        <RuntimeLogs projectId={params.id} deploymentId={params.depId} />
      )}
      {deployment.state === "Running" && !standby && <AppMetrics projectId={params.id} />}

      {/* Live Cinematic Logs */}
      {isActive && (
        <div className="mt-6">
          <LiveLogPanel
            projectId={params.id}
            deploymentId={params.depId}
          />
        </div>
      )}
    </div>
  );
}

function Detail({ icon: Icon, label, children }: { icon: React.ComponentType<{ size?: number; className?: string }>; label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-4">
      <dt className="flex items-center gap-2 text-text-muted"><Icon size={14} />{label}</dt>
      <dd className="min-w-0 truncate text-right text-text-primary">{children}</dd>
    </div>
  );
}
