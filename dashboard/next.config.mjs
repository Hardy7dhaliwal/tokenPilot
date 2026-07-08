/** @type {import('next').NextConfig} */
const gatewayUrl = process.env.GATEWAY_URL || "http://localhost:8080";

const nextConfig = {
  reactStrictMode: true,
  async rewrites() {
    return [
      {
        // The dashboard's API client uses `/v1/*` paths so the same
        // code works in dev (via this rewrite) and in production
        // (when the dashboard and gateway share an origin or a CDN
        // routes the path).
        source: "/v1/:path*",
        destination: `${gatewayUrl.replace(/\/+$/, "")}/v1/:path*`,
      },
    ];
  },
};

export default nextConfig;
