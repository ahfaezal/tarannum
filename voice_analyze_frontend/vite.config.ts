import path from 'path';
import { fileURLToPath } from 'url';
import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const projectDir = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig(({ mode }) => {
    const env = loadEnv(mode, '.', '');
    return {
      server: {
        port: 3000,
        host: '0.0.0.0',
      },
      plugins: [react(), tailwindcss()],
      build: {
        rollupOptions: {
          input: {
            sekamat: path.resolve(projectDir, 'kelas-sekamat.html'),
            main: path.resolve(projectDir, 'index.html'),
            promotion: path.resolve(projectDir, 'promotion.html'),
            professionalAzanPromotion: path.resolve(projectDir, 'professional-azan-promotion.html'),
            professionalAzanPutrajayaPromotion: path.resolve(projectDir, 'professional-azan-putrajaya-promotion.html'),
          },
        },
      },
      define: {
        'import.meta.env.VITE_API_URL': 'window.location.origin',
        'process.env.API_KEY': JSON.stringify(env.GEMINI_API_KEY),
        'process.env.GEMINI_API_KEY': JSON.stringify(env.GEMINI_API_KEY)
      },
      resolve: {
        alias: {
          '@': path.resolve(projectDir, '.'),
        }
      }
    };
});

