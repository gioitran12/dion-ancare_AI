import fs from 'node:fs';
import path from 'node:path';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const certFile = path.resolve(__dirname, '../certs/dev-cert.pem');
const keyFile = path.resolve(__dirname, '../certs/dev-key.pem');
const useHttps =
  process.env.VITE_HTTPS === 'true' && fs.existsSync(certFile) && fs.existsSync(keyFile);

export default defineConfig({
  plugins: [react()],
  optimizeDeps: {
    exclude: ['maplibre-gl'],
  },
  server: {
    host: true,
    port: 5173,
    ...(useHttps
      ? {
          https: {
            cert: fs.readFileSync(certFile),
            key: fs.readFileSync(keyFile),
          },
        }
      : {}),
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
      },
      '/ws': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
        changeOrigin: true,
        secure: false,
      },
      '/docs': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
      },
      '/openapi.json': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/tests/setup.ts',
    exclude: ['node_modules', 'dist', 'e2e/**'],
  },
});
