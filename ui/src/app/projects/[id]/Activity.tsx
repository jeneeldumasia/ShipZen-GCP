import Link from "next/link";
import { History } from "lucide-react";
import { api, auditActor, describeAudit, type AuditLog } from "@/lib/api";
import { LocalTime } from "@/components/LocalTime";

const ACTIVITY_SHOWN = 15;

/** Who changed what on the project: deploys, rollbacks, variables, settings. */
export async function Activity({ projectId }: { projectId: string }) {
  let entries: AuditLog[] | null = null;
  let me: string | undefined;
  try {
    const [list, user] = await Promise.all([
      api.audit.list(projectId, ACTIVITY_SHOWN),
      api.users.me().catch(() => null),  // without it, entries just show your email
    ]);
    entries = list;
    me = user?.user_id;
  } catch {
    // The rest of the page is still useful without it.
  }

  return (
    <div className="card overflow-hidden mt-6">
      <div className="px-6 py-4 border-b border-canvas-border flex items-center gap-2">
        <History size={16} className="text-text-secondary" />
        <h2 className="text-sm font-semibold text-text-primary">Activity</h2>
      </div>
      {entries === null ? (
        <p className="px-6 py-4 text-sm text-text-secondary">Activity couldn&apos;t load right now. Reload the page to try again.</p>
      ) : entries.length === 0 ? (
        <p className="px-6 py-4 text-sm text-text-secondary">Nothing has happened on this project yet.</p>
      ) : (
        <ul className="divide-y divide-canvas-border">
          {entries.map((e) => (
            <li key={e.id} className="px-6 py-3 flex items-baseline justify-between gap-4 text-sm">
              <span className="min-w-0 truncate">
                <span className="font-medium text-text-primary">{auditActor(e, me)}</span>{" "}
                <span className="text-text-secondary">{describeAudit(e)}</span>
                {e.resource_type === "deployment" && e.resource_id && (
                  <Link href={`/projects/${projectId}/deployments/${e.resource_id}`}
                        className="ml-2 font-mono text-xs text-brand hover:text-brand-hover">
                    {e.resource_id.slice(0, 8)}
                  </Link>
                )}
              </span>
              <span className="text-xs text-text-secondary whitespace-nowrap"><LocalTime iso={e.timestamp} /></span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
