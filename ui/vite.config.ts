import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the API runs on its own port; the dev server passes /api on to it, like
// nginx does in production, so the app and the API share one origin (and its cookies).
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1", // the same address the API uses, never "localhost" (IPv6 first)
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
});
