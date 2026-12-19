import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { allowedHosts: ['z6.afrino-hake.ts.net'] },
  preview: { allowedHosts: ['z6.afrino-hake.ts.net'] },
});
