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
  // Only the number carries colour; the label and icon stay quiet, like the
  // dashboard's mono labels. (Tinted icon tiles read as a stock admin kit.)
  const colors = {
    default: "text-text-primary",
    green:   "text-emerald-600 dark:text-emerald-400",
    blue:    "text-blue-600 dark:text-blue-400",
    red:     "text-red-600 dark:text-red-400",
    amber:   "text-amber-600 dark:text-amber-400",
  };

  const c = colors[color];

  return (
    <div className="metric-tile">
      <div className="flex items-center justify-between">
        <p className="text-[10px] font-mono font-medium text-text-secondary uppercase tracking-widest">{label}</p>
        {Icon && <Icon size={14} className="text-text-secondary" aria-hidden />}
      </div>
      <p className={cn("text-5xl font-display font-bold tracking-tighter tabular-nums mt-2", c)}>{value}</p>
      {trend && <p className="text-xs text-text-secondary mt-1">{trend}</p>}
    </div>
  );
}
