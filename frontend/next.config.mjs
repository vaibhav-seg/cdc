/** @type {import('next').NextConfig} */
const nextConfig = {
  env: {
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000',
    NEXT_PUBLIC_WS_URL: process.env.NEXT_PUBLIC_WS_URL || 'http://localhost:8000',
    // Disable WebSocket by default until backend supports it
    NEXT_PUBLIC_DISABLE_WS: process.env.NEXT_PUBLIC_DISABLE_WS || 'true',
    NEXT_PUBLIC_ENABLE_WS_LOGS: process.env.NEXT_PUBLIC_ENABLE_WS_LOGS || 'false',
  },
};

export default nextConfig;
