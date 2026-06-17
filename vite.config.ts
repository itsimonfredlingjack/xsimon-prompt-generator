import { defineConfig } from "vite";
import react from "@vitejs/plugin-react-swc";
import path from "path";

// Tuned for Tauri v2 desktop:
//  - strictPort + fixed 8080 must match `devUrl` in src-tauri/tauri.conf.json
//  - clearScreen:false keeps the Rust/Tauri logs visible during `tauri dev`
//  - watch.ignored stops frontend HMR from firing when you edit Rust files
export default defineConfig({
  server: {
    host: "::",
    port: 8080,
    strictPort: true,
    hmr: {
      overlay: false,
    },
    watch: {
      ignored: ["**/src-tauri/**"],
    },
  },
  clearScreen: false,
  envPrefix: ["VITE_", "TAURI_ENV_"],
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});