"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ADMIN } from "@/components/NavLinks";
import { cn } from "@/lib/cn";

/** Admin pages as tabs. On large screens the main sidebar lists them instead. */
export function AdminSidebar() {
  const pathname = usePathname();
  return (
    <div className="lg:hidden -mx-1 mb-6 overflow-x-auto">
      <div className="flex gap-1 px-1 border-b border-canvas-border">
        {ADMIN.map((item) => {
          const active = item.active(pathname);
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "flex items-center gap-2 whitespace-nowrap px-3 py-2.5 text-sm font-medium border-b-2 -mb-px transition-colors",
                active ? "border-brand text-text-primary" : "border-transparent text-text-secondary hover:text-text-primary",
              )}
            >
              {item.icon}
              {item.label}
            </Link>
          );
        })}
      </div>
    </div>
  );
}
