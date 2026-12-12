"use client";

import { useEffect, useState } from "react";
import { Webhook, ExternalLink, GitBranch } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";

/**
 * Push-to-deploy: which repository and branch deploy automatically through the
 * ShipZen GitHub App, and (for editors) a menu to change the branch.
 */
export function Webhooks({ projectId, repo, branch, writable }: {
  projectId: string;
  repo: string | null;      // owner/name, once the project has deployed from GitHub
  branch: string;
  writable: boolean;
}) {
  const appSlug = process.env.NEXT_PUBLIC_GITHUB_APP_SLUG || "shipzen-jeneeldumasia";
  const installUrl = `https://github.com/apps/${appSlug}/installations/new`;
  const [current, setCurrent] = useState(branch);
  const [branches, setBranches] = useState<string[] | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!repo || !writable) return;
    let cancelled = false;
    api.github.branches(`https://github.com/${repo}`)
      .then((d) => { if (!cancelled) setBranches(d.branches); })
      .catch(() => { if (!cancelled) setBranches([]); });
    return () => { cancelled = true; };
  }, [repo, writable]);

  async function choose(next: string) {
    if (next === current) return;
    setSaving(true);
    try {
      const res = await api.projects.setBranch(projectId, next);
      setCurrent(res.branch);
      toast.success(`Pushes to ${res.branch} now deploy automatically`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Couldn't change the branch");
    } finally {
      setSaving(false);
    }
  }

  // The current branch stays in the menu even if GitHub no longer lists it.
  const options = branches && (branches.includes(current) ? branches : [current, ...branches]);

  return (
    <div className="card overflow-hidden mt-6">
      <div className="px-6 py-4 border-b border-canvas-border flex items-center gap-2">
        <Webhook size={16} className="text-text-secondary" />
        <h2 className="text-sm font-semibold text-text-primary">GitHub Integration</h2>
      </div>

      <div className="p-6 space-y-4">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <p className="text-sm text-text-secondary">
            {repo ? (
              <>Pushes to <span className="font-mono text-text-primary">{current}</span> of{" "}
                <a href={`https://github.com/${repo}`} target="_blank" rel="noopener noreferrer"
                   className="font-mono text-text-primary hover:text-brand">{repo}</a>{" "}
                deploy automatically, once the ShipZen GitHub App is installed on it. Other branches are ignored.</>
            ) : (
              <>Deploy once from a GitHub repository, then pushes to the branch you deployed will deploy
                automatically through the ShipZen GitHub App.</>
            )}
          </p>
          <a
            href={installUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="btn-primary flex items-center gap-2 whitespace-nowrap"
          >
            Manage GitHub App
            <ExternalLink size={16} />
          </a>
        </div>
        {repo && writable && options && options.length > 0 && (
          <label className="flex items-center gap-2 text-sm text-text-secondary">
            <GitBranch size={14} />
            Auto-deploy branch
            <select value={current} disabled={saving} onChange={(e) => choose(e.target.value)}
                    className="input py-1 text-sm w-56 disabled:opacity-50">
              {options.map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
          </label>
        )}
      </div>
    </div>
  );
}
