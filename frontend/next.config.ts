import type { NextConfig } from "next";

/**
 * In dev, the FastAPI backend runs on port 8000. Next.js rewrites proxy
 * `/api/*` and `/health` to it so the browser only talks same-origin.
 * Override with BACKEND_URL when the backend lives elsewhere.
 */
const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${backendUrl}/api/:path*` },
      { source: "/health", destination: `${backendUrl}/health` },
    ];
  },
};

export default nextConfig;
