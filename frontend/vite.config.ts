/// <reference types="vitest/config" />
import { defineConfig, searchForWorkspaceRoot } from 'vite';
import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { edgeEvidence } from './edgeEvidence.ts';
// Node 25는 내장 localStorage를 전역에 두어 jsdom의 localStorage를 가린다.
const webstorage = process.allowedNodeEnvironmentFlags.has('--no-experimental-webstorage') ? ['--no-experimental-webstorage'] : [];
// 테스트는 화면 CSS를 적용하지 않는다. 원문(?raw)으로 읽는 규칙 검사만 CSS를 받는다.
export default defineConfig({
  plugins: [react(), edgeEvidence()],
  // 콘솔(index.html)과 데이터 표준 공유 서버(standards.html) 두 화면을 함께 빌드한다.
  build: { rolldownOptions: { input: { index: fileURLToPath(new URL('./index.html', import.meta.url)), standards: fileURLToPath(new URL('./standards.html', import.meta.url)) } } },
  server: {
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), fileURLToPath(new URL('../samples/', import.meta.url))] },
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
  test: { execArgv: webstorage, css: { include: [/\.css\?raw\b/] } },
});
