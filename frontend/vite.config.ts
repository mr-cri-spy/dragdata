import { copyFileSync, mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const python = createRequire(import.meta.url).resolve("pyodide/package.json");
const PYTHON = `assets/pyodide-${createRequire(import.meta.url)(python).version}/`;

/** Python for the free TDS check, which runs in the browser. It is served from here, so that the page talks to nobody else. */
function pyodide(): Plugin {
  return {
    name: "pyodide",
    writeBundle({ dir }) {
      mkdirSync(join(dir!, PYTHON), { recursive: true });
      for (const f of ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]) copyFileSync(join(dirname(python), f), join(dir!, PYTHON, f));
    },
  };
}

// Served by FastAPI under /app/ (single origin, no CORS). `npm run dev` proxies the API.
export default defineConfig({
  base: "/app/",
  define: { __PYTHON__: JSON.stringify(`/app/${PYTHON}`) },
  plugins: [react(), pyodide()],
  worker: { format: "es" },
  build: {
    outDir: "../src/dragdata/static/app",
    emptyOutDir: true,
    sourcemap: false,
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      input: ["index.html", "tds-check.html"],
      output: { manualChunks: { cytoscape: ["cytoscape"], react: ["react", "react-dom", "react-router-dom"] } },
    },
  },
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
});
