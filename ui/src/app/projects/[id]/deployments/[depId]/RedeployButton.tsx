"use client";

import { useState, useEffect, useCallback } from "react";
import { useRouter } from "next/navigation";
import { RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";

export function RedeployButton({ projectId, deploymentId }: { projectId: string; deploymentId: string }) {
  const router = useRouter();
  const [loading, setLoading] = useState(false);

  const handleRedeploy = useCallback(async () => {
    setLoading(true);
    try {
      // Same repository, branch and port; picks up new commits.
      const newDeployment = await api.deployments.redeploy(projectId, deploymentId);
      toast.success("Deployment queued successfully");
      router.push(`/projects/${projectId}/deployments/${newDeployment.deployment_id}`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to redeploy");
      setLoading(false);
    }
  }, [projectId, deploymentId, router]);

  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      // Shortcut R: Redeploy. A redeploy builds and goes live, and one stray
      // key press used to start it, so the shortcut asks first; the button,
      // a deliberate click, doesn't.
      if (e.key.toLowerCase() === "r" && !e.repeat && !e.metaKey && !e.ctrlKey && !e.altKey &&
          e.target === document.body && !loading) {
        e.preventDefault();
        if (window.confirm("Redeploy? This builds the same branch again and rolls it out.")) {
          handleRedeploy();
        }
      }
    };

    document.addEventListener("keydown", down);
    return () => document.removeEventListener("keydown", down);
  }, [loading, handleRedeploy]);

  return (
    <button
      onClick={handleRedeploy}
      disabled={loading}
      title="Redeploy (shortcut: R)"
      className="btn-primary text-xs py-1.5 px-3 flex items-center gap-1.5 disabled:opacity-50"
    >
      <RefreshCw size={14} className={loading ? "animate-spin" : ""} />
      {loading ? "Redeploying..." : "Redeploy"}
    </button>
  );
}
