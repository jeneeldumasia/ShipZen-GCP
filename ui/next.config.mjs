import path from "node:path";
import { fileURLToPath } from "node:url";

// The repo root has its own (empty) package-lock.json, so Next would guess the
// repo root as the workspace. Pin it to this folder, which is also what the
// Docker build sees.
const uiRoot = path.dirname(fileURLToPath(import.meta.url));

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Allow the API server to be configured per-environment
  // Default points to the local docker-compose stack
  env: {
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
  },
  output: "standalone",
  outputFileTracingRoot: uiRoot,
  turbopack: { root: uiRoot },
};

export default nextConfig;
