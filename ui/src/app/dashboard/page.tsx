import Link from "next/link";
import { Plus, FolderGit2, CircleCheck, Loader, TriangleAlert, ArrowRight, GitBranch, History } from "lucide-react";
import { api, auditActor, describeAudit, needsAttention, projectHeadline, Project, PROJECTS_PAGE_SIZE, type AuditLog } from "@/lib/api";
import { StatusBadge } from "@/components/StatusBadge";
import { LocalTime } from "@/components/LocalTime";
import { MetricCard } from "@/components/MetricCard";
import { ProjectAvatar } from "@/components/ProjectAvatar";
import { EmptyState } from "@/components/EmptyState";
import { Greeting } from "./Greeting";

export const dynamic = "force-dynamic";
export const metadata = { title: "Dashboard" };

const RECENT_ACTIVITY = 8;
const IN_PROGRESS = new Set(["Queued", "Building", "Deploying", "Verifying", "Retry"]);

export default async function DashboardPage() {
  // No catch: if the API can't be reached, the error page (with Try again)
  // shows instead of "no projects", which read as if they had been deleted.
  // One more than a page tells us whether there are more than we show.
  // Activity is extra: without it the dashboard still works.
  const [fetched, activity, me] = await Promise.all([
    api.projects.list(0, PROJECTS_PAGE_SIZE + 1) as Promise<Project[]>,
    api.audit.listGlobal(RECENT_ACTIVITY).catch((): AuditLog[] => []),
    api.users.me().catch(() => null),
  ]);
  const hasMore = fetched.length > PROJECTS_PAGE_SIZE;
  const projects = fetched.slice(0, PROJECTS_PAGE_SIZE);

  // An app whose newest deploy failed needs attention too, even though its
  // project is Ready: this used to say "All systems operational" then.
  const attentionCount = projects.filter(needsAttention).length;
  const runningCount = projects.filter((p) => p.status === "Ready" && p.latest_deployment_state === "Running").length;
  const inProgressCount = projects.filter((p) => p.latest_deployment_state && IN_PROGRESS.has(p.latest_deployment_state)).length;

  let systemStatus = "Welcome to ShipZen.";
  if (projects.length > 0) {
    const hasDeployments = projects.some(p => p.deployments_count && p.deployments_count > 0);
    if (!hasDeployments) {
      systemStatus = "Ready for your first deployment.";
    } else if (attentionCount === 0) {
      systemStatus = "All systems operational.";
    } else {
      systemStatus = `${attentionCount} project${attentionCount > 1 ? 's' : ''} need${attentionCount === 1 ? 's' : ''} attention.`;
    }
  }

  // Projects that need attention first, then the most recently deployed.
  const sorted = [...projects].sort((a, b) => {
    const na = needsAttention(a) ? 1 : 0, nb = needsAttention(b) ? 1 : 0;
    if (na !== nb) return nb - na;
    return (b.latest_deployment_at ?? b.created_at).localeCompare(a.latest_deployment_at ?? a.created_at);
  });

  return (
    <div className="animate-fade-in">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between mb-8">
        <div>
          <h1 className="text-2xl sm:text-[28px] font-semibold tracking-tight text-text-primary"><Greeting /></h1>
          <p className="mt-1.5 flex items-center gap-2 text-sm text-text-secondary">
            <span className={`h-2 w-2 rounded-full ${attentionCount ? "bg-amber-500" : "bg-emerald-500"}`} />
            {systemStatus}
          </p>
        </div>
        {projects.length > 0 && (
          <Link href="/projects/new" className="btn-primary self-start sm:self-auto">
            <Plus size={16} />
            New project
          </Link>
        )}
      </div>

      {projects.length === 0 ? (
        <EmptyState
          icon={FolderGit2}
          title="No projects yet"
          description="Connect a GitHub repository and ShipZen builds and runs it for you."
          action={
            <Link href="/projects/new" className="btn-primary">
              <Plus size={16} /> Create your first project
            </Link>
          }
        />
      ) : (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
            <MetricCard label="Projects" value={projects.length + (hasMore ? "+" : "")} icon={FolderGit2} />
            <MetricCard label="Running" value={runningCount} icon={CircleCheck} color="green" />
            <MetricCard label="Deploying" value={inProgressCount} icon={Loader} color="blue" />
            <MetricCard label="Need attention" value={attentionCount} icon={TriangleAlert} color={attentionCount ? "amber" : "default"} />
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <section className="card lg:col-span-2 overflow-hidden">
              <div className="card-header">
                <h2 className="text-sm font-semibold text-text-primary">Projects</h2>
                <Link href="/projects" className="inline-flex items-center gap-1 text-sm text-text-secondary hover:text-text-primary">
                  View all <ArrowRight size={14} />
                </Link>
              </div>
              <ul className="divide-y divide-canvas-border">
                {sorted.slice(0, 8).map((p) => (
                  <li key={p.id}>
                    <Link href={`/projects/${p.id}`} className="group flex items-center gap-4 px-5 py-3.5 hover:bg-canvas-hover/50 transition-colors">
                      <ProjectAvatar name={p.name} />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium text-text-primary group-hover:text-brand transition-colors">{p.name}</p>
                        <p className="mt-0.5 flex items-center gap-1.5 truncate text-xs text-text-muted">
                          <GitBranch size={12} />
                          <span className="truncate">{p.github_repo_full_name ?? p.repo_url?.replace(/^https?:\/\/(www\.)?github\.com\//, "") ?? p.namespace}</span>
                          {p.branch && <span className="font-mono">· {p.branch}</span>}
                        </p>
                      </div>
                      <div className="hidden sm:block text-right text-xs text-text-muted whitespace-nowrap">
                        {p.latest_deployment_at
                          ? <LocalTime iso={p.latest_deployment_at} style="date" />
                          : "No deploys yet"}
                      </div>
                      <StatusBadge status={projectHeadline(p)} />
                    </Link>
                  </li>
                ))}
              </ul>
              {(hasMore || sorted.length > 8) && (
                <p className="border-t border-canvas-border px-5 py-3 text-sm text-text-secondary">
                  {hasMore ? `Showing your ${PROJECTS_PAGE_SIZE} newest projects. ` : ""}
                  <Link href="/projects" className="text-brand hover:underline">See all projects</Link>
                </p>
              )}
            </section>

            <section className="card overflow-hidden">
              <div className="card-header">
                <h2 className="text-sm font-semibold text-text-primary">Recent activity</h2>
                <History size={15} className="text-text-muted" />
              </div>
              {activity.length === 0 ? (
                <p className="px-5 py-8 text-center text-sm text-text-muted">Nothing has happened yet.</p>
              ) : (
                <ol className="px-5 py-4 space-y-4">
                  {activity.map((e) => (
                    <li key={e.id} className="relative pl-5 text-sm">
                      <span className="absolute left-0 top-1.5 h-2 w-2 rounded-full bg-brand/70 ring-4 ring-brand/10" />
                      <p className="text-text-secondary leading-snug">
                        <span className="font-medium text-text-primary">{auditActor(e, me?.user_id)}</span>{" "}
                        {describeAudit(e)}
                      </p>
                      <p className="mt-0.5 text-xs text-text-muted">
                        <Link href={`/projects/${e.project_id}`} className="font-medium text-text-secondary hover:text-brand">
                          {e.project_name ?? "project"}
                        </Link>
                        {" · "}<LocalTime iso={e.timestamp} />
                      </p>
                    </li>
                  ))}
                </ol>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
