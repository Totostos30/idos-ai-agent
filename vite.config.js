import { defineConfig } from "vite";

export default defineConfig({
  clearScreen: false,
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    // Vite нужен только фронтенд. Тесты и служебные каталоги не смотрим: на Windows
    // атомарная запись файлов (редакторы, агенты) даёт EBUSY на .tmpdir, и watcher падает.
    watch: {
      ignored: [
        "**/src-tauri/**", "**/.venv/**", "**/data/**", "**/tools/**", "**/models/**",
        "**/logs/**", "**/Temp/**", "**/tests/**", "**/*.tmpdir", "**/*.tmpdir/**", "**/*.tmp",
        "**/graphify-out/**", "**/.firecrawl/**", "**/backups/**",
      ],
    },
  },
  build: { target: "chrome120", outDir: "dist", emptyOutDir: true, sourcemap: false },
});
