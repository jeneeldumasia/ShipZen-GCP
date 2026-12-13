"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Undo2 } from "lucide-react";
import { toast } from "sonner";
import { api, rollbackQuestion, RollbackTarget } from "@/lib/api";

/** Go back to the previous working release (instant while it is still running). */
export function RollbackButton({ projectId, target }: { projectId: string; target: RollbackTarget }) {
  const router = useRouter();
  const [loading, setLoading] = useState(false);

  async function rollback() {
    if (!confirm(rollbackQuestion(target))) return;
    setLoading(true);
    try {
      const res = await api.projects.rollback(projectId);
      if (res.instant) {
        toast.success("Rolled back: the previous release is live again");
        router.refresh();
      } else {
        toast.success("Rollback queued");
        router.push(`/projects/${projectId}/deployments/${res.deployment_id}`);
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Rollback failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <button onClick={rollback} disabled={loading} title={rollbackQuestion(target)}
      className="btn-ghost flex items-center gap-1.5 disabled:opacity-50">
      <Undo2 size={15} /> {loading ? "Rolling back..." : "Roll back"}
    </button>
  );
}
