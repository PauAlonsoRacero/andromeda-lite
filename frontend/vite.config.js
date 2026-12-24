import { localeBundle } from './locale-bundle.mjs'
import { defineConfig } from 'vite'
import solid from 'vite-plugin-solid'

export default defineConfig({
  plugins: [localeBundle(), solid()],
  server: {
    port: 5173,
    // F61: solo loopback por defecto. En Docker (docker-compose.dev.yml) se abre
    // con VITE_HOST=0.0.0.0; sin esa variable el servidor no es visible en la red.
    host: process.env.VITE_HOST || '127.0.0.1',
    proxy: {
      // Todas las peticiones /api van al backend FastAPI
      // En dev local: http://localhost:8000
      // En Docker: el nombre de servicio 'backend'
      '/api': {
        target: process.env.VITE_API_URL || 'http://localhost:8000',
        // false: se conserva el Host del navegador; con true el backend vería
        // «backend:8000» y F21 (Host/Origin) rechazaría las peticiones.
        changeOrigin: false,
      }
    }
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    // 600 kB es razonable para una SPA local empaquetada en el .exe; el aviso
    // por defecto (500 kB) es solo cosmético aquí.
    chunkSizeWarningLimit: 800,
  }
})
