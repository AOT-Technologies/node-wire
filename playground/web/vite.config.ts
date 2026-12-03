// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { brotliCompressSync, gzipSync, constants } from 'node:zlib';
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { defineConfig } from 'vitest/config';
import type { Plugin } from 'vite';
import react from '@vitejs/plugin-react';

/** Pre-compressed .br/.gz next to every text asset (the server serves them when accepted). */
function precompress(): Plugin {
  let outDir = '';
  return {
    name: 'nw-precompress',
    apply: 'build',
    configResolved(c) { outDir = c.build.outDir; },
    closeBundle() {
      const walk = (dir: string): string[] => readdirSync(dir).flatMap((f: string) => {
        const p = join(dir, f);
        return statSync(p).isDirectory() ? walk(p) : [p];
      });
      for (const file of walk(outDir)) {
        if (!/\.(js|css|html|svg|json)$/.test(file)) continue;
        const buf = readFileSync(file);
        if (buf.length < 1024) continue;
        writeFileSync(`${file}.br`, brotliCompressSync(buf, { params: { [constants.BROTLI_PARAM_QUALITY]: 11 } }));
        writeFileSync(`${file}.gz`, gzipSync(buf, { level: 9 }));
      }
    },
  };
}

/**
 * Preload the faces every page paints with first. Without it the browser finds them only after
 * the CSS has loaded (HTML → CSS → font), so they arrive after first paint and the text swaps.
 */
const FIRST_PAINT_FONTS = [/^poppins-latin-(400|500|600)-normal/, /^inter-tight-latin-700-normal/, /^jetbrains-mono-latin-600-normal/];
function preloadFonts(): Plugin {
  let base = '/';
  return {
    name: 'nw-preload-fonts',
    apply: 'build',
    configResolved(c) { base = c.base; },
    transformIndexHtml: {
      order: 'post',
      handler(_html, ctx) {
        return Object.keys(ctx.bundle ?? {})
          .filter((f) => f.endsWith('.woff2') && FIRST_PAINT_FONTS.some((re) => re.test(f.split('/').pop() ?? '')))
          .sort()
          .map((f) => ({ tag: 'link', injectTo: 'head' as const, attrs: { rel: 'preload', as: 'font', type: 'font/woff2', href: `${base}${f}`, crossorigin: '' } }));
      },
    },
  };
}

/**
 * Inline the entry stylesheets into index.html, so first paint waits for no CSS request. Each one
 * leaves a <link rel="stylesheet"> with the same href and an unsupported `type` behind: browsers
 * never fetch a stylesheet of a type they don't support (HTML spec; `disabled` is still fetched),
 * but Vite's lazy-route loader sees the href and knows the CSS is already on the page (it looks
 * for link[rel=stylesheet] hrefs), so a later route never downloads it a second time.
 */
function inlineEntryCss(): Plugin {
  let base = '/';
  return {
    name: 'nw-inline-entry-css',
    apply: 'build',
    configResolved(c) { base = c.base; },
    transformIndexHtml: {
      order: 'post',
      handler(html, ctx) {
        return html.replace(/<link rel="stylesheet"[^>]*href="([^"]+\.css)"[^>]*>/g, (tag, href: string) => {
          const asset = ctx.bundle?.[href.startsWith(base) ? href.slice(base.length) : href];
          if (!asset || asset.type !== 'asset') return tag;
          const css = String(asset.source).replace(/<\/style/gi, '<\\/style');
          return `<style data-inlined="${href}">${css}</style><link rel="stylesheet" type="text/x-inlined" href="${href}">`;
        });
      },
    },
  };
}

const api = process.env.NW_PLAYGROUND_API ?? 'http://127.0.0.1:8000';

export default defineConfig({
  base: '/playground/',
  plugins: [react(), preloadFonts(), inlineEntryCss(), precompress()],
  build: {
    outDir: '../dist',
    emptyOutDir: true,
    assetsDir: 'assets',
    target: 'es2022',
    sourcemap: false,
  },
  server: {
    port: Number(process.env.NW_PLAYGROUND_VITE_PORT ?? 5173),
    proxy: {
      '/playground/api': { target: api, changeOrigin: false },
      '/v1': { target: api, changeOrigin: false },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: { modules: { classNameStrategy: 'non-scoped' } },
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
