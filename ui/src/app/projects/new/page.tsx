"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { ArrowLeft, Loader2, FolderGit2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";

export default function NewProjectPage() {
  const router = useRouter();
  const [name, setName]           = useState("");
  const [namespace, setNamespace] = useState("");
  const [error, setError]         = useState("");
  const [loading, setLoading]     = useState(false);

  const [suffix] = useState(() => "-" + Math.random().toString(36).substring(2, 6));

  function handleNameChange(v: string) {
    setName(v);
    const base = v.toLowerCase()
       .replace(/[^a-z0-9-]/g, "-")
       .replace(/-+/g, "-")
       .replace(/^-|-$/g, "")
       .slice(0, 58); // Leave room for 5 char suffix
    setNamespace(base ? base + suffix : "");
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const proj = await api.projects.create({ name, namespace });
      toast.success("Project created successfully");
      router.push(`/projects/${proj.id}`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create project");
      setLoading(false);
    }
  }

  return (
    <div className="max-w-xl animate-fade-in">
      <Link href="/projects" className="inline-flex items-center gap-1.5 text-sm text-text-secondary hover:text-text-primary mb-6 group">
        <ArrowLeft size={14} className="group-hover:-translate-x-0.5 transition-transform" />
        Projects
      </Link>

      <div className="flex items-center gap-3 mb-6">
        <div className="w-10 h-10 rounded-xl bg-brand/10 border border-brand/20 flex items-center justify-center">
          <FolderGit2 size={20} className="text-brand" />
        </div>
        <div>
          <h1 className="text-xl font-semibold text-text-primary tracking-tight">New project</h1>
          <p className="text-sm text-text-secondary">Each project gets its own isolated Kubernetes namespace.</p>
        </div>
      </div>

      <div className="card p-6">
        {error && (
          <div className="flex items-start gap-2.5 bg-red-500/10 border border-red-500/20 text-red-600 dark:text-red-400 text-sm px-4 py-3 rounded-lg mb-5">
            <span className="mt-0.5 text-red-500">⚠</span>
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-5">
          <div>
            <label htmlFor="project-name" className="block text-sm font-medium text-text-primary mb-1.5">
              Project name
            </label>
            <input
              id="project-name"
              className="input"
              type="text"
              value={name}
              onChange={e => handleNameChange(e.target.value)}
              placeholder="e.g. Authentication Service"
              required
              autoFocus
            />
          </div>

          <div>
            <label htmlFor="project-namespace" className="block text-sm font-medium text-text-primary mb-1.5">
              Namespace
            </label>
            <div className="relative">
              <input
                id="project-namespace"
                className="input font-mono pr-28"
                type="text"
                value={namespace}
                onChange={e => setNamespace(e.target.value)}
                placeholder="auth-service"
                required
              />
              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-[11px] text-text-muted pointer-events-none bg-canvas-raised border border-canvas-border px-2 py-0.5 rounded-md">
                auto-generated
              </span>
            </div>
            <p className="text-xs text-text-muted mt-1.5">
              Lowercase letters, numbers, and hyphens only. 3–63 characters.
            </p>
          </div>

          {/* Preview pill */}
          <div className={`transition-all duration-500 ease-out overflow-hidden ${namespace ? "max-h-20 opacity-100" : "max-h-0 opacity-0"}`}>
            <div className="flex items-center gap-3 px-4 py-3 bg-canvas-raised/50 rounded-lg border border-canvas-border">
              <div className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
              <span className="text-sm text-text-secondary">Namespace</span>
              <code className="font-mono text-brand font-medium text-sm bg-brand/10 px-2 py-0.5 rounded-md">{namespace}</code>
            </div>
          </div>

          <div className="flex items-center gap-3 pt-5 border-t border-canvas-border">
            <button type="submit" disabled={loading || !name || !namespace} className="btn-primary">
              {loading ? <Loader2 size={16} className="animate-spin" /> : null}
              {loading ? "Creating..." : "Create project"}
            </button>
            <Link href="/projects" className="btn-secondary">Cancel</Link>
          </div>
        </form>
      </div>
    </div>
  );
}
