import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const API = process.env.STRYKE_API || "http://127.0.0.1:3001";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: Number(process.env.STRYKE_WEB_PORT || 3000),
    strictPort: true,
    allowedHosts: ["strike.localhost", "localhost", ".localhost"],
    proxy: {
      "/api": { target: API, changeOrigin: true },
      "/img": { target: API, changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 900 },
});
