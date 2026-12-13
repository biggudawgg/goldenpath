import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type Plugin } from 'vite'

const MAP_TILES = 'https://tiles.openfreemap.org' // style, tiles, sprites and fonts (MapView STYLE)

/** Content Security Policy for the built page: scripts only from this site, network only to our two APIs and the
 *  map tiles. Build-only: the dev server injects inline scripts a strict policy would block. */
function csp(env: Record<string, string>): Plugin {
  const origin = (u: string | undefined, fallback: string) => {
    const url = u ?? fallback
    return url ? new URL(url).origin : '' // '' = same origin as the page (behind the Caddy proxy)
  }
  const apis = [origin(env.VITE_BACKEND_URL, 'http://localhost:8000'), origin(env.VITE_PREDICTION_URL, 'http://localhost:8001')]
  const policy = [
    "default-src 'self'",
    "script-src 'self'",
    "worker-src 'self' blob:",
    // motion and maplibre set inline style attributes
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    `connect-src 'self' ${[...new Set(apis.filter(Boolean))].join(' ')} ${MAP_TILES}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'none'",
  ].join('; ')
  return {
    name: 'goldenpath-csp',
    apply: 'build',
    transformIndexHtml: (html) => html.replace('<head>', `<head>\n    <meta http-equiv="Content-Security-Policy" content="${policy}" />`),
  }
}

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss(), csp(loadEnv(mode, process.cwd(), 'VITE_'))],
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
}))
