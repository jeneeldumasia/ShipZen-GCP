import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, Plus, Rocket, GitBranch, CheckCircle2, AlertTriangle, Clock, Zap, ExternalLink } from "lucide-react";
import type { Metadata } from "next";
import { api, Deployment, RollbackTarget, DEPLOYMENTS_PAGE_SIZE, canManage, canWrite, deploymentCursor, isNotFound, projectAppUrl, shownState } from "@/lib/api";
import { getProject } from "@/lib/cached";
import { appDashboardUrl } from "@/lib/grafana";
import { StatusBadge } from "@/components/StatusBadge";
import { MetricCard } from "@/components/MetricCard";
import { EmptyState } from "@/components/EmptyState";
import { PageHeader } from "@/components/PageHeader";
import { DeleteProjectButton } from "./DeleteProjectButton";
import { EnvVars } from "./EnvVars";
import { VanityDomain } from "./VanityDomain";
import { Scaling } from "./Scaling";
import { Webhooks } from "./Webhooks";
import { ProjectShortcuts } from "./ProjectShortcuts";
import { ProjectProvisioningStatus } from "./ProjectProvisioningStatus";
import { RollbackButton } from "./RollbackButton";
import { Members } from "./Members";
import { Activity } from "./Activity";
import { Suspense } from "react";
import { LocalTime } from "@/components/LocalTime";

function describeTrigger(t: string): string {
  if (t === "push") return "push";
  if (t === "rollback") return "rollback";
  if (t === "preview") return "preview";
  if (t.startsWith("redeploy:")) return "redeploy";
  if (t.startsWith("user:")) return "manual deploy";
  return t;
}

export const dynamic = "force-dynamic";

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }): Promise<Metadata> {
  try {
    return { title: (await getProject((await params).id)).name };
  } catch {
    return { title: "Project" };
  }
}

export default async function ProjectPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ before?: string }>;
}) {
  const resolvedParams = await params;
  // ?before=<cursor> shows older deployments, a page at a time.
  const before = (await searchParams).before || undefined;
  let project;
  let deployments: Deployment[] = [];
  let newest: Deployment[] = [];
  let rollbackTarget: RollbackTarget | null = null;

  // Only a missing project is "not found"; an API that is down or restarting
  // goes to the error page (with Try again) instead of a misleading 404.
  try { project = await getProject(resolvedParams.id); }
  catch (e) { if (isNotFound(e)) notFound(); throw e; }

  try {
    [deployments, newest, rollbackTarget] = await Promise.all([
      api.deployments.list(resolvedParams.id, before),
      before ? api.deployments.list(resolvedParams.id) : Promise.resolve([] as Deployment[]),
      // Roll back shows only when the API has a release to return to (an earlier
      // production release with a different image), and says which one.
      canWrite(project.my_role) ? api.projects.rollbackTarget(project.id).catch(() => null) : null,
    ]);
    if (!before) newest = deployments;
  }
  catch {}

  // Counts over every deployment when the API gives them, else over this page.
  const counts = project.deployment_counts;
  const total    = counts?.total ?? deployments.length;
  const running  = counts?.running ?? deployments.filter(d => shownState(d) === "Running").length;
  const failed   = counts?.failed ?? deployments.filter(d => d.state === "Failed").length;
  const building = counts?.active ?? deployments.filter(d => ["Queued","Building","Deploying","Verifying"].includes(d.state)).length;
  const olderHref = deployments.length === DEPLOYMENTS_PAGE_SIZE
    ? `/projects/${resolvedParams.id}?before=${encodeURIComponent(deploymentCursor(deployments[deployments.length - 1]))}`
    : null;
  // Hide what the API would refuse anyway (viewers can't deploy; only owners delete).
  const writable = canWrite(project.my_role);
  const manager = canManage(project.my_role);
  // The app's address, shown up top so it's one click from the project.
  const live = newest.find(d => d.deployment_id === project.live_deployment_id);
  const appUrl = projectAppUrl(project, !!live && shownState(live) === "Running", process.env.NEXT_PUBLIC_APP_DOMAIN);

  return (
    <div>
      <Link href="/" className="inline-flex items-center gap-1.5 text-sm text-text-secondary hover:text-text-primary mb-6 group">
        <ArrowLeft size={14} className="group-hover:-translate-x-0.5 transition-transform" />
        All Projects
      </Link>

      <PageHeader
        title={project.name}
        description={
          <span className="flex items-center gap-2 mt-1">
            <code className="text-xs bg-black/5 dark:bg-white/5 text-text-secondary px-2 py-0.5 rounded font-mono">{project.namespace}</code>
            <span className="text-canvas-border">·</span>
            <span className="text-xs text-text-secondary">
              Created <LocalTime iso={project.created_at} style="longdate" />
            </span>
          </span>
        }
        actions={
          <>
            {rollbackTarget && <RollbackButton projectId={project.id} target={rollbackTarget} />}
            {writable && (
              <Link href={`/projects/${project.id}/deployments/new`} className="btn-primary">
                <Plus size={15} /> Deploy
              </Link>
            )}
            {manager && <DeleteProjectButton projectId={project.id} projectName={project.name} />}
          </>
        }
      />

      {/* Status badge inline, and where the app answers */}
      <div className="mb-6 -mt-4 flex flex-wrap items-center gap-3">
        <StatusBadge status={project.status} size="md" />
        {appUrl && (
          <a href={appUrl} target="_blank" rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-sm font-mono text-brand hover:text-brand-hover">
            {appUrl.replace("https://", "")}
            <ExternalLink size={13} aria-hidden="true" />
            <span className="sr-only">(opens in a new tab)</span>
          </a>
        )}
        {project.live_deployment_id && (
          <a href={appDashboardUrl(project.namespace)} target="_blank" rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-xs text-text-secondary hover:text-brand">
            Logs and charts in Grafana
            <ExternalLink size={12} aria-hidden="true" />
            <span className="sr-only">(opens in a new tab)</span>
          </a>
        )}
      </div>

      <ProjectProvisioningStatus projectId={project.id} initialStatus={project.status} />

      {/* Metrics */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
        <MetricCard label="Total"      value={total} icon={Zap} />
        <MetricCard label="Running"    value={running}  icon={CheckCircle2} color="green" />
        <MetricCard label="Building"   value={building} icon={Clock}        color="blue" />
        <MetricCard label="Failed"     value={failed}   icon={AlertTriangle} color="red" />
      </div>

      {/* Deployments */}
      <div className="card overflow-hidden">
        <div className="flex items-center justify-between px-6 py-4 border-b border-canvas-border">
          <h2 className="text-sm font-semibold text-text-primary">Deployments</h2>
          {writable && (
            <Link href={`/projects/${project.id}/deployments/new`} className="btn-primary text-xs py-1.5 px-3">
              <Plus size={13} /> Deploy
            </Link>
          )}
        </div>

        {project.pending_push && (
          <div className="flex items-center gap-2 px-6 py-3 text-xs text-text-secondary border-b border-canvas-border bg-brand/5">
            <Clock size={13} className="shrink-0 text-brand" />
            <span>
              A newer push
              {project.pending_push.commit_sha && (
                <> (<span className="font-mono">{project.pending_push.commit_sha.slice(0, 7)}</span>
                {project.pending_push.commit_message && <>: {project.pending_push.commit_message.split("\n")[0]}</>})</>
              )}{" "}
              will deploy when the current deployment finishes.
            </span>
          </div>
        )}

        {before && deployments.length === 0 ? (
          <p className="px-6 py-8 text-sm text-text-secondary text-center">No older deployments.</p>
        ) : deployments.length === 0 ? (
          <EmptyState
            icon={Rocket}
            title="No deployments yet"
            description="Submit a repository URL to deploy it to this project's namespace."
            action={writable ? (
              <Link href={`/projects/${project.id}/deployments/new`} className="btn-primary">
                <Rocket size={15} /> Deploy Now
              </Link>
            ) : undefined}
          />
        ) : (
          <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-canvas-border bg-black/5 dark:bg-white/5">
                <th className="text-left px-6 py-3 text-xs font-semibold text-text-secondary uppercase tracking-wide">Repository</th>
                <th className="text-left px-6 py-3 text-xs font-semibold text-text-secondary uppercase tracking-wide">State</th>
                <th className="text-left px-6 py-3 text-xs font-semibold text-text-secondary uppercase tracking-wide">Port</th>
                <th className="text-left px-6 py-3 text-xs font-semibold text-text-secondary uppercase tracking-wide">Updated</th>
                <th className="px-6 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-canvas-border">
              {deployments.map((d) => (
                <tr key={d.deployment_id} className="table-row-hover group">
                  <td className="px-6 py-4">
                    <div className="flex items-center gap-2.5">
                      <GitBranch size={14} className="text-text-secondary flex-shrink-0" />
                      <span className="text-sm text-text-primary truncate max-w-xs">
                        {d.commit_message ?? d.repo_url}
                      </span>
                      {d.kind === "preview" && (
                        <span className="text-[10px] font-semibold uppercase tracking-wider px-1.5 py-0.5 rounded bg-brand/10 text-brand border border-brand/30">
                          Preview{d.pr_number ? ` · PR #${d.pr_number}` : ""}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2 mt-1 ml-[22px] text-xs text-text-secondary">
                      {d.commit_sha && (
                        d.commit_url
                          ? <a href={d.commit_url} target="_blank" rel="noopener noreferrer" className="font-mono hover:text-brand">{d.commit_sha.slice(0, 7)}</a>
                          : <span className="font-mono">{d.commit_sha.slice(0, 7)}</span>
                      )}
                      {d.branch && <span>on {d.branch}</span>}
                      {d.commit_author && <span>by {d.commit_author}</span>}
                      {d.triggered_by && <span className="opacity-75">· {describeTrigger(d.triggered_by)}</span>}
                    </div>
                    {d.last_error && d.state === "Failed" && (
                      <p className="text-xs text-red-500 mt-1 ml-[22px] truncate max-w-xs">{d.last_error}</p>
                    )}
                  </td>
                  <td className="px-6 py-4"><StatusBadge status={shownState(d)} /></td>
                  <td className="px-6 py-4">
                    <code className="text-xs bg-black/5 dark:bg-white/5 text-text-secondary px-1.5 py-0.5 rounded">{d.port}</code>
                  </td>
                  <td className="px-6 py-4 text-xs text-text-secondary">
                    <LocalTime iso={d.updated_at} />
                  </td>
                  <td className="px-6 py-4 text-right">
                    <Link
                      href={`/projects/${project.id}/deployments/${d.deployment_id}`}
                      className="text-xs font-medium text-brand hover:text-brand-hover opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100 transition-opacity"
                    >
                      View →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}

        {(before || olderHref) && (
          <div className="flex items-center justify-between px-6 py-3 border-t border-canvas-border text-xs">
            {before ? (
              <Link href={`/projects/${project.id}`} className="text-brand hover:text-brand-hover">← Newest deployments</Link>
            ) : <span />}
            {olderHref && (
              <Link href={olderHref} className="text-brand hover:text-brand-hover">Older deployments →</Link>
            )}
          </div>
        )}
      </div>

      <VanityDomain projectId={project.id} initial={project.subdomain ?? null} />
      <Scaling projectId={project.id} initial={{
        size: project.instance_size ?? "small", min: project.min_instances ?? 1, max: project.max_instances ?? 1,
      }} />
      <EnvVars projectId={project.id} />
      {manager && <Members projectId={project.id} />}
      <Suspense fallback={null}>
        <Activity projectId={project.id} />
      </Suspense>
      <Webhooks />
      <ProjectShortcuts projectId={project.id} />
    </div>
  );
}
