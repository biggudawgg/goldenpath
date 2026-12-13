import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
  // pre-bundling moves maplibre-gl into .vite/deps but not its worker file, so the map's worker 504s in dev
  optimizeDeps: { exclude: ['maplibre-gl'] },
})
