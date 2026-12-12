import { cn } from "@/lib/cn";

type Status = string;

const CONFIG: Record<string, { dot: string; bg: string; text: string }> = {
  // Project
  Provisioning: { dot: "bg-amber-400 animate-pulse",   bg: "bg-amber-500/10 border-amber-500/25", text: "text-amber-700 dark:text-amber-400" },
  Ready:        { dot: "bg-emerald-400",                bg: "bg-emerald-500/10 border-emerald-500/25", text: "text-emerald-700 dark:text-emerald-400" },
  Terminating:  { dot: "bg-orange-400 animate-pulse",   bg: "bg-orange-500/10 border-orange-500/25", text: "text-orange-700 dark:text-orange-400" },
  // Failed (project or deployment) is under Deployment below.
  // Deployment
  Queued:       { dot: "bg-zinc-400",                  bg: "bg-zinc-500/10 border-zinc-500/20",  text: "text-text-secondary" },
  Building:     { dot: "bg-blue-400 animate-pulse",     bg: "bg-blue-500/10 border-blue-500/25",   text: "text-blue-700 dark:text-blue-400" },
  Deploying:    { dot: "bg-cyan-400 animate-pulse",     bg: "bg-cyan-500/10 border-cyan-500/25",   text: "text-cyan-700 dark:text-cyan-400" },
  Verifying:    { dot: "bg-violet-400 animate-pulse",   bg: "bg-violet-500/10 border-violet-500/25", text: "text-violet-700 dark:text-violet-400" },
  Running:      { dot: "bg-emerald-400",                bg: "bg-emerald-500/10 border-emerald-500/25", text: "text-emerald-700 dark:text-emerald-400" },
  Failed:       { dot: "bg-red-400",                    bg: "bg-red-500/10 border-red-500/25",    text: "text-red-700 dark:text-red-400" },
  Standby:      { dot: "bg-zinc-400",                  bg: "bg-zinc-500/10 border-zinc-500/20",  text: "text-text-secondary" },
  Superseded:   { dot: "bg-zinc-400",                  bg: "bg-zinc-500/10 border-zinc-500/20",  text: "text-text-secondary" },
  // Build
  Success:      { dot: "bg-emerald-400",                bg: "bg-emerald-500/10 border-emerald-500/25", text: "text-emerald-700 dark:text-emerald-400" },
  "In Progress":{ dot: "bg-blue-400 animate-pulse",     bg: "bg-blue-500/10 border-blue-500/25",   text: "text-blue-700 dark:text-blue-400" },
};

const FALLBACK = { dot: "bg-gray-400", bg: "bg-zinc-500/10 border-zinc-500/20", text: "text-text-secondary" };

export function StatusBadge({ status, size = "sm" }: { status: Status; size?: "sm" | "md" }) {
  const cfg = CONFIG[status] ?? FALLBACK;
  return (
    <span className={cn(
      "inline-flex items-center gap-1.5 border rounded-full font-medium whitespace-nowrap",
      size === "sm" ? "px-2 py-0.5 text-xs" : "px-2.5 py-1 text-sm",
      cfg.bg, cfg.text
    )}>
      <span className={cn("status-dot", cfg.dot)} />
      {status}
    </span>
  );
}
