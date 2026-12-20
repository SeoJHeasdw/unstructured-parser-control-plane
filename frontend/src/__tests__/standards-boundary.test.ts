import { describe, expect, it } from 'vitest';

const SOURCES = import.meta.glob(['../**/*.{ts,tsx,css}', '!./**'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const imports = (text: string) => [...text.matchAll(/(?:from|import)\s*\(?\s*'([^']+)'/g)].map(match => match[1]);
const standards = Object.entries(SOURCES).filter(([path]) => path.startsWith('../standards/'));

const SHARED = new Set(['../ui', '../navigation', '../WorkspaceLink', '../app.css', '../shell.css', '../folderImport.css',
  '../compare/SourceViewer', '../compare/originalFind', '../compare/compare.css', '../compare/textSearch', '../api/live']);

describe('데이터 표준과 문서 처리 화면의 경계', () => {
  it('데이터 표준은 정해 둔 공용 화면만 가져오고, 문서 처리 화면은 앱 셸 말고는 데이터 표준을 가져오지 않는다', () => {
    expect(standards.length).toBeGreaterThan(10);
    const outward = standards.flatMap(([path, text]) => imports(text).filter(spec => spec.startsWith('../') && !SHARED.has(spec)).map(spec => path + ' → ' + spec));
    expect(outward).toEqual([]);
    const inward = Object.entries(SOURCES).filter(([path, text]) => !path.startsWith('../standards/') && imports(text).some(spec => /(^|\/)standards\//.test(spec)))
      .map(([path]) => path);
    expect(inward).toEqual(['../App.tsx']);
  });

  it('원본 보기 데이터는 문서 처리 API가 아니라 표준 API로 받는다(같은 망 PC에는 표준 API만 열린다)', () => {
    for (const [, text] of standards.filter(([, text]) => text.includes("'../api/live'")))
      expect(text).toMatch(/import type \{[^}]*\} from '\.\.\/api\/live'/);
  });

  it('데이터 표준 화면은 성공 알림을 공통 토스트로, 확인은 공통 팝업으로 띄운다(브라우저 기본 창과 화면을 미는 성공 띠를 쓰지 않는다)', () => {
    const offenders = standards.filter(([path, text]) => !path.endsWith('.css') && /window\.(confirm|alert|prompt)\(|gov-success/.test(text)).map(([path]) => path);
    expect(offenders).toEqual([]);
  });
});
