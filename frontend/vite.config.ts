import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath } from "node:url";
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    host: "127.0.0.1",
    port: 5175,
    strictPort: true,
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/portal-embed/api": "http://127.0.0.1:8000",
      "/portal-embed/login": "http://127.0.0.1:8000",
      "/portal-embed/logout": "http://127.0.0.1:8000",
    },
  },
  worker: { format: "es" },
  preview: { host: "127.0.0.1", port: 5175, strictPort: true },
  build: {
    manifest: true,
  },
});
