import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// `npm run dev` (inside a node container) proxies the API so the UI and API share an origin.
const api = process.env.API_UPSTREAM ?? 'http://localhost:9001'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 9007,
    host: true,
    proxy: { '/v1': { target: api, changeOrigin: true }, '/healthz': api, '/docs': api, '/openapi.json': api },
  },
  build: { sourcemap: false, chunkSizeWarningLimit: 900 },
})
