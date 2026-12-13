"use client";

import { useCallback, useEffect, useState } from "react";
import { Users, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { useRouter } from "next/navigation";
import { api, ProjectMember } from "@/lib/api";

/** Who can see and change this project. Only owners and admins see this panel. */
export function Members({ projectId }: { projectId: string }) {
  const [members, setMembers] = useState<ProjectMember[]>([]);
  const [loading, setLoading] = useState(true);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<"editor" | "viewer">("viewer");
  const [busy, setBusy] = useState<string | null>(null);
  const router = useRouter();

  const load = useCallback(async () => {
    try {
      setMembers(await api.projects.members(projectId));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Couldn't load members");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { load(); }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim()) return;
    setBusy("add");
    try {
      await api.projects.addMember(projectId, email.trim(), role);
      setEmail("");
      toast.success("Member added");
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Couldn't add member");
    } finally {
      setBusy(null);
    }
  }

  async function transfer(userId: string, who: string) {
    if (!window.confirm(`Make ${who} the owner of this project? You'll stay on as an editor, ` +
                        "and only the new owner can manage members or give it back.")) return;
    setBusy(userId);
    try {
      await api.projects.transferOwnership(projectId, userId);
      toast.success(`${who} now owns this project`);
      // Show the swap here (an admin keeps this panel); for the old owner, now an
      // editor, the refresh removes the panel.
      setMembers((ms) => ms.map((m) => m.user_id === userId ? { ...m, role: "owner" }
                                    : m.role === "owner" ? { ...m, role: "editor" } : m));
      router.refresh();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Couldn't transfer the project");
    } finally {
      setBusy(null);
    }
  }

  async function changeRole(userId: string, next: "editor" | "viewer") {
    setBusy(userId);
    try {
      await api.projects.updateMember(projectId, userId, next);
      toast.success(next === "editor" ? "They can now deploy and change settings" : "They can now only look");
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Couldn't change their role");
    } finally {
      setBusy(null);
    }
  }

  async function remove(userId: string) {
    setBusy(userId);
    try {
      await api.projects.removeMember(projectId, userId);
      toast.success("Member removed");
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Couldn't remove member");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="card overflow-hidden mt-6">
      <div className="px-6 py-4 border-b border-canvas-border flex items-center gap-2">
        <Users size={16} className="text-text-secondary" />
        <h2 className="text-sm font-semibold text-text-primary">Members</h2>
      </div>
      <div className="p-6 space-y-4">
        <p className="text-sm text-text-secondary">
          Editors can deploy and change settings; viewers can only look. People need a ShipZen account
          (they must have signed in once) before you can add them by email.
        </p>
        {loading ? (
          <p className="text-sm text-text-secondary">Loading...</p>
        ) : (
          <ul className="divide-y divide-canvas-border">
            {members.map((m) => (
              <li key={m.user_id} className="flex items-center justify-between py-2 text-sm">
                <span className="text-text-primary">{m.email ?? m.user_id}</span>
                <span className="flex items-center gap-3">
                  {m.role === "owner" ? (
                    <span className="text-xs uppercase tracking-wide text-text-secondary">{m.role}</span>
                  ) : (
                    <select value={m.role} disabled={busy === m.user_id}
                            onChange={(e) => e.target.value === "owner"
                              ? transfer(m.user_id, m.email ?? m.user_id)
                              : changeRole(m.user_id, e.target.value as "editor" | "viewer")}
                            aria-label={`Role for ${m.email ?? m.user_id}`} className="input py-1 text-xs w-28 disabled:opacity-50">
                      <option value="viewer">Viewer</option>
                      <option value="editor">Editor</option>
                      <option value="owner">Make owner…</option>
                    </select>
                  )}
                  {m.role !== "owner" && (
                    <button onClick={() => remove(m.user_id)} disabled={busy === m.user_id}
                            className="text-text-secondary hover:text-red-500 disabled:opacity-50" aria-label="Remove member">
                      <Trash2 size={14} />
                    </button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
        <form onSubmit={add} className="flex flex-col sm:flex-row gap-2">
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="their@email.com"
                 aria-label="Email of the person to add" className="input flex-1" />
          <select value={role} onChange={(e) => setRole(e.target.value as "editor" | "viewer")} aria-label="Role" className="input sm:w-36">
            <option value="viewer">Viewer</option>
            <option value="editor">Editor</option>
          </select>
          <button type="submit" disabled={busy === "add"} className="btn-primary flex items-center gap-1.5 disabled:opacity-50">
            <Plus size={14} /> Add
          </button>
        </form>
      </div>
    </div>
  );
}
