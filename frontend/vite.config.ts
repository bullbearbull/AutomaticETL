import path from 'node:path';
import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';

/** The local AutoETL UI server (`autoetl ui`, default port 8765). */
const API_TARGET = 'http://127.0.0.1:8765';

const NON_KOREAN_ARIA_LOCALE_RE =
  /\/node_modules\/(?:react-aria-components|react-aria|react-stately|@react-aria\/[^/]+|@react-stately\/[^/]+|@internationalized\/[^/]+)\/(?:.*\/)?(?:i18n|intl)\/(?:.+\/)?(?!index\.|ko-KR\.|en-US\.)[a-z]{2}(?:-[A-Z]{2})?\.(?:mjs|js)$/;

/**
 * Drops non-Korean/English React Aria locale dictionaries from the client bundle.
 *
 * Each dropped dictionary re-exports the sibling en-US one instead of an empty object: React Aria
 * keeps the locale key registered, so an empty dictionary would make it throw
 * "Could not find intl message" for browsers set to that locale (for example de-DE).
 */
function trimReactAriaLocales(): Plugin {
  return {
    name: 'trim-react-aria-locales',
    enforce: 'pre',
    load(id) {
      const normalized = id.split('?')[0]?.replaceAll('\\', '/') ?? '';
      if (NON_KOREAN_ARIA_LOCALE_RE.test(normalized)) {
        const ext = normalized.endsWith('.mjs') ? 'mjs' : 'js';
        return `export { default } from './en-US.${ext}';`;
      }
      return null;
    },
  };
}

const srcRoot = fileURLToPath(new URL('./src', import.meta.url));

/**
 * CSS Module class names: the file path relative to `src/` plus the local
 * class name, for example `components-Button-Button_root`. No hashes, and the
 * same on every OS, so repeat builds produce identical output.
 */
function scopedClassName(local: string, filename: string): string {
  const file = filename.split('?')[0] ?? filename;
  const relative = path
    .relative(srcRoot, file)
    .replaceAll('\\', '/')
    .replace(/\.module\.css$/, '');
  const prefix = relative.replace(/[^A-Za-z0-9_-]+/g, '-');
  return `${prefix}_${local}`;
}

export default defineConfig({
  base: '/next/',
  plugins: [trimReactAriaLocales(), react()],
  css: {
    modules: { generateScopedName: scopedClassName },
  },
  server: {
    proxy: {
      '/api': {
        target: API_TARGET,
        changeOrigin: true,
        // The server rejects a POST whose Origin is not `http://<Host>`.
        // changeOrigin rewrites Host only, so rewrite Origin to match it.
        configure: (proxy) => {
          proxy.on('proxyReq', (proxyReq) => {
            if (proxyReq.getHeader('origin') !== undefined) {
              proxyReq.setHeader('Origin', API_TARGET);
            }
            // The server accepts proxied requests only with the token it was
            // started with (`AUTOETL_UI_TOKEN`), so pass the dev server's one on.
            const accessToken = process.env.AUTOETL_UI_TOKEN;
            if (accessToken) {
              proxyReq.setHeader('X-AutoETL-Token', accessToken);
            }
          });
        },
      },
    },
  },
  build: {
    outDir: '../src/autoetl/ui/static',
    emptyOutDir: true,
    assetsDir: 'assets',
    sourcemap: false,
    modulePreload: { polyfill: false },
    license: { fileName: 'THIRD_PARTY_LICENSES.md' },
    rolldownOptions: {
      output: {
        // Tab files import shared code by its real export name (not a
        // minified letter), so one tab starting to use another shared
        // export does not rename the imports in the other tabs.
        minifyInternalExports: false,
        // Fixed names, no hashes: index and components (.js and .css) hold
        // the shared code, and each tab's lazy entry
        // (features/<tab>/<Name>Tab.tsx) becomes assets/<Name>Tab.js and
        // assets/<Name>Tab.css.
        entryFileNames: 'assets/[name].js',
        chunkFileNames: 'assets/[name].js',
        assetFileNames: 'assets/[name][extname]',
      },
    },
  },
});
