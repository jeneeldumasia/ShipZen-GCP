"use client";

import { useState, useEffect, useCallback } from "react";
import { Lock, Plus, Trash2, RefreshCw, ClipboardPaste } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { parseDotenv } from "@/lib/dotenv";

export function EnvVars({ projectId }: { projectId: string }) {
  const [keys, setKeys] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [newKey, setNewKey] = useState("");
  const [newVal, setNewVal] = useState("");
  const [saving, setSaving] = useState(false);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  // Env changes reach pods when they start: offer to apply them right away.
  const [pending, setPending] = useState(false);
  const [applying, setApplying] = useState(false);
  // Paste a whole .env file instead of adding keys one by one.
  const [pasting, setPasting] = useState(false);
  const [pasted, setPasted] = useState("");
  const [importing, setImporting] = useState(false);
  const parsed = pasting && pasted.trim() ? parseDotenv(pasted) : null;
  const parsedKeys = parsed ? Object.keys(parsed.vars) : [];

  async function handleImport() {
    if (!parsed || parsedKeys.length === 0) return;
    setImporting(true);
    try {
      const res = await api.env.import(projectId, parsed.vars);
      const parts = [
        res.added.length ? `${res.added.length} added` : "",
        res.updated.length ? `${res.updated.length} updated` : "",
      ].filter(Boolean);
      toast.success(`Imported: ${parts.join(", ")}`);
      setPasted("");
      setPasting(false);
      await loadKeys();
      setPending(true);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not import the variables");
    } finally {
      setImporting(false);
    }
  }

  async function applyNow() {
    setApplying(true);
    try {
      await api.env.apply(projectId);
      setPending(false);
      toast.success("Restarting your app with the new values");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not apply the changes");
    } finally {
      setApplying(false);
    }
  }

  const loadKeys = useCallback(async () => {
    try {
      const res = await api.env.list(projectId);
      setKeys(res.keys || []);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    loadKeys();
  }, [loadKeys]);

  async function handleAdd(e: React.FormEvent) {
    e.preventDefault();
    if (!newKey || !newVal) return;
    setSaving(true);
    try {
      await api.env.put(projectId, newKey, newVal);
      setNewKey("");
      setNewVal("");
      await loadKeys();
      setPending(true);
      toast.success("Environment variable saved");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to save environment variable");
    } finally {
      setSaving(false);
    }
  }

  async function confirmDelete(key: string) {
    try {
      await api.env.delete(projectId, key);
      await loadKeys();
      setPending(true);
      toast.success("Environment variable deleted");
    } catch {
      toast.error("Failed to delete environment variable");
    } finally {
      setDeletingKey(null);
    }
  }

  return (
    <div className="card overflow-hidden mt-6">
      <div className="px-6 py-4 border-b border-canvas-border flex items-center gap-2">
        <Lock size={16} className="text-text-secondary" />
        <h2 className="text-sm font-semibold text-text-primary">Environment Variables</h2>
        <button
          type="button"
          onClick={() => setPasting(p => !p)}
          aria-expanded={pasting}
          className="ml-auto btn-secondary text-xs py-1 px-2.5 flex items-center gap-1.5"
        >
          <ClipboardPaste size={13} />
          {pasting ? "Close" : "Paste .env"}
        </button>
      </div>

      <div className="p-6">
        {pending && (
          <div className="flex items-center justify-between gap-4 mb-5 px-4 py-3 rounded border border-amber-300/60 bg-amber-50 dark:bg-amber-900/20 text-sm">
            <span className="text-text-primary">Changes apply when your app restarts or on the next deploy.</span>
            <button onClick={applyNow} disabled={applying} className="btn-primary py-1.5 text-xs disabled:opacity-50">
              {applying ? <RefreshCw size={14} className="animate-spin" /> : null}
              Apply now
            </button>
          </div>
        )}
        {pasting && (
          <div className="mb-6 space-y-3">
            <label htmlFor="env-paste" className="block text-xs font-medium text-text-secondary">
              Paste the contents of a .env file. Existing keys with the same name are replaced; others stay.
            </label>
            <textarea
              id="env-paste"
              value={pasted}
              onChange={e => setPasted(e.target.value)}
              rows={6}
              spellCheck={false}
              autoComplete="off"
              placeholder={"DATABASE_URL=postgres://...\nAPI_KEY=..."}
              className="w-full bg-black/5 dark:bg-white/5 border border-canvas-border rounded px-3 py-2 text-xs font-mono focus:outline-none focus:border-brand"
            />
            {parsed && (
              <div className="text-xs text-text-secondary space-y-1">
                <p>
                  {parsedKeys.length === 0
                    ? "No variables found yet."
                    : `${parsedKeys.length} variable${parsedKeys.length === 1 ? "" : "s"} ready: ${parsedKeys.slice(0, 8).join(", ")}${parsedKeys.length > 8 ? ", …" : ""}`}
                </p>
                {parsed.problems.length > 0 && (
                  <ul className="text-amber-600 dark:text-amber-400">
                    {parsed.problems.slice(0, 5).map(p => (
                      <li key={p.line}>Line {p.line} skipped: {p.reason}</li>
                    ))}
                    {parsed.problems.length > 5 && <li>…and {parsed.problems.length - 5} more lines skipped</li>}
                  </ul>
                )}
              </div>
            )}
            <button
              type="button"
              onClick={handleImport}
              disabled={importing || parsedKeys.length === 0}
              className="btn-primary disabled:opacity-50 py-2 text-sm"
            >
              {importing ? <RefreshCw size={16} className="animate-spin" /> : <ClipboardPaste size={16} />}
              Import {parsedKeys.length || ""} variable{parsedKeys.length === 1 ? "" : "s"}
            </button>
          </div>
        )}
        <form onSubmit={handleAdd} className="flex items-end gap-4 mb-6">
          <div className="flex-1">
            <label htmlFor="env-key" className="block text-xs font-medium text-text-secondary mb-1">Key</label>
            <input
              id="env-key"
              type="text"
              value={newKey}
              onChange={e => setNewKey(e.target.value.toUpperCase())}
              placeholder="API_KEY"
              className="w-full bg-black/5 dark:bg-white/5 border border-canvas-border rounded px-3 py-2 text-sm font-mono focus:outline-none focus:border-brand"
            />
          </div>
          <div className="flex-1">
            <label htmlFor="env-value" className="block text-xs font-medium text-text-secondary mb-1">Value</label>
            <input
              id="env-value"
              type="password"
              value={newVal}
              onChange={e => setNewVal(e.target.value)}
              placeholder="••••••••••••••••"
              className="w-full bg-black/5 dark:bg-white/5 border border-canvas-border rounded px-3 py-2 text-sm font-mono focus:outline-none focus:border-brand"
            />
          </div>
          <button
            type="submit"
            disabled={saving || !newKey || !newVal}
            className="btn-primary disabled:opacity-50 py-2"
          >
            {saving ? <RefreshCw size={16} className="animate-spin" /> : <Plus size={16} />}
            Add
          </button>
        </form>

        {loading ? (
          <div className="text-sm text-text-secondary animate-pulse">Loading variables...</div>
        ) : keys.length === 0 ? (
          <div className="text-sm text-text-secondary">No environment variables set.</div>
        ) : (
          <div className="border border-canvas-border rounded-lg overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-black/5 dark:bg-white/5">
                <tr>
                  <th className="text-left px-4 py-2 font-semibold text-text-secondary text-xs uppercase tracking-wide">Key</th>
                  <th className="text-left px-4 py-2 font-semibold text-text-secondary text-xs uppercase tracking-wide">Value</th>
                  <th className="px-4 py-2"></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-canvas-border">
                {keys.map(k => (
                  <tr key={k} className="group">
                    <td className="px-4 py-3 font-mono text-xs">{k}</td>
                    <td className="px-4 py-3 font-mono text-xs text-text-secondary">••••••••</td>
                    <td className="px-4 py-3 text-right">
                      <button
                        onClick={() => setDeletingKey(k)}
                        className="text-red-500 hover:text-red-600 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100 transition-opacity"
                        title="Delete"
                        aria-label={`Delete ${k}`}
                      >
                        <Trash2 size={14} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {deletingKey && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-fade-in">
          <div className="bg-canvas-bg border border-canvas-border rounded-2xl shadow-2xl max-w-sm w-full p-6 animate-fade-in" style={{ animationDuration: '0.2s' }}>
            <div className="flex items-center gap-3 mb-4 text-danger">
              <div className="p-2 bg-danger/10 rounded-full">
                <Trash2 size={20} className="text-danger" />
              </div>
              <h2 className="text-xl font-bold text-text-primary tracking-tight">Delete Variable</h2>
            </div>
            
            <p className="text-text-secondary mb-6">
              Are you sure you want to delete <strong className="text-text-primary font-mono bg-canvas-border/30 px-1 rounded">{deletingKey}</strong>? This action cannot be undone.
            </p>
            
            <div className="flex justify-end gap-3">
              <button 
                onClick={() => setDeletingKey(null)} 
                className="px-4 py-2 rounded-lg text-sm font-medium text-text-secondary hover:text-text-primary hover:bg-canvas-border/50 transition-colors"
              >
                Cancel
              </button>
              <button 
                onClick={() => confirmDelete(deletingKey)} 
                className="btn-danger"
              >
                Delete
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
