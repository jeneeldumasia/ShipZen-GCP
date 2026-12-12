"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LayoutDashboard, Settings, FolderGit2, Plus, Search, Activity, ScrollText, Server, Users, MailPlus } from "lucide-react";
import { cn } from "@/lib/cn";

export type Item = { href: string; label: string; icon: React.ReactNode; active: (p: string) => boolean };

const MAIN: Item[] = [
  { href: "/dashboard", label: "Overview", icon: <LayoutDashboard size={16} />, active: (p) => p === "/" || p === "/dashboard" },
  { href: "/projects", label: "Projects", icon: <FolderGit2 size={16} />, active: (p) => p.startsWith("/projects") && p !== "/projects/new" },
  { href: "/observability", label: "Observability", icon: <Activity size={16} />, active: (p) => p.startsWith("/observability") },
];

// Admin pages. Shared with the admin area's own tab strip (small screens).
export const ADMIN: Item[] = [
  { href: "/admin", label: "System", icon: <Settings size={16} />, active: (p) => p === "/admin" },
  { href: "/admin/projects", label: "All projects", icon: <FolderGit2 size={16} />, active: (p) => p.startsWith("/admin/projects") },
  { href: "/admin/deployments", label: "All deployments", icon: <Server size={16} />, active: (p) => p.startsWith("/admin/deployments") },
  { href: "/admin/users", label: "Users", icon: <Users size={16} />, active: (p) => p.startsWith("/admin/users") },
  { href: "/admin/invitations", label: "Invitations", icon: <MailPlus size={16} />, active: (p) => p.startsWith("/admin/invitations") },
  { href: "/admin/audit", label: "Audit log", icon: <ScrollText size={16} />, active: (p) => p.startsWith("/admin/audit") },
];

export function NavLinks({ isAdmin, variant }: { isAdmin?: boolean; variant: "sidebar" | "topbar" }) {
  const pathname = usePathname();

  if (variant === "topbar") {
    const items = [...MAIN, ...(isAdmin ? [{ ...ADMIN[0], label: "Admin", active: (p: string) => p.startsWith("/admin") }] : [])];
    return (
      <>
        {items.map((it) => (
          <Link
            key={it.href}
            href={it.href}
            title={it.label}
            className={cn(
              "flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm whitespace-nowrap transition-colors",
              it.active(pathname) ? "bg-canvas-hover text-text-primary" : "text-text-secondary hover:text-text-primary hover:bg-canvas-hover",
            )}
          >
            {it.icon}
            <span className="hidden sm:inline">{it.label}</span>
          </Link>
        ))}
        <Link href="/projects/new" className="btn-primary !px-2.5 !py-1.5 ml-auto" title="New project">
          <Plus size={15} />
        </Link>
      </>
    );
  }

  return (
    <>
      <div className="space-y-1">
        <Link href="/projects/new" className="btn-primary w-full mb-3">
          <Plus size={15} /> New project
        </Link>
        {MAIN.map((it) => <SideLink key={it.href} item={it} active={it.active(pathname)} />)}
      </div>
      {isAdmin && (
        <div>
          <p className="section-title">Platform</p>
          <div className="space-y-1">
            {ADMIN.map((it) => <SideLink key={it.href} item={it} active={it.active(pathname)} />)}
          </div>
        </div>
      )}
    </>
  );
}

function SideLink({ item, active }: { item: Item; active: boolean }) {
  return (
    <Link href={item.href} className={cn("nav-item", active && "active")} aria-current={active ? "page" : undefined}>
      <span className={active ? "text-brand" : "text-text-muted"}>{item.icon}</span>
      {item.label}
    </Link>
  );
}

/** Opens the command palette (it listens for this event). */
export function SearchButton() {
  return (
    <button
      type="button"
      onClick={() => window.dispatchEvent(new Event("shipzen:open-palette"))}
      className="flex w-full items-center gap-2 rounded-lg border border-canvas-border bg-canvas-raised/60 px-3 py-2 text-sm text-text-muted hover:text-text-secondary hover:border-text-muted/40 transition-colors"
    >
      <Search size={14} />
      <span className="flex-1 text-left">Search</span>
      <span className="kbd">Ctrl K</span>
    </button>
  );
}
