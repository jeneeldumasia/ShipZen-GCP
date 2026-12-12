import Link from "next/link";
import { Plus, FolderGit2, Clock } from "lucide-react";
import { api, pageNumber, projectHeadline, Project, PROJECTS_PAGE_SIZE } from "@/lib/api";
import { StatusBadge } from "@/components/StatusBadge";
import { EmptyState } from "@/components/EmptyState";
import { PageHeader } from "@/components/PageHeader";
import { LocalTime } from "@/components/LocalTime";
import { PageLinks } from "@/components/PageLinks";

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
        description="Manage your applications and deployments"
        actions={
          <Link href="/projects/new" className="btn-primary">
            <Plus size={15} />
            New Project
          </Link>
        }
      />

      {projects.length === 0 && page > 1 ? (
        <div className="card p-6 mt-6 text-sm text-text-secondary">
          No more projects. {pager}
        </div>
      ) : projects.length === 0 ? (
        <div className="card overflow-hidden mt-6">
          <EmptyState
            icon={FolderGit2}
            title="No projects yet"
            description="Create your first project to start deploying applications."
            action={
              <Link href="/projects/new" className="btn-primary">
                <Plus size={15} /> New Project
              </Link>
            }
          />
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
          {projects.map((p) => (
            <Link key={p.id} href={`/projects/${p.id}`} className="block group">
              <div className="card p-5 h-full hover:border-brand/40 transition-colors">
                <div className="flex items-start justify-between mb-4">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-brand/10 flex items-center justify-center flex-shrink-0 group-hover:bg-brand/15 transition-colors">
                      <FolderGit2 size={20} className="text-brand" />
                    </div>
                    <div>
                      <h3 className="font-semibold text-text-primary group-hover:text-brand transition-colors">{p.name}</h3>
                      <p className="text-xs text-text-secondary mt-0.5">{p.namespace}</p>
                    </div>
                  </div>
                  <StatusBadge status={projectHeadline(p)} />
                </div>
                
                <div className="mt-6 pt-4 border-t border-slate-100 flex items-center justify-between text-xs text-text-secondary">
                  <div className="flex items-center gap-1.5">
                    <Clock size={13} className="text-text-secondary" />
                    <span>
                      {p.latest_deployment_at
                        ? <>Last deploy <LocalTime iso={p.latest_deployment_at} style="date" /></>
                        : <>Created <LocalTime iso={p.created_at} style="date" /></>}
                    </span>
                  </div>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}
      {projects.length > 0 && pager}
    </div>
  );
}
