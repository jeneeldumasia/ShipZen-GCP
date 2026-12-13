import { PageHeader } from "@/components/PageHeader";
import { MetricCard } from "@/components/MetricCard";
import { Activity, Server, Users, Box, Network, Fingerprint } from "lucide-react";
import { PlatformControls } from "./PlatformControls";
import { SessionCost } from "./SessionCost";
import Link from "next/link";
import { api } from "@/lib/api";
import { LocalTime } from "@/components/LocalTime";

export const metadata = { title: "Admin" };

export const dynamic = "force-dynamic";

export default async function AdminDashboardPage() {
  const [summary, auditLogs, metrics, platformStatus] = await Promise.all([
    // Real totals: the deployment and project lists are capped pages.
    api.admin.summary().catch(() => null),
    api.admin.auditLogs().catch(() => []),
    // No made-up numbers when the API can't answer: show "Unavailable" instead.
    api.admin.metrics().catch(() => null),
    api.platform.status().catch(() => ({ announcement: null, deploys_paused: false, pause_reason: null })),
  ]);

  const m = metrics ?? {
    nodes: { total: 0, active: 0, cpu_usage_pct: 0 },
    db: { storage_pct: 0, text: "Unavailable" },
    redis: { hit_rate_pct: 0 },
    argocd: { status: "Unknown" },
  };
  const na = (v: string) => (metrics ? v : "—");
  // Healthy only when every check actually came back good.
  const health = !metrics ? "Unknown"
    : m.nodes.total > 0 && m.nodes.active === m.nodes.total && m.argocd.status === "Synced" ? "Healthy" : "Degraded";
  const healthStyle = health === "Healthy"
    ? "bg-emerald-500/10 text-emerald-500 border-emerald-500/20"
    : health === "Degraded" ? "bg-amber-500/10 text-amber-500 border-amber-500/20"
    : "bg-slate-500/10 text-text-secondary border-canvas-border";
  const dot = health === "Healthy" ? "bg-emerald-500 animate-pulse" : health === "Degraded" ? "bg-amber-500" : "bg-slate-400";

  return (
    <div className="pb-12">
      <PageHeader 
        title="Admin Dashboard" 
        description="Global system administration and platform operations."
      />
      
      {/* Metrics Row */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6 mb-10 animate-fade-in" style={{ animationDuration: '0.3s' }}>
        <MetricCard label="Deployments" value={summary ? summary.deployments : "—"} icon={Box} color="blue"
          trend={summary ? `${summary.running} running • ${summary.projects} projects` : "Unavailable"} />
        <MetricCard label="Active Nodes" value={na(`${m.nodes.active} / ${m.nodes.total}`)} icon={Server} color={m.nodes.active === m.nodes.total ? "green" : "amber"} trend="Cluster Capacity" />
        <MetricCard label="Platform Users" value={summary ? summary.users : "—"} icon={Users} color="default" trend="Signed up" />
        <MetricCard label="System Load" value={na(`${m.nodes.cpu_usage_pct}%`)} icon={Activity} color={m.nodes.cpu_usage_pct > 80 ? "red" : "amber"} trend="Avg CPU Usage" />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-8">
        
        {/* Left Column: System Status & Infrastructure */}
        <div className="xl:col-span-2 space-y-8">
          
          <div className="card p-6 animate-fade-in" style={{ animationDuration: '0.4s' }}>
            <div className="flex items-center justify-between mb-6 border-b border-canvas-border pb-4">
              <h2 className="text-lg font-bold text-text-primary flex items-center gap-2">
                <Network size={18} className="text-brand" />
                Cluster Infrastructure
              </h2>
              <span className={`px-3 py-1 rounded-full text-xs font-mono border flex items-center gap-1 ${healthStyle}`}>
                <div className={`w-1.5 h-1.5 rounded-full ${dot}`} />
                {health}
              </span>
            </div>
            
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              <div className="space-y-4 border border-canvas-border rounded-xl p-4 bg-canvas-bg/50">
                <div className="flex flex-wrap justify-between items-center gap-x-3 gap-y-1">
                  <span className="text-sm font-medium text-text-secondary">ArgoCD Sync</span>
                  <span className={`text-xs font-mono ${m.argocd.status === 'Synced' ? 'text-emerald-500' : 'text-amber-500'}`}>{m.argocd.status}</span>
                </div>
                <div className="w-full bg-canvas-border h-1.5 rounded-full overflow-hidden">
                  <div className={`${m.argocd.status === 'Synced' ? 'bg-emerald-500' : 'bg-amber-500'} h-full w-full`} />
                </div>
              </div>
              
              <div className="space-y-4 border border-canvas-border rounded-xl p-4 bg-canvas-bg/50">
                <div className="flex flex-wrap justify-between items-center gap-x-3 gap-y-1">
                  <span className="text-sm font-medium text-text-secondary">Database Storage</span>
                  <span className="text-xs font-mono text-text-primary whitespace-nowrap">{m.db.text}</span>
                </div>
                <div className="w-full bg-canvas-border h-1.5 rounded-full overflow-hidden">
                  <div className="bg-brand h-full" style={{ width: `${m.db.storage_pct}%` }} />
                </div>
              </div>
              
              <div className="space-y-4 border border-canvas-border rounded-xl p-4 bg-canvas-bg/50">
                <div className="flex flex-wrap justify-between items-center gap-x-3 gap-y-1">
                  <span className="text-sm font-medium text-text-secondary">Redis Cache</span>
                  <span className="text-xs font-mono text-text-primary whitespace-nowrap">{na(`Hit Rate ${m.redis.hit_rate_pct}%`)}</span>
                </div>
                <div className="w-full bg-canvas-border h-1.5 rounded-full overflow-hidden">
                  <div className="bg-blue-500 h-full" style={{ width: `${m.redis.hit_rate_pct}%` }} />
                </div>
              </div>

              <div className="space-y-4 border border-canvas-border rounded-xl p-4 bg-canvas-bg/50">
                <div className="flex flex-wrap justify-between items-center gap-x-3 gap-y-1">
                  <span className="text-sm font-medium text-text-secondary">Worker Nodes (CPU)</span>
                  <span className={`text-xs font-mono ${m.nodes.cpu_usage_pct > 80 ? 'text-red-500' : 'text-amber-500'}`}>{na(`${m.nodes.cpu_usage_pct}%`)}</span>
                </div>
                <div className="w-full bg-canvas-border h-1.5 rounded-full overflow-hidden">
                  <div className={`${m.nodes.cpu_usage_pct > 80 ? 'bg-red-500' : 'bg-amber-500'} h-full`} style={{ width: `${m.nodes.cpu_usage_pct}%` }} />
                </div>
              </div>
            </div>
          </div>

          <SessionCost />

          <PlatformControls initial={platformStatus} />
        </div>

        {/* Right Column: Audit Logs / Security */}
        <div className="space-y-8">
          <div className="card p-6 h-full animate-fade-in" style={{ animationDuration: '0.6s' }}>
            <h2 className="text-lg font-bold text-text-primary mb-6 flex items-center gap-2">
              <Fingerprint size={18} className="text-brand" />
              Security & Audit
            </h2>
            
            <div className="space-y-4">
              {auditLogs.length > 0 ? auditLogs.slice(0, 5).map((log, i) => (
                <div key={log.id || i} className="flex items-start gap-3 p-3 rounded-lg border border-canvas-border/50 bg-black/5 dark:bg-white/5">
                  <div className={`w-2 h-2 rounded-full mt-1.5 shrink-0 ${
                    log.action.includes('DELETE') ? 'bg-amber-500' :
                    log.action.includes('FAIL') ? 'bg-red-500' : 
                    log.action.includes('DEPLOY') ? 'bg-blue-500' : 'bg-emerald-500'
                  }`} />
                  <div>
                    <p className="text-sm font-medium text-text-primary capitalize">{log.action.toLowerCase().replace(/_/g, ' ')}</p>
                    <p className="text-xs text-text-secondary mt-0.5">by {log.user_id.split('-')[0]} • <LocalTime iso={log.timestamp} /></p>
                  </div>
                </div>
              )) : (
                <p className="text-sm text-text-secondary text-center py-4">No recent activity.</p>
              )}
            </div>
            
            <Link href="/admin/audit" className="block text-center w-full mt-6 py-2 text-xs font-medium text-text-secondary hover:text-text-primary border border-canvas-border rounded-lg transition-colors">
              View Full Audit Log
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}
