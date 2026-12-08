import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const API_URL = process.env.MARKETDATA_API_URL || "http://127.0.0.1:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  // A stray package-lock.json in the home folder would otherwise be taken as the workspace root.
  outputFileTracingRoot: here,
  // The Python service owns Fyers, Postgres and Redis; the UI proxies /api/* to it.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_URL}/api/:path*` }];
  },
};

export default nextConfig;
