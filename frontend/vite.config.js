import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Backend address used by the dev-server proxy (override with BACKEND_URL).
const backend = globalThis.process?.env.BACKEND_URL || 'http://127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': backend,
      '/screenshots': backend,
    },
  },
})
