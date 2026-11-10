import { fileURLToPath } from "node:url";
import { defineConfig, type Rollup } from "vite";
import { fnMeta } from "./scripts/fn-meta.mjs";

// Ports and cache dir come from the environment so parallel sessions can use
// separate slots (see scripts/dev.ps1). The cache lives outside the checkout. The fallbacks (1420 -> 18100) are the
// user's own UI over the installed app's worker; dev slots (1431-1432 -> 18111-18112) and agent/test instances
// (1440-1459 -> 18140-18159) always pass both variables.
const port = Number(process.env.PERSONALBB_UI_PORT ?? 1420);
const worker = process.env.PERSONALBB_WORKER_URL ?? "http://127.0.0.1:18100";

/** Chunks: everything the entry imports statically stays in one boot chunk (Rollup would otherwise split out the
 *  modules lazy chunks share with it, and their CSS would then load ahead of the global styles and themes); the
 *  libraries only lazily loaded functions use get their own cacheable chunks, and so do the full help texts. */
function chunking(): Rollup.GetManualChunk {
  let boot: Set<string> | null = null;
  return (id, { getModuleIds, getModuleInfo }) => {
    if (/\/node_modules\/(lightweight-charts|fancy-canvas)\/.*\.m?js$/.test(id)) return "vendor-charts";
    if (/\/node_modules\/leaflet\/.*\.m?js$/.test(id)) return "vendor-leaflet";
    if (id.endsWith("?fnhelp")) return "fn-help"; // full help texts (scripts/fn-meta.mjs): one lazy chunk, not one per module
    boot ??= staticClosure([...getModuleIds()].filter((m) => getModuleInfo(m)?.isEntry), getModuleInfo);
    return boot.has(id) ? "index" : undefined;
  };
}

function staticClosure(entries: string[], info: Rollup.GetModuleInfo): Set<string> {
  const seen = new Set<string>();
  const queue = [...entries];
  while (queue.length) {
    const id = queue.pop()!;
    if (seen.has(id)) continue;
    seen.add(id);
    queue.push(...(info(id)?.importedIds ?? []));
  }
  return seen;
}

export default defineConfig({
  cacheDir: process.env.PERSONALBB_VITE_CACHE_DIR ?? "node_modules/.vite",
  clearScreen: false,
  plugins: [fnMeta({ dir: fileURLToPath(new URL("./src/functions", import.meta.url)) })],
  // Pre-bundled up front: they are reached only through lazily loaded modules, which the dev server would otherwise
  // discover on first use and answer with a full reload.
  optimizeDeps: { include: ["lightweight-charts", "leaflet"] },
  server: {
    host: "127.0.0.1",
    port,
    strictPort: true,
    proxy: { "/api": { target: worker, changeOrigin: false } },
    watch: { ignored: ["**/src-tauri/**"] },
  },
  build: {
    target: "es2022",
    outDir: "dist",
    sourcemap: false,
    // The boot chunk is ~500 KB by design (shell + metadata of every function); scripts/budget.mjs guards its growth.
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: { manualChunks: chunking() },
      onwarn(warning, warn) {
        // A function module the shell imports statically (tools, alerts…) is also behind its ?fnmeta loader: expected.
        if (warning.plugin === "vite:reporter" && warning.message.includes(".ts?fnmeta")) return;
        warn(warning);
      },
    },
  },
});
