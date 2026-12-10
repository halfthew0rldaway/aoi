import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": new URL("./src", import.meta.url).pathname,
    },
  },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: "react-vendor", test: /node_modules\/(react|react-dom|scheduler)\// },
            { name: "motion-vendor", test: /node_modules\/(motion|framer-motion)\// },
            { name: "icons-vendor", test: /node_modules\/lucide-react\// },
            { name: "markdown-vendor", test: /node_modules\/(react-markdown|remark-|rehype-|unified|mdast-|hast-|micromark)/ },
          ],
        },
      },
    },
  },
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:18890",
        changeOrigin: true,
      },
    },
  },
});
