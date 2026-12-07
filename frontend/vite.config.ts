/// <reference types="vitest/config" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
// Node 25는 내장 localStorage를 전역에 두어 jsdom의 localStorage를 가린다.
const webstorage = process.allowedNodeEnvironmentFlags.has('--no-experimental-webstorage') ? ['--no-experimental-webstorage'] : [];
// 테스트는 화면 CSS를 적용하지 않는다. 원문(?raw)으로 읽는 규칙 검사만 CSS를 받는다.
export default defineConfig({ plugins:[react()], server:{proxy:{'/api':'http://127.0.0.1:8000'}}, test:{execArgv:webstorage,css:{include:[/\.css\?raw\b/]}} });
