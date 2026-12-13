import Link from "next/link";
import { ArrowUpRight, Plus } from "lucide-react";
import { api, auditActor, describeAudit, needsAttention, projectHeadline, Project, PROJECTS_PAGE_SIZE, type AuditLog } from "@/lib/api";
import { StatusBadge } from "@/components/StatusBadge";
import { LocalTime } from "@/components/LocalTime";
import { Greeting } from "./Greeting";

export const dynamic = "force-dynamic";
export const metadata = { title: "Dashboard" };

const RECENT_ACTIVITY = 8;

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

  return (
    <div className="w-full flex flex-col items-center justify-center min-h-[70vh] animate-fade-in">
      {/* Intelligent Greeting */}
      <div className="w-full max-w-4xl flex flex-col gap-6 sm:flex-row sm:items-center sm:justify-between mb-16">
        <div className="text-left">
          <h1 className="text-5xl font-display font-bold text-text-primary tracking-tighter mb-4"><Greeting /></h1>
          <p className="text-lg text-text-secondary font-serif italic tracking-wide">{systemStatus}</p>
        </div>
        {projects.length > 0 && (
          <Link href="/projects/new" className="btn-primary">
            <Plus size={16} />
            Create Project
          </Link>
        )}
      </div>

      {/* The Canvas (Projects as Minimalist Blocks) */}
      <div className="w-full max-w-4xl">
        {projects.length === 0 ? (
          <div className="flex flex-col items-center justify-center text-center opacity-80 mt-12">
            <p className="text-2xl font-display text-text-primary tracking-tight mb-4">No Projects Found</p>
            <p className="text-sm text-text-secondary mb-8 max-w-sm">Deploy your first application to get started.</p>
            <Link href="/projects/new" className="btn-primary">
              <Plus size={16} />
              Create Project
            </Link>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
            {projects.map((p) => (
              <Link 
                href={`/projects/${p.id}`} 
                key={p.id}
                className="group relative flex flex-col items-center justify-center text-center py-12 px-8 border border-transparent hover:border-canvas-border focus-visible:border-canvas-border transition-all duration-[500ms] ease-[cubic-bezier(0.23,1,0.32,1)] hover:-translate-y-2"
              >
                {/* Aura Glow on Hover */}
                <div className="absolute inset-0 opacity-0 group-hover:opacity-100 bg-brand/5 blur-2xl transition-opacity duration-700 -z-10 rounded-full" />
                
                <h2 className="text-3xl font-display font-bold text-text-primary tracking-tight mb-3 group-hover:text-brand transition-colors">{p.name}</h2>
                <div className="flex items-center gap-3">
                  <StatusBadge status={projectHeadline(p)} size="sm" />
                  <span className="text-[10px] font-mono text-text-secondary uppercase tracking-widest">{p.namespace}</span>
                </div>
                {/* Where it deploys from and when it last did, so a project
                    can be told apart without opening it. */}
                <p className="mt-4 flex items-center gap-2 text-xs text-text-secondary font-mono">
                  {p.repo_url && <span className="truncate max-w-[16rem]">{repoName(p.repo_url)}{p.branch ? `@${p.branch}` : ""}</span>}
                  {p.repo_url && <span aria-hidden>·</span>}
                  {p.latest_deployment_at
                    ? <span className="whitespace-nowrap">deployed <LocalTime iso={p.latest_deployment_at} /></span>
                    : <span>no deploys yet</span>}
                </p>
                <ArrowUpRight size={16} aria-hidden className="absolute top-4 right-4 text-text-secondary opacity-0 group-hover:opacity-100 transition-opacity" />
              </Link>
            ))}
          </div>
        )}
        {hasMore && (
          <p className="mt-12 text-center text-sm text-text-secondary">
            Showing your {PROJECTS_PAGE_SIZE} newest projects.{" "}
            <Link href="/projects" className="text-brand hover:underline">See all projects</Link>
          </p>
        )}

        {projects.length > 0 && activity.length > 0 && (
          <section className="mt-20">
            <h2 className="text-xs font-bold uppercase tracking-widest text-text-secondary mb-4">Recent activity</h2>
            <ul className="divide-y divide-canvas-border border-y border-canvas-border">
              {activity.map((e) => (
                <li key={e.id} className="py-3 flex items-baseline justify-between gap-4 text-sm">
                  <span className="min-w-0 truncate">
                    <Link href={`/projects/${e.project_id}`} className="font-mono text-xs text-brand hover:underline mr-2">
                      {e.project_name ?? "project"}
                    </Link>
                    <span className="font-medium text-text-primary">{auditActor(e, me?.user_id)}</span>{" "}
                    <span className="text-text-secondary">{describeAudit(e)}</span>
                  </span>
                  <span className="text-xs text-text-secondary whitespace-nowrap"><LocalTime iso={e.timestamp} /></span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </div>
  );
}

// "https://github.com/acme/shop.git" -> "acme/shop"
function repoName(url: string): string {
  return url.replace(/^https?:\/\/(www\.)?github\.com\//, "").replace(/\.git$/, "");
}
