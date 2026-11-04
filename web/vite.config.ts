import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";
import { buildCsp } from "./csp";

// In development the API is proxied, so the browser sees one origin and CORS is not involved.
// In production set VITE_API_URL to the Render URL (and add this site to CORS_ORIGINS there).
const API = process.env.DEV_API_URL ?? "http://127.0.0.1:8000";
const proxied = ["/predict", "/feedback", "/meta", "/health", "/insights"];

export default defineConfig(({ mode }) => {
  const apiUrl = loadEnv(mode, process.cwd(), "VITE_").VITE_API_URL ?? process.env.VITE_API_URL;
  return {
    plugins: [
      react(),
      {
        // production builds only: the dev server needs inline scripts for hot reloading
        name: "content-security-policy",
        apply: "build" as const,
        transformIndexHtml: () => [
          {
            tag: "meta",
            attrs: { "http-equiv": "Content-Security-Policy", content: buildCsp(apiUrl) },
            injectTo: "head-prepend" as const,
          },
        ],
      },
    ],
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
  };
});
