import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The server has no Node: the build is committed into panel/static/app and served by Flask.
export default defineConfig({
  base: '/static/app/',
  plugins: [react()],
  build: { outDir: '../panel/static/app', emptyOutDir: true, assetsInlineLimit: 0, chunkSizeWarningLimit: 1500 },
});
