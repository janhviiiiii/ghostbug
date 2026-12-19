import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run build` writes into the Python package, so `pip install ghostbug`
// ships the page and users never need Node.
// `npm run dev` serves on :5173 and forwards /api to a running `ghostbug dashboard` on :8001.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/ghostbug/dashboard/static", emptyOutDir: true },
  // changeOrigin: false keeps Host and Origin equal, which the dashboard checks.
  server: { proxy: { "/api": { target: "http://127.0.0.1:8001", changeOrigin: false } } },
});
