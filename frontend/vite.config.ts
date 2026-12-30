import { defineConfig } from "vite";
import tailwind from "@tailwindcss/vite";
export default defineConfig({
  plugins: [tailwind()],
  server: { port: 5173, strictPort: true, proxy: { "/api": {
    target: "http://127.0.0.1:8000", rewrite: (url) => url.replace(/^\/api/, "")
  } } },
  build: { rollupOptions: { output: { manualChunks: { charts: ["recharts"], motion: ["framer-motion"] } } } },
});
