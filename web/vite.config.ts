import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development the API is proxied, so the browser sees one origin and CORS is not involved.
// In production set VITE_API_URL to the Render URL (and add this site to CORS_ORIGINS there).
const API = process.env.DEV_API_URL ?? "http://127.0.0.1:8000";
const proxied = ["/predict", "/feedback", "/meta", "/health"];

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: Object.fromEntries(proxied.map((path) => [path, { target: API, changeOrigin: true }])),
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
