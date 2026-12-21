import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

// Serveur d'API visé : 127.0.0.1:8000 par défaut, ou NODINNO_API (par exemple un second
// serveur d'essai sur un autre port).
const api = process.env.NODINNO_API ?? '127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  // changeOrigin désactivé : Django compare l'origine à l'hôte pour le contrôle CSRF.
  server: {
    proxy: {
      '/api': { target: `http://${api}`, changeOrigin: false },
      '/ws': { target: `ws://${api}`, ws: true, changeOrigin: false },
    },
  },
})
