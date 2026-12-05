import type { NextConfig } from "next";

const apiOrigin = process.env.API_ORIGIN ?? "http://127.0.0.1:8000";

const config: NextConfig = {
  // Cho phép mở bản dev từ máy khác trong mạng LAN (vd. http://192.168.1.32:3000).
  // Next.js 16 mặc định chặn JavaScript của bản dev khi truy cập không qua localhost.
  allowedDevOrigins: ["192.168.1.32", "192.168.*.*", "10.*.*.*"],
  // Proxy /api/backend mặc định cắt sau 30 giây; AI đọc đề có thể lâu hơn.
  experimental: { proxyTimeout: 300_000 },
  async rewrites() {
    return [{ source: "/api/backend/:path*", destination: `${apiOrigin}/:path*` }];
  },
};

export default config;
