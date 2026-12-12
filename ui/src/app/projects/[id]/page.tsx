import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, Plus, Rocket, GitBranch, CheckCircle2, AlertTriangle, Clock, Zap, ExternalLink, ChevronRight, BarChart3 } from "lucide-react";
import type { Metadata } from "next";
import { api, Deployment, RollbackTarget, DEPLOYMENTS_PAGE_SIZE, canManage, canWrite, deploymentCursor, isNotFound, projectAppUrl, shownState, describeTrigger } from "@/lib/api";
import { getProject } from "@/lib/cached";
import { appDashboardUrl } from "@/lib/grafana";
import { StatusBadge } from "@/components/StatusBadge";
import { MetricCard } from "@/components/MetricCard";
import { EmptyState } from "@/components/EmptyState";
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
import { ProjectAvatar } from "@/components/ProjectAvatar";
import { cn } from "@/lib/cn";

const TABS = [
  { id: "deployments", label: "Deployments" },
  { id: "settings", label: "Settings" },
  { id: "activity", label: "Members & activity" },
] as const;
type Tab = (typeof TABS)[number]["id"];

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
  searchParams: Promise<{ before?: string; tab?: string }>;
}) {
  const resolvedParams = await params;
  const sp = await searchParams;
  // ?before=<cursor> shows older deployments, a page at a time.
  const before = sp.before || undefined;
  // ?tab= picks the section: deployments (default), settings, activity.
  const tab: Tab = TABS.some(t => t.id === sp.tab) ? (sp.tab as Tab) : "deployments";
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

  const tabHref = (t: Tab) => t === "deployments" ? `/projects/${project.id}` : `/projects/${project.id}?tab=${t}`;
  const repoName = project.github_repo_full_name ?? project.repo_url?.replace(/^https?:\/\/(www\.)?github\.com\//, "");

  return (
    <div>
      <Link href="/projects" className="inline-flex items-center gap-1.5 text-sm text-text-secondary hover:text-text-primary mb-5 group">
        <ArrowLeft size={14} className="group-hover:-translate-x-0.5 transition-transform" />
        Projects
      </Link>

      <div className="flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between mb-6">
        <div className="flex items-start gap-4 min-w-0">
          <ProjectAvatar name={project.name} size="lg" />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-2xl sm:text-[28px] font-semibold tracking-tight text-text-primary truncate">{project.name}</h1>
              <StatusBadge status={project.status} />
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-text-secondary">
              <code className="text-xs bg-canvas-raised text-text-secondary px-1.5 py-0.5 rounded font-mono">{project.namespace}</code>
              {repoName && (
                <span className="inline-flex items-center gap-1.5">
                  <GitBranch size={13} className="text-text-muted" />
                  {repoName}{project.branch && <span className="font-mono text-xs text-text-muted">· {project.branch}</span>}
                </span>
              )}
              <span className="text-text-muted">Created <LocalTime iso={project.created_at} style="longdate" /></span>
            </div>
            {(appUrl || project.live_deployment_id) && (
              <div className="mt-3 flex flex-wrap items-center gap-2">
                {appUrl && (
                  <a href={appUrl} target="_blank" rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-lg border border-brand/30 bg-brand/10 px-2.5 py-1 text-sm font-medium text-brand hover:bg-brand/15 transition-colors">
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                    {appUrl.replace("https://", "")}
                    <ExternalLink size={13} aria-hidden="true" />
                    <span className="sr-only">(opens in a new tab)</span>
                  </a>
                )}
                {project.live_deployment_id && (
                  <a href={appDashboardUrl(project.namespace)} target="_blank" rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-lg border border-canvas-border px-2.5 py-1 text-sm text-text-secondary hover:text-text-primary hover:bg-canvas-hover transition-colors">
                    <BarChart3 size={13} />
                    Logs and charts in Grafana
                    <ExternalLink size={12} aria-hidden="true" />
                    <span className="sr-only">(opens in a new tab)</span>
                  </a>
                )}
              </div>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {rollbackTarget && <RollbackButton projectId={project.id} target={rollbackTarget} />}
          {writable && (
            <Link href={`/projects/${project.id}/deployments/new`} className="btn-primary">
              <Rocket size={15} /> Deploy
            </Link>
          )}
        </div>
      </div>

      <ProjectProvisioningStatus projectId={project.id} initialStatus={project.status} />

      {/* Tabs */}
      <nav className="mb-6 flex gap-1 overflow-x-auto border-b border-canvas-border" aria-label="Project sections">
        {TABS.map(t => (
          <Link
            key={t.id}
            href={tabHref(t.id)}
            aria-current={tab === t.id ? "page" : undefined}
            className={cn(
              "-mb-px whitespace-nowrap border-b-2 px-3 py-2.5 text-sm font-medium transition-colors",
              tab === t.id ? "border-brand text-text-primary" : "border-transparent text-text-secondary hover:text-text-primary",
            )}
          >
            {t.label}
            {t.id === "deployments" && total > 0 && (
              <span className="ml-2 rounded-full bg-canvas-raised px-1.5 py-0.5 text-[11px] text-text-secondary">{total}</span>
            )}
          </Link>
        ))}
      </nav>

      {tab === "deployments" && (<>
      {/* Metrics */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
        <MetricCard label="Deployments" value={total} icon={Zap} />
        <MetricCard label="Running"    value={running}  icon={CheckCircle2} color="green" />
        <MetricCard label="Building"   value={building} icon={Clock}        color="blue" />
        <MetricCard label="Failed"     value={failed}   icon={AlertTriangle} color="red" />
      </div>

      {/* Deployments */}
      <div className="card overflow-hidden">
        <div className="card-header">
          <h2 className="text-sm font-semibold text-text-primary">Deployments</h2>
          {writable && (
            <Link href={`/projects/${project.id}/deployments/new`} className="btn-secondary !px-3 !py-1.5 text-xs">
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
          <div className="p-4"><EmptyState
            icon={Rocket}
            title="No deployments yet"
            description="Submit a repository URL to deploy it to this project's namespace."
            action={writable ? (
              <Link href={`/projects/${project.id}/deployments/new`} className="btn-primary">
                <Rocket size={15} /> Deploy Now
              </Link>
            ) : undefined}
          /></div>
        ) : (
          <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-canvas-border bg-canvas-raised/60">
                <th className="text-left px-5 py-2.5 text-xs font-medium text-text-muted">Commit</th>
                <th className="text-left px-5 py-2.5 text-xs font-medium text-text-muted">Status</th>
                <th className="text-left px-5 py-2.5 text-xs font-medium text-text-muted">Port</th>
                <th className="text-left px-5 py-2.5 text-xs font-medium text-text-muted">Updated</th>
                <th className="px-5 py-2.5" />
              </tr>
            </thead>
            <tbody className="divide-y divide-canvas-border">
              {deployments.map((d) => (
                <tr key={d.deployment_id} className="hover:bg-canvas-hover/50 transition-colors group">
                  <td className="px-5 py-3.5">
                    <div className="flex items-center gap-2.5">
                      <GitBranch size={14} className="text-text-secondary flex-shrink-0" />
                      <Link href={`/projects/${project.id}/deployments/${d.deployment_id}`} className="text-sm font-medium text-text-primary truncate max-w-xs hover:text-brand">
                        {(d.commit_message ?? d.repo_url).split("\n")[0]}
                      </Link>
                      {d.kind === "preview" && (
                        <span className="text-[11px] font-medium px-1.5 py-0.5 rounded-md bg-brand/10 text-brand border border-brand/30">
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
                  <td className="px-5 py-3.5"><StatusBadge status={shownState(d)} /></td>
                  <td className="px-5 py-3.5">
                    <code className="text-xs bg-canvas-raised text-text-secondary px-1.5 py-0.5 rounded">{d.port}</code>
                  </td>
                  <td className="px-5 py-3.5 text-xs text-text-secondary">
                    <LocalTime iso={d.updated_at} />
                  </td>
                  <td className="px-5 py-3.5 text-right">
                    <Link
                      href={`/projects/${project.id}/deployments/${d.deployment_id}`}
                      className="inline-flex items-center gap-0.5 text-xs font-medium text-text-secondary hover:text-brand transition-colors"
                      aria-label="View deployment"
                    >
                      View <ChevronRight size={14} />
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}

        {(before || olderHref) && (
          <div className="flex items-center justify-between px-5 py-3 border-t border-canvas-border text-sm">
            {before ? (
              <Link href={`/projects/${project.id}`} className="text-brand hover:text-brand-hover">← Newest deployments</Link>
            ) : <span />}
            {olderHref && (
              <Link href={olderHref} className="text-brand hover:text-brand-hover">Older deployments →</Link>
            )}
          </div>
        )}
      </div>

      </>)}

      {tab === "settings" && (
        <div className="[&>*:first-child]:mt-0">
          <Webhooks projectId={project.id} repo={project.github_repo_full_name ?? null}
                    branch={project.branch || "main"} writable={writable} />
          <VanityDomain projectId={project.id} initial={project.subdomain ?? null} />
          <Scaling projectId={project.id} initial={{
            size: project.instance_size ?? "small", min: project.min_instances ?? 1, max: project.max_instances ?? 1,
          }} />
          <EnvVars projectId={project.id} />
          {manager && (
            <div className="card mt-6 border-red-500/30 overflow-hidden">
              <div className="card-header border-red-500/20">
                <h2 className="text-sm font-semibold text-red-600 dark:text-red-400">Danger zone</h2>
              </div>
              <div className="flex flex-col gap-4 p-6 sm:flex-row sm:items-center sm:justify-between">
                <p className="text-sm text-text-secondary max-w-xl">
                  Deleting <strong className="text-text-primary">{project.name}</strong> stops its app and removes its
                  namespace, deployments and settings. This can&apos;t be undone.
                </p>
                <DeleteProjectButton projectId={project.id} projectName={project.name} />
              </div>
            </div>
          )}
        </div>
      )}

      {tab === "activity" && (
        <div className="[&>*:first-child]:mt-0">
          {manager && <Members projectId={project.id} />}
          <Suspense fallback={null}>
            <Activity projectId={project.id} />
          </Suspense>
        </div>
      )}

      <ProjectShortcuts projectId={project.id} />
    </div>
  );
}
