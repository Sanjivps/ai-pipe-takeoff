/// <reference types="vitest/config" />
import { fileURLToPath, URL } from 'node:url';

import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';

/**
 * Backend origin for the dev/preview proxy. Override with VITE_API_PROXY
 * (or the older ESTIMATOR_API_ORIGIN), e.g. `VITE_API_PROXY=http://localhost:8100 npm run dev`.
 */
const apiOrigin =
  process.env.VITE_API_PROXY ?? process.env.ESTIMATOR_API_ORIGIN ?? 'http://localhost:8000';
/** Dev server port. Override with VITE_PORT. */
const devPort = Number(process.env.VITE_PORT ?? 5173);

const proxy = {
  '/api': { target: apiOrigin, changeOrigin: true },
};

/**
 * Preload the Latin Inter file (the only one English pages use) so text doesn't reflow when
 * the web font swaps in on a cold load. Build only; the dev server serves fonts from source.
 */
function preloadInter(): Plugin {
  let base = '/';
  return {
    name: 'estimator:preload-inter',
    apply: 'build',
    configResolved(config) {
      base = config.base;
    },
    transformIndexHtml: {
      order: 'post',
      handler(_html, ctx) {
        const file = Object.keys(ctx.bundle ?? {}).find((name) =>
          /inter-latin-wght-normal-[\w-]+\.woff2$/.test(name),
        );
        if (!file) return [];
        return [
          {
            tag: 'link',
            attrs: {
              rel: 'preload',
              as: 'font',
              type: 'font/woff2',
              href: `${base}${file}`,
              crossorigin: '',
            },
            injectTo: 'head',
          },
        ];
      },
    },
  };
}

export default defineConfig({
  plugins: [react(), preloadInter()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: { port: devPort, strictPort: !!process.env.VITE_PORT, proxy },
  preview: { port: 4173, proxy },
  build: {
    target: 'es2022',
    sourcemap: true,
    rollupOptions: {
      output: {
        // Keep the vendor graph in a few stable, cacheable chunks.
        manualChunks: {
          react: ['react', 'react-dom', 'react-router-dom'],
          query: ['@tanstack/react-query'],
          radix: [
            '@radix-ui/react-dialog',
            '@radix-ui/react-dropdown-menu',
            '@radix-ui/react-popover',
            '@radix-ui/react-select',
            '@radix-ui/react-switch',
            '@radix-ui/react-tabs',
            '@radix-ui/react-tooltip',
          ],
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    restoreMocks: true,
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
