import type { NextConfig } from "next";

const dev = process.env.NODE_ENV === 'development';
const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL || (dev ? 'http://localhost:8000' : '')).replace(/\/+$/, '');
const apiOrigin = apiBase && !apiBase.startsWith('/') ? new URL(apiBase).origin : '';

// Static Next pages include inline hydration scripts. Only dev tooling needs eval.
const contentSecurityPolicy = [
  "default-src 'self'",
  "base-uri 'self'",
  "object-src 'none'",
  "frame-ancestors 'none'",
  "form-action 'self'",
  "script-src 'self' 'unsafe-inline'" + (dev ? " 'unsafe-eval'" : ""),
  "script-src-attr 'none'",
  "style-src 'self' 'unsafe-inline'",
  "font-src 'self' data:",
  "img-src 'self' https: data: blob:",
  "connect-src 'self' " + apiOrigin + (dev ? " ws: wss:" : ""),
].join('; ');

const nextConfig: NextConfig = {
  poweredByHeader: false,
  env: { NEXT_PUBLIC_API_BASE_URL: apiBase },
  async headers() {
    return [
      {
        source: '/:path*',
        headers: [
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'X-Frame-Options', value: 'DENY' },
          { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
          { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
          {
            key: 'Content-Security-Policy',
            value: contentSecurityPolicy,
          },
        ],
      },
      {
        source: '/reset-password',
        headers: [{ key: 'Referrer-Policy', value: 'no-referrer' }],
      },
    ];
  },
  images: {
    remotePatterns: [
      {
        protocol: 'https',
        hostname: 'image.polyu.life',
        port: '',
        pathname: '/**',
      },
    ],
    formats: ['image/avif', 'image/webp'],
  },
};

export default nextConfig;
