import { fileURLToPath } from "node:url";
import { defineConfig, mergeConfig } from "vite";
import appConfig from "../vite.config.ts";

export default mergeConfig(
  appConfig,
  defineConfig({
    build: {
      outDir: fileURLToPath(new URL("../node_modules/.cache/aoi-graph-perf/", import.meta.url)),
      emptyOutDir: true,
      rollupOptions: {
        input: fileURLToPath(new URL("./graph.html", import.meta.url)),
      },
    },
  }),
);
