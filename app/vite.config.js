import { cwd } from 'node:process'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const { API_PROXY_TARGET } = loadEnv(mode, cwd(), 'API_')
  const proxy = { '/api': { target: API_PROXY_TARGET || 'http://127.0.0.1:9000', changeOrigin: true } }
  return { plugins: [react()], server: { proxy }, preview: { proxy } }
})
