import Link from "next/link";
import { Server } from "lucide-react";
import { api, deploymentCursor, ADMIN_DEPLOYMENTS_PAGE_SIZE } from "@/lib/api";
import { StatusBadge } from "@/components/StatusBadge";

export const metadata = { title: "All deployments" };

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export default async function AdminDeploymentsPage({
  searchParams,
}: {
  searchParams: Promise<{ before?: string | string[] }>;
}) {
  const raw = (await searchParams).before;
  const before = Array.isArray(raw) ? raw[0] : raw;
  // The admin layout has already checked the session and that this user is an admin.
  const deployments = await api.admin.deployments(before);

  const last = deployments[deployments.length - 1];
  const olderHref = deployments.length === ADMIN_DEPLOYMENTS_PAGE_SIZE && last
    ? `/admin/deployments?before=${encodeURIComponent(deploymentCursor(last))}`
    : null;

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3 mb-8">
        <div className="p-3 bg-brand/10 rounded-xl">
          <Server className="w-6 h-6 text-brand" />
        </div>
        <div>
          <h1 className="text-3xl font-bold text-text-primary tracking-tight">Global Deployments</h1>
          <p className="text-text-secondary mt-1">Every deployment on the platform, most recently changed first.</p>
        </div>
      </div>

      <div className="rounded-xl border border-canvas-border overflow-hidden">
        <table className="w-full text-left text-sm text-text-secondary">
          <thead className="bg-canvas-border/20 text-xs uppercase font-semibold text-text-secondary">
            <tr>
              <th className="px-6 py-4">Repo / ID</th>
              <th className="px-6 py-4">Project</th>
              <th className="px-6 py-4">Owner</th>
              <th className="px-6 py-4">State</th>
              <th className="px-6 py-4">Updated</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-canvas-border">
            {deployments.map((d) => (
              <tr key={d.deployment_id} className="hover:bg-canvas-border/10 transition-colors">
                <td className="px-6 py-4">
                  <div className="font-medium text-text-primary truncate max-w-[200px]" title={d.repo_url}>
                    {d.repo_url.replace("https://github.com/", "")}
                  </div>
                  <Link
                    href={`/projects/${d.project_id}/deployments/${d.deployment_id}`}
                    className="font-mono text-[10px] text-brand hover:text-brand-hover mt-1 inline-block"
                  >
                    {d.deployment_id.substring(0, 8)}…
                  </Link>
                </td>
                <td className="px-6 py-4">
                  <Link href={`/projects/${d.project_id}`} className="text-text-primary hover:text-brand">
                    {d.project_name}
                  </Link>
                  <div className="font-mono text-xs text-text-secondary">{d.project_namespace}</div>
                </td>
                <td className="px-6 py-4 font-mono text-xs text-brand">{d.owner_email || "Unknown"}</td>
                <td className="px-6 py-4">
                  <StatusBadge status={d.state} />
                  {d.state === "Failed" && d.last_error && (
                    <div className="text-xs text-red-500 mt-1 truncate max-w-[200px]" title={d.last_error}>
                      {d.last_error}
                    </div>
                  )}
                </td>
                <td className="px-6 py-4 text-xs whitespace-nowrap">
                  <time dateTime={d.updated_at}>{when(d.updated_at)}</time>
                </td>
              </tr>
            ))}
            {deployments.length === 0 && (
              <tr>
                <td colSpan={5} className="px-6 py-8 text-center text-text-secondary">
                  {before ? "No older deployments." : "No deployments yet."}
                </td>
              </tr>
            )}
          </tbody>
        </table>

        {(before || olderHref) && (
          <div className="flex items-center justify-between px-6 py-3 border-t border-canvas-border text-xs">
            {before ? (
              <Link href="/admin/deployments" className="text-brand hover:text-brand-hover">← Newest deployments</Link>
            ) : <span />}
            {olderHref && (
              <Link href={olderHref} className="text-brand hover:text-brand-hover">Older deployments →</Link>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
