import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// `npm run dev` serves the pages with hot reload and passes /api to a running
// `exograph ui` (or `serve --http --ui`). Point it elsewhere with EXOGRAPH_URL. The
// proxy drops the page's Origin, which names the dev server's port: the server answers
// only its own origin, and to it the proxy is a client without one.
const server = process.env['EXOGRAPH_URL'] ?? 'http://127.0.0.1:4747';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    target: 'es2022',
    sourcemap: false,
    modulePreload: { polyfill: false },
    // Nothing inline: the content security policy allows only the page's own files.
    assetsInlineLimit: 0,
    reportCompressedSize: true,
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: server,
        changeOrigin: true,
        configure(proxy) {
          proxy.on('proxyReq', (request) => {
            request.removeHeader('origin');
          });
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    // CSS is not processed in tests, except the token sheet and raw text reads in tokens.test.ts.
    css: { include: [/tokens\.css/, /\?raw$/] },
    restoreMocks: true,
  },
});
