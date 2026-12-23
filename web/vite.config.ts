import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/healthz": "http://127.0.0.1:8000",
      "/ws": { target: "ws://127.0.0.1:8000", ws: true },
    },
  },
  // Older TVs run old browsers: keep the output conservative.
  build: { target: ["es2020", "chrome87", "safari14"], sourcemap: false, chunkSizeWarningLimit: 300 },
});
