import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Served by FastAPI under /app/ (single origin, no CORS). `npm run dev` proxies the API.
export default defineConfig({
  base: "/app/",
  plugins: [react()],
  build: {
    outDir: "../src/dragdata/static/app",
    emptyOutDir: true,
    sourcemap: false,
    chunkSizeWarningLimit: 900,
    rollupOptions: { output: { manualChunks: { cytoscape: ["cytoscape"], react: ["react", "react-dom", "react-router-dom"] } } },
  },
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
});
