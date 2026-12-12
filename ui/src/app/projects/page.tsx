import Link from "next/link";
import { Plus, FolderGit2, Clock, GitBranch, Rocket } from "lucide-react";
import { api, pageNumber, projectHeadline, Project, PROJECTS_PAGE_SIZE } from "@/lib/api";
import { StatusBadge } from "@/components/StatusBadge";
import { EmptyState } from "@/components/EmptyState";
import { PageHeader } from "@/components/PageHeader";
import { LocalTime } from "@/components/LocalTime";
import { PageLinks } from "@/components/PageLinks";
import { ProjectAvatar } from "@/components/ProjectAvatar";

export const dynamic = "force-dynamic";
export const metadata = { title: "Projects" };

export default async function ProjectsPage({ searchParams }: { searchParams: Promise<{ page?: string }> }) {
  const page = pageNumber((await searchParams).page);
  // No catch: if the API can't be reached, the error page (with Try again)
  // shows instead of "no projects", which read as if they had been deleted.
  const fetched: Project[] = await api.projects.list((page - 1) * PROJECTS_PAGE_SIZE, PROJECTS_PAGE_SIZE + 1);
  // One more than a page tells whether an older page exists: with exactly 50
  // projects, "Older" used to lead to an empty page.
  const hasMore = fetched.length > PROJECTS_PAGE_SIZE;
  const projects = fetched.slice(0, PROJECTS_PAGE_SIZE);
  const pager = <PageLinks basePath="/projects" page={page} hasMore={hasMore} noun="projects" />;

  return (
    <div>
      <PageHeader
        title="Projects"
        description="Your applications and where each one stands."
        actions={
          <Link href="/projects/new" className="btn-primary">
            <Plus size={15} />
            New project
          </Link>
        }
      />

      {projects.length === 0 && page > 1 ? (
        <div className="card p-6 text-sm text-text-secondary">
          No more projects. {pager}
        </div>
      ) : projects.length === 0 ? (
        <EmptyState
          icon={FolderGit2}
          title="No projects yet"
          description="Create your first project to start deploying applications."
          action={
            <Link href="/projects/new" className="btn-primary">
              <Plus size={15} /> New project
            </Link>
          }
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {projects.map((p) => {
            const repo = p.github_repo_full_name ?? p.repo_url?.replace(/^https?:\/\/(www\.)?github\.com\//, "");
            return (
              <Link key={p.id} href={`/projects/${p.id}`} className="group card p-5 flex flex-col hover:border-brand/40 hover:shadow-card-hover transition-[border-color,box-shadow]">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <ProjectAvatar name={p.name} />
                    <div className="min-w-0">
                      <h3 className="truncate font-semibold text-text-primary group-hover:text-brand transition-colors">{p.name}</h3>
                      <p className="truncate font-mono text-xs text-text-muted mt-0.5">{p.namespace}</p>
                    </div>
                  </div>
                  <StatusBadge status={projectHeadline(p)} />
                </div>

                <div className="mt-5 space-y-2 text-xs text-text-secondary">
                  {repo && (
                    <p className="flex items-center gap-2 truncate">
                      <GitBranch size={13} className="shrink-0 text-text-muted" />
                      <span className="truncate">{repo}</span>
                      {p.branch && <span className="rounded bg-canvas-raised px-1.5 py-0.5 font-mono text-[11px]">{p.branch}</span>}
                    </p>
                  )}
                  <p className="flex items-center gap-2">
                    <Rocket size={13} className="shrink-0 text-text-muted" />
                    {p.deployments_count ?? 0} deployment{p.deployments_count === 1 ? "" : "s"}
                  </p>
                </div>

                <div className="mt-auto pt-4">
                  <div className="mt-4 pt-3 border-t border-canvas-border flex items-center gap-1.5 text-xs text-text-muted">
                    <Clock size={12} />
                    {p.latest_deployment_at
                      ? <>Last deploy <LocalTime iso={p.latest_deployment_at} style="date" /></>
                      : <>Created <LocalTime iso={p.created_at} style="date" /></>}
                  </div>
                </div>
              </Link>
            );
          })}
        </div>
      )}
      {projects.length > 0 && pager}
    </div>
  );
}
