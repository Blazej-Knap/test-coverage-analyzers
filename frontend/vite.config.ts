import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Konfiguracja bundlera Vite dla aplikacji Thin Client (domyślny port 5173 zgodny z CORS backendu).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: false,
  },
});
