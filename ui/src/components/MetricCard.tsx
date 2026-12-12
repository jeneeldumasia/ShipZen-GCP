import { cn } from "@/lib/cn";
import type { LucideIcon } from "lucide-react";

export function MetricCard({
  label,
  value,
  icon: Icon,
  color = "default",
  trend,
}: {
  label: string;
  value: number | string;
  icon?: LucideIcon;
  color?: "default" | "green" | "blue" | "red" | "amber";
  trend?: string;
}) {
  const colors = {
    default: { icon: "text-text-secondary bg-canvas-raised", value: "text-text-primary" },
    green:   { icon: "text-emerald-600 dark:text-emerald-400 bg-emerald-500/10", value: "text-text-primary" },
    blue:    { icon: "text-blue-600 dark:text-blue-400 bg-blue-500/10",          value: "text-text-primary" },
    red:     { icon: "text-red-600 dark:text-red-400 bg-red-500/10",             value: "text-text-primary" },
    amber:   { icon: "text-amber-600 dark:text-amber-400 bg-amber-500/10",       value: "text-text-primary" },
  };

  const c = colors[color];

  return (
    <div className="metric-tile">
      <div className="flex items-center justify-between">
        <p className="text-sm font-medium text-text-secondary">{label}</p>
        {Icon && (
          <div className={cn("w-8 h-8 rounded-lg flex items-center justify-center", c.icon)}>
            <Icon size={15} />
          </div>
        )}
      </div>
      <p className={cn("text-3xl font-semibold tracking-tight tabular-nums mt-2", c.value)}>{value}</p>
      {trend && <p className="text-xs text-text-muted mt-0.5">{trend}</p>}
    </div>
  );
}
