import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, Terminal } from "lucide-react";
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

function Pulse({ state, url }: { state: string, url?: string }) {
  const isFailed = state === "Failed";
  const isLive = state === "Ready" || state === "Running" || state === "Success";
  const isActive = ["Queued", "Building", "Deploying", "Verifying"].includes(state);

  return (
    <div className="flex flex-col items-center justify-center py-32 relative w-full max-w-2xl mx-auto">
      {/* The Aura */}
      <div className={`absolute inset-0 blur-3xl opacity-20 -z-10 rounded-full transition-all duration-1000 ${
        isFailed ? "bg-red-500" : isLive ? "bg-emerald-500" : isActive ? "bg-brand" : "bg-transparent"
      }`} />
      
      {/* The Core Ring */}
      <div className={`relative w-64 h-64 rounded-full flex flex-col items-center justify-center border-2 transition-all duration-[2000ms] ease-out ${
        isFailed ? "border-red-500 scale-95" : isLive ? "border-emerald-500 scale-105" : isActive ? "border-brand scale-100" : "border-canvas-border"
      }`}>
        
        <h2 className={`text-4xl font-display font-bold uppercase tracking-widest ${
          isFailed ? "text-red-500" : isLive ? "text-emerald-500" : isActive ? "text-text-primary" : "text-text-secondary"
        }`}>
          {state}
        </h2>
      </div>

      {isLive && url && (
        <a 
          href={url} 
          target="_blank" 
          rel="noopener noreferrer"
          className="mt-16 text-3xl font-display font-bold text-text-primary hover:text-brand transition-colors border-b-2 border-transparent hover:border-brand pb-1"
        >
          {url.replace("https://", "").replace("http://", "")}
        </a>
      )}
    </div>
  );
}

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

  return (
    <div className="w-full animate-fade-in relative">
      {needsLiveUpdates && <AutoRefresh projectId={params.id} deploymentId={params.depId} />}

      {/* Header */}
      <div className="flex items-center justify-between mb-16">
        <Link href={`/projects/${params.id}`} className="inline-flex items-center gap-2 text-sm font-bold uppercase tracking-widest text-text-secondary hover:text-text-primary transition-colors group">
          <ArrowLeft size={16} className="group-hover:-translate-x-1 transition-transform" />
          {project.name}
        </Link>

        {writable && (
          <div className="flex items-center gap-4">
            {isActive ? (
              <CancelDeployButton projectId={params.id} deploymentId={params.depId} />
            ) : (
              <RestartAppButton projectId={params.id} deploymentId={params.depId} />
            )}

            <RedeployButton projectId={params.id} deploymentId={params.depId} />
          </div>
        )}
      </div>

      <div className="text-center mb-8">
        {deployment.commit_message && (
          <p className="text-lg text-text-primary mb-1 truncate" title={deployment.commit_message}>
            {deployment.commit_message.split("\n")[0]}
          </p>
        )}
        <p className={`font-mono text-text-secondary ${deployment.commit_message ? "text-sm opacity-75" : "text-lg opacity-50"}`}>{deployment.repo_url}</p>
        <p className="flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-xs text-text-secondary mt-2">
          {deployment.commit_sha && (
            deployment.commit_url
              ? <a href={deployment.commit_url} target="_blank" rel="noopener noreferrer" className="font-mono hover:text-brand">{deployment.commit_sha.slice(0, 7)}</a>
              : <span className="font-mono">{deployment.commit_sha.slice(0, 7)}</span>
          )}
          {deployment.branch && <span>on {deployment.branch}</span>}
          {deployment.commit_author && <span>by {deployment.commit_author}</span>}
          {deployment.kind === "preview" && <span>· preview{deployment.pr_number ? ` for PR #${deployment.pr_number}` : ""}</span>}
          {deployment.triggered_by && deployment.kind !== "preview" && <span>· {describeTrigger(deployment.triggered_by)}</span>}
          {deployment.created_at && <span>· started <LocalTime iso={deployment.created_at} /></span>}
        </p>
        <p className="text-xs font-mono text-text-secondary uppercase tracking-widest mt-2">
          {shortId} • PORT {deployment.port}{isLiveRelease && " • LIVE RELEASE"}
        </p>
      </div>

      <ProgressBar state={deployment.state} />

      {/* The Pulse */}
      {deployment.state === "Running" && !standby && <Pulse state={deployment.state} url={appUrl} />}
      {standby && (
        <div className="max-w-2xl mx-auto mt-16 p-6 border border-canvas-border text-sm text-text-secondary text-center">
          <p className="font-semibold text-text-primary mb-1">Earlier release, not running</p>
          <p>
            A newer release went live, so this one was scaled down and its address no longer answers.
            It&apos;s kept as a rollback target: Rollback on the project page returns to the most recent
            earlier release.
          </p>
        </div>
      )}

      {/* Error state */}
      {deployment.state === "Failed" && deployment.last_error && (
        <div className="max-w-2xl mx-auto mt-8 p-6 border border-red-500/20 bg-red-500/10 text-red-600 dark:text-red-400 font-mono text-sm">
          <div className="flex items-center gap-2 mb-2 font-bold uppercase tracking-widest text-xs">
            <Terminal size={14} /> Critical Failure
            <CopyErrorButton text={deployment.last_error} />
          </div>
          <div className="whitespace-pre-wrap">{deployment.last_error}</div>
        </div>
      )}

      {/* What ShipZen worked out about this build (diagnosis, automatic fixes) */}
      {deployment.notes && deployment.notes.length > 0 && (
        <div className="max-w-2xl mx-auto mt-8 space-y-2">
          {deployment.notes.map((n, i) => (
            <div key={i} className={`p-4 border text-sm ${n.type === "auto_fix" ? "border-brand/30 bg-brand/5" : "border-amber-500/30 bg-amber-500/10"}`}>
              <div className="font-semibold text-text-primary">{n.message}</div>
              {n.suggestion && <div className="text-text-secondary mt-1">Fix: {n.suggestion}</div>}
            </div>
          ))}
        </div>
      )}

      {lastBuild && (
        <div className="max-w-2xl mx-auto mt-6 flex justify-center">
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
        <div className="max-w-4xl mx-auto mt-16 opacity-100 transition-opacity duration-500">
          <h2 className="text-2xl text-center font-display font-bold uppercase tracking-widest text-text-primary mb-8">
            {deployment.state}
          </h2>
          <LiveLogPanel
            projectId={params.id}
            deploymentId={params.depId}
          />
        </div>
      )}
    </div>
  );
}
