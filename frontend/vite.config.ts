import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The API runs separately during development; in production FastAPI serves the
// built files out of frontend/dist and this proxy is not involved.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false },
    },
  },
})
