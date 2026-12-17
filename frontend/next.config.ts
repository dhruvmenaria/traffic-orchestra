import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

// Production: a static export (frontend/out) that the FastAPI server serves on the same origin.
// Development: `next dev` proxies /api to the FastAPI backend. Static export does not support rewrites,
// Cache Components or Partial Prefetching, so those are not enabled (see node_modules/next/dist/docs).
const API_ORIGIN = process.env.TO_API_ORIGIN ?? "http://127.0.0.1:8000";

export default function config(phase: string): NextConfig {
  const base: NextConfig = {
    reactStrictMode: true,
    poweredByHeader: false,
    turbopack: {
      rules: {
        "*.css": { loaders: ["@tailwindcss/turbopack"], as: "*.css" },
      },
    },
  };
  if (phase === PHASE_DEVELOPMENT_SERVER) {
    return {
      ...base,
      async rewrites() {
        return [{ source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` }];
      },
    };
  }
  return { ...base, output: "export", images: { unoptimized: true } };
}
