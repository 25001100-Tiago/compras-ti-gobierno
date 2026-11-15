import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    proxy: {
      // Dentro de docker-compose el backend se resuelve por nombre de servicio.
      "/api": { target: process.env.API_PROXY_TARGET ?? "http://backend:8000", changeOrigin: true },
    },
  },
});
