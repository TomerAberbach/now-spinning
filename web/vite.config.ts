import { reactRouter } from '@react-router/dev/vite'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [tailwindcss(), reactRouter()],
  build: { license: { fileName: `licenses.txt` } },
  server: {
    // A `now-spinning web` running beside it
    proxy: { '/api': `http://localhost:8080` },
  },
})
