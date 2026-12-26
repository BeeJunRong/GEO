import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 开发期把 /api 代理到 FastAPI（127.0.0.1:8000）
export default defineConfig({
  // 页面里的标签先经过 src/i18n/jsx-runtime.ts，换成英文界面时在那里换字
  plugins: [react({ jsxImportSource: 'geo-i18n' })],
  resolve: { alias: { 'geo-i18n': '/src/i18n' } },
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8010', changeOrigin: true },
    },
  },
});
