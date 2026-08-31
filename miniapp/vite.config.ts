import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const devCandidateId = process.env.MINIAPP_DEV_CANDIDATE_ID || process.env.VITE_DEV_CANDIDATE_ID || ''

const apiProxy = { target: 'http://127.0.0.1:8000', changeOrigin: true }
const searcherProxy = { target: 'http://127.0.0.1:8010', changeOrigin: true }

export default defineConfig({
  plugins: [react()],
  define: {
    'import.meta.env.VITE_DEV_CANDIDATE_ID': JSON.stringify(devCandidateId),
  },
  server: {
    host: '0.0.0.0',
    proxy: {
      '/api': apiProxy,
      '/run': searcherProxy,
      '/runs': searcherProxy,
    },
  },
})
