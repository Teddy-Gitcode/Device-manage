/** @type {import('next').NextConfig} */
const nextConfig = {
  // The demo has no backend: every API call goes to this address, which
  // lib/demo/server-fetch.ts answers from recorded fixtures.
  env: {
    API_URL: 'https://demo-api.fleettracker.invalid/api',
    NEXT_PUBLIC_API_URL: 'https://demo-api.fleettracker.invalid/api',
    API_TOKEN: 'demo-token',
  },
  experimental: { instrumentationHook: true },
};

export default nextConfig;
