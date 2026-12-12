import { cache } from "react";
import { api } from "./api";

// One API call per request even when both generateMetadata (the tab title)
// and the page itself need the same project or deployment.
export const getProject = cache((id: string) => api.projects.get(id));
export const getDeployment = cache((projectId: string, depId: string) => api.deployments.get(projectId, depId));
