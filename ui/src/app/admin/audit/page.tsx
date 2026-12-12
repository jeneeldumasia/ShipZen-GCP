import { auth } from "@/auth";
import { redirect } from "next/navigation";
import { Zap, Clock } from "lucide-react";
import Link from "next/link";
import { api, auditActor, describeAudit, type AuditLog } from "@/lib/api";
import { LocalTime } from "@/components/LocalTime";

export const metadata = { title: "Audit log" };

/** What an entry was about, in words: the project, the user, or the platform. */
function subject(log: AuditLog) {
  if (log.project_id) {
    return (
      <Link href={`/projects/${log.project_id}`} className="text-brand hover:underline">
        {log.project_name ?? log.project_id.slice(0, 8)}
      </Link>
    );
  }
  if (log.resource_type === "user") return <span className="text-text-primary">{log.target_email ?? "a user"}</span>;
  if (log.resource_type === "invitation") return <span>invitations</span>;
  return <span>platform</span>;
}

export default async function AdminAuditPage() {
  const session = await auth();
  if (!(session as { accessToken?: string })?.accessToken) redirect("/login");

  const logs = await api.admin.auditLogs();

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3 mb-8">
        <div className="p-3 bg-brand/20 rounded-xl shadow-glow">
          <Zap className="w-6 h-6 text-brand" />
        </div>
        <div>
          <h1 className="text-3xl font-bold text-text-primary tracking-tight">Global Audit Logs</h1>
          <p className="text-text-secondary mt-1">Platform-wide security and action timeline.</p>
        </div>
      </div>

      <div className="rounded-xl border border-canvas-border bg-canvas-bg/40 overflow-x-auto backdrop-blur-xl shadow-2xl">
        <table className="w-full text-left text-sm text-text-secondary">
          <thead className="bg-canvas-raised/60 text-xs font-medium text-text-secondary border-b border-canvas-border">
            <tr>
              <th className="px-6 py-4">When</th>
              <th className="px-6 py-4">Who</th>
              <th className="px-6 py-4">What</th>
              <th className="px-6 py-4">Where</th>
              <th className="px-6 py-4">Details</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-canvas-border">
            {logs.map((log) => (
              <tr key={log.id} className="hover:bg-canvas-border/50 transition-colors">
                <td className="px-6 py-4 whitespace-nowrap">
                  <div className="flex items-center gap-2 text-xs">
                    <Clock size={12} className="text-text-secondary" />
                    <LocalTime iso={log.timestamp} />
                  </div>
                </td>
                <td className="px-6 py-4 text-xs text-text-primary" title={log.user_id}>{auditActor(log)}</td>
                <td className="px-6 py-4 text-text-primary" title={log.action}>{describeAudit(log)}</td>
                <td className="px-6 py-4 text-xs">{subject(log)}</td>
                <td className="px-6 py-4 font-mono text-xs max-w-xs truncate" title={JSON.stringify(log.details)}>
                  {JSON.stringify(log.details)}
                </td>
              </tr>
            ))}
            {logs.length === 0 && (
              <tr>
                <td colSpan={5} className="px-6 py-8 text-center">No audit logs found.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
