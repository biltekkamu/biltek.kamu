import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import path from 'path';
import {defineConfig, loadEnv} from 'vite';

export default defineConfig(({mode}) => {
  const env = loadEnv(mode, '.', '');
  return {
    base: './',
    plugins: [
      {
        name: 'source-html-entry',
        configureServer(server) {
          // Keep the deployed index.html intact while development runs current source.
          server.middlewares.use((request, _response, next) => {
            const url = new URL(request.url || '/', 'http://localhost');
            if (url.pathname === '/' || url.pathname === '/index.html') {
              request.url = `/index.template.html${url.search}`;
            }
            next();
          });
        },
      },
      react(),
      tailwindcss(),
    ],
    build: {
      rollupOptions: {
        input: path.resolve(__dirname, 'index.template.html'),
      },
    },
    define: {
      'process.env.GEMINI_API_KEY': JSON.stringify(env.GEMINI_API_KEY),
    },
    resolve: {
      alias: {
        '@': path.resolve(__dirname, '.'),
      },
    },
    server: {
      // HMR is disabled in AI Studio via DISABLE_HMR env var.
      // Do not modifyâfile watching is disabled to prevent flickering during agent edits.
      hmr: process.env.DISABLE_HMR !== 'true',
    },
  };
});
