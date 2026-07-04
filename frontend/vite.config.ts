import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => {
  // loadEnv also picks up shell-exported VITE_* vars, not just .env files.
  const env = loadEnv(mode, '.', 'VITE_');
  if (mode === 'production' && env.VITE_MOCK === '1') {
    throw new Error('VITE_MOCK must not be set for a production build (mock data would ship).');
  }

  return {
    plugins: [react()],
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            echarts: ['echarts', 'echarts-for-react'],
            maplibre: ['maplibre-gl'],
          },
        },
      },
    },
    server: {
      port: 5173,
      proxy: {
        '/api': {
          target: 'http://localhost:8000',
          changeOrigin: true,
        },
        '/feeds': {
          target: 'http://localhost:8000',
          changeOrigin: true,
        },
      },
    },
  };
});
