// Vite builds the React page into ../src/static, where FastAPI serves it at /ui.
// `npm run dev` instead serves it at http://localhost:5173/ui/ with instant
// reloads, and passes API calls through to the FastAPI server on port 8000.
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const API = "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  base: "/ui/",
  build: {
    outDir: "../src/static",
    emptyOutDir: true,
  },
  server: {
    proxy: Object.fromEntries(
      ["/auth", "/todos", "/pins", "/admin", "/notices"].map((path) => [path, API]),
    ),
  },
});
