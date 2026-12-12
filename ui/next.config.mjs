import path from "node:path";
import { fileURLToPath } from "node:url";

// The repo root has its own (empty) package-lock.json, so Next would guess the
// repo root as the workspace. Pin it to this folder, which is also what the
// Docker build sees.
const uiRoot = path.dirname(fileURLToPath(import.meta.url));

// Sent with every page. No full Content-Security-Policy yet: Next's inline
// scripts would need nonces. form-action is left out on purpose: browsers apply
// it to the redirect to GitHub after the sign-in form, which would break sign-in.
// No includeSubDomains on HSTS: apps live on sibling hostnames, not subdomains.
const securityHeaders = [
  { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()" },
  { key: "Strict-Transport-Security", value: "max-age=31536000" },
];

/** @type {import('next').NextConfig} */
const nextConfig = {
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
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
