import { cn } from "@/lib/cn";

// A few fixed tints so each project keeps the same colour everywhere.
const TINTS = [
  "from-orange-500/90 to-amber-500/90",
  "from-sky-500/90 to-indigo-500/90",
  "from-emerald-500/90 to-teal-500/90",
  "from-fuchsia-500/90 to-pink-500/90",
  "from-violet-500/90 to-purple-500/90",
  "from-rose-500/90 to-orange-500/90",
];

function hash(s: string): number {
  // FNV-1a: spreads short names across the tints better than a plain *31 hash.
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619) >>> 0;
  return h;
}

/** A project's initials on a tile coloured from its name. */
export function ProjectAvatar({ name, size = "md", className }: { name: string; size?: "sm" | "md" | "lg"; className?: string }) {
  const words = name.split(/[-_\s.]+/).filter(Boolean);
  const initials = (words.length > 1 ? words[0][0] + words[1][0] : name.slice(0, 2)).toUpperCase();
  const dims = size === "sm" ? "w-8 h-8 text-[11px] rounded-lg" : size === "lg" ? "w-12 h-12 text-base rounded-xl" : "w-10 h-10 text-xs rounded-lg";
  return (
    <span
      aria-hidden
      className={cn(
        "inline-flex shrink-0 items-center justify-center bg-gradient-to-br font-semibold text-white ring-1 ring-inset ring-white/15",
        TINTS[hash(name) % TINTS.length],
        dims,
        className,
      )}
    >
      {initials}
    </span>
  );
}
