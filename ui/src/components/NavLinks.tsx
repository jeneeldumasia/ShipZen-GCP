"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LayoutDashboard, Settings, FolderGit2, Plus } from "lucide-react";

export function NavLinks({ isAdmin }: { isAdmin?: boolean }) {
  const pathname = usePathname();

  return (
    <>
      <NavPill href="/dashboard" icon={<LayoutDashboard size={15} />} label="Dashboard" active={pathname === "/" || pathname === "/dashboard"} />
      <NavPill href="/projects" icon={<FolderGit2 size={15} />} label="Projects" active={pathname.startsWith("/projects") && pathname !== "/projects/new"} />
      {isAdmin && <NavPill href="/admin" icon={<Settings size={15} />} label="Admin" active={pathname.startsWith("/admin")} />}
      
      <div className="w-px h-4 bg-canvas-border mx-1 hidden sm:block" />
      <NavPill href="/projects/new" icon={<Plus size={15} />} label="New Project" active={pathname === "/projects/new"} />
    </>
  );
}

function NavPill({ href, icon, label, active }: { href: string; icon: React.ReactNode; label: string; active?: boolean }) {
  return (
    <Link
      href={href}
      className={`group flex items-center gap-2 px-3 py-1.5 rounded-full transition-all ${
        active 
          ? "bg-brand-light text-text-primary shadow-sm" 
          : "text-text-secondary hover:text-text-primary hover:bg-sidebar-hover"
      }`}
      title={label}
    >
      {icon}
      <span className="hidden sm:inline text-xs font-medium whitespace-nowrap">{label}</span>
    </Link>
  );
}
