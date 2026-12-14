import { readFileSync } from "node:fs";
import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";
export default defineConfig({
  plugins: [
    {
      name: "lintel-theme",
      buildStart() {
        const file = fileURLToPath(
          new URL("../../packages/tokens/src/index.js", import.meta.url),
        );
        this.addWatchFile(file);
        this.emitFile({
          type: "asset",
          fileName: "theme.js",
          source: readFileSync(file),
        });
      },
    },
  ],
  esbuild: { jsx: "automatic" },
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    outDir: fileURLToPath(
      new URL("../../src/lintel_harness/watch/static", import.meta.url),
    ),
    emptyOutDir: false,
    lib: {
      entry: "src/main.tsx",
      name: "HarnessWeb",
      formats: ["iife"],
      fileName: () => "app.js",
    },
  },
});
