import { defineConfig } from "vite";

// Ports and cache dir come from the environment so parallel sessions can use
// separate slots (see scripts/dev.ps1). The cache lives outside the checkout.
const port = Number(process.env.PERSONALBB_UI_PORT ?? 1420);
const worker = process.env.PERSONALBB_WORKER_URL ?? "http://127.0.0.1:18100";

export default defineConfig({
  cacheDir: process.env.PERSONALBB_VITE_CACHE_DIR ?? "node_modules/.vite",
  clearScreen: false,
  server: {
    host: "127.0.0.1",
    port,
    strictPort: true,
    proxy: { "/api": { target: worker, changeOrigin: false } },
    watch: { ignored: ["**/src-tauri/**"] },
  },
  build: { target: "es2022", outDir: "dist", sourcemap: false },
});
