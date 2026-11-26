import type { NextConfig } from "next";

const BACKEND = process.env.HACKTOR_BACKEND_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  devIndicators: false,
  // The dashboard talks to the Python backend through /api/* so the browser
  // never needs CORS and the backend can stay bound to localhost.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${BACKEND}/api/:path*` }];
  },
};

export default nextConfig;
