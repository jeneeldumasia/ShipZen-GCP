"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Command } from "cmdk";
import { FolderGit2, Plus, Search, Terminal, X } from "lucide-react";
import { api, Project } from "@/lib/api";

export function CommandPalette() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(false);
  // Only admins see the Admin Console entry (the server blocks /admin anyway).
  const [isAdmin, setIsAdmin] = useState(false);

  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      // Cmd+K or Ctrl+K
      if (e.key === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setOpen((open) => !open);
      }
      
      // Global shortcut N: New Project
      if (e.key.toLowerCase() === "n" && !e.metaKey && !e.ctrlKey && e.target === document.body) {
        e.preventDefault();
        router.push("/projects/new");
      }
    };

    // The sidebar's Search button opens the palette with this event.
    const openPalette = () => setOpen(true);
    document.addEventListener("keydown", down);
    window.addEventListener("shipzen:open-palette", openPalette);
    return () => {
      document.removeEventListener("keydown", down);
      window.removeEventListener("shipzen:open-palette", openPalette);
    };
  }, [router]);

  useEffect(() => {
    if (open) {
      api.users.me().then(me => setIsAdmin(!!me.is_admin)).catch(() => setIsAdmin(false));
    }
    if (open && projects.length === 0) {
      setLoading(true);
      api.projects.list()
        .then(res => setProjects(res))
        .catch(() => {})
        .finally(() => setLoading(false));
    }
  }, [open, projects.length]);

  return (
    <>
      <Command.Dialog
        open={open}
        onOpenChange={setOpen}
        label="Global Command Menu"
        className="fixed inset-0 z-50 flex items-start justify-center pt-[15vh] bg-black/60 backdrop-blur-sm animate-in fade-in duration-200"
      >
        <div className="bg-canvas-card w-full max-w-xl mx-4 rounded-xl border border-canvas-border shadow-2xl overflow-hidden flex flex-col">
          <div className="flex items-center gap-3 px-4 border-b border-canvas-border">
            <Search size={16} className="text-text-muted shrink-0" />
            <Command.Input 
              placeholder="Search projects or run a command..." 
              className="w-full bg-transparent text-sm text-text-primary placeholder:text-text-muted py-4 focus:outline-none"
            />
            <button onClick={() => setOpen(false)} className="text-text-secondary hover:text-text-primary ml-2 transition-colors">
              <X size={16} />
            </button>
          </div>
          
          <Command.List className="max-h-[400px] overflow-y-auto py-2">
            <Command.Empty className="py-10 text-center text-sm text-text-secondary">
              {loading ? "Loading..." : "No results found."}
            </Command.Empty>

            <Command.Group heading="Actions" className="[&_[cmdk-group-heading]]:px-4 [&_[cmdk-group-heading]]:py-2 [&_[cmdk-group-heading]]:text-[11px] [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider [&_[cmdk-group-heading]]:text-text-muted">
              <Command.Item 
                onSelect={() => { setOpen(false); router.push("/projects/new"); }}
                className="flex items-center gap-3 mx-2 px-3 py-2.5 rounded-lg text-sm font-medium text-text-primary cursor-pointer aria-selected:bg-canvas-hover transition-colors group"
              >
                <Plus size={16} className="text-text-muted" /> New Project
                <span className="kbd ml-auto">N</span>
              </Command.Item>
              <Command.Item 
                onSelect={() => { setOpen(false); router.push("/"); }}
                className="flex items-center gap-3 mx-2 px-3 py-2.5 rounded-lg text-sm font-medium text-text-primary cursor-pointer aria-selected:bg-canvas-hover transition-colors"
              >
                <Terminal size={16} className="text-text-muted" /> Dashboard
              </Command.Item>
              {isAdmin && (
                <Command.Item
                  onSelect={() => { setOpen(false); router.push("/admin"); }}
                  className="flex items-center gap-3 mx-2 px-3 py-2.5 rounded-lg text-sm font-medium text-text-primary cursor-pointer aria-selected:bg-canvas-hover transition-colors"
                >
                  <Terminal size={16} className="text-text-muted" /> Admin Console
                </Command.Item>
              )}
            </Command.Group>

            {projects.length > 0 && (
              <Command.Group heading="Projects" className="mt-1 pt-1 border-t border-canvas-border [&_[cmdk-group-heading]]:px-4 [&_[cmdk-group-heading]]:py-2 [&_[cmdk-group-heading]]:text-[11px] [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider [&_[cmdk-group-heading]]:text-text-muted">
                {projects.map((p) => (
                  <Command.Item
                    key={p.id}
                    value={p.name}
                    onSelect={() => { setOpen(false); router.push(`/projects/${p.id}`); }}
                    className="flex items-center gap-3 mx-2 px-3 py-2.5 rounded-lg text-sm font-medium text-text-primary cursor-pointer aria-selected:bg-canvas-hover transition-colors"
                  >
                    <FolderGit2 size={16} className="text-text-muted" />
                    {p.name}
                    <span className="ml-auto font-mono text-xs text-text-muted">{p.namespace}</span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}
          </Command.List>
        </div>
      </Command.Dialog>
      
      {/* Global styling for cmdk provided by tailwind, but we need to hide the dialog wrapper visually if not needed, cmdk handles it */}
    </>
  );
}
