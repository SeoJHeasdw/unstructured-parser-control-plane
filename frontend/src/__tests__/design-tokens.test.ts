import { expect, it } from 'vitest';

/** 원본 보기는 원본 문서의 글꼴과 색을, 엣지 케이스 표본은 문서 모형을 그려서 토큰을 따르지 않는다. */
const drawsDocuments = ['../compare/compare.css', '../compare/officeSource.css', '../edgeCases/samples.css', '../edgeCases/evidence.css'];
const files = import.meta.glob<string>('../**/*.css', { query: '?raw', import: 'default', eager: true });
const scripts = import.meta.glob<string>(['../**/*.tsx', '!../__tests__/**'], { query: '?raw', import: 'default', eager: true });
const fonts = import.meta.glob('../assets/fonts/*.woff2');
const plain = (css: string) => css.replace(/\/\*[\s\S]*?\*\//g, '').replace(/url\([^)]*\)/g, '');
const tokens = plain(files['../ui/ui.css']);
const styles = Object.entries(files).filter(([name]) => !drawsDocuments.includes(name)).map(([name, css]) => [name, plain(css)] as const);
const found = (pattern: RegExp, skip: string[] = []) => styles.filter(([name]) => !skip.includes(name))
  .flatMap(([name, css]) => (css.match(pattern) ?? []).map(text => name + ' ' + text.trim()));

it('색은 토큰으로만 쓴다', () => {
  expect(found(/:[^;{}]*(?:#[0-9a-f]{3,8}\b|\bwhite\b(?!-))[^;{}]*/gi, ['../ui/ui.css'])).toEqual([]);
  expect(found(/rgba?\((?!\s*255,\s*255,\s*255|\s*21,\s*30,\s*46)[^)]*\)/g, ['../ui/ui.css'])).toEqual([]);
});

it('글자 크기는 토큰이나 화면 폭에 따른 범위로, 굵기는 네 가지로 쓴다', () => {
  expect(found(/font(?:-size)?\s*:(?![^;{}]*clamp\()[^;{}]*\d(?:px|rem)[^;{}]*/g, ['../ui/ui.css'])).toEqual([]);
  const weights = Object.entries(files).flatMap(([name, css]) => [...plain(css).matchAll(/font(?:-weight)?\s*:\s*(\d{3})\b/g)].map(match => [name, match[1]]))
    .filter(([, weight]) => !['400', '500', '600', '700'].includes(weight));
  expect(weights).toEqual([]);
});

it('콘솔과 데이터 표준 화면은 공통 스타일을 화면 스타일보다 먼저 불러온다', () => {
  for (const entry of ['../main.tsx', '../standards/main.tsx']) {
    const imports = [...scripts[entry].matchAll(/^import .*?['"]([^'"]+)['"];$/gm)].map(match => match[1].replace(/^.*\//, ''));
    expect(imports.slice(0, 3), entry).toEqual(['ui', 'app.css', 'shell.css']);
  }
});

it('글꼴은 함께 배포한 파일로 그리고, 원본 보기는 콘솔 글꼴을 물려받지 않는다', () => {
  const [, family, file] = files['../ui/ui.css'].match(/@font-face \{\s*font-family: '([^']+)'[\s\S]*?url\('\.\.\/([^']+)'\)/)!;
  expect(tokens).toContain(`--font-sans: '${family}'`);
  expect(Object.keys(fonts)).toContain('../' + file);
  for (const view of ['.docx-host', '.compare-sheet-preview', '.pptx-stage']) {
    const rule = [...files['../compare/officeSource.css'].matchAll(/([^{}]+)\{([^{}]*)\}/g)].find(([, selector, body]) => selector.includes(view) && body.includes('font-family'));
    expect(rule?.[2], view).toMatch(/font-family: "Malgun Gothic"/);
  }
});

it('화면에서 쓰는 토큰은 모두 정의돼 있다', () => {
  const sources = [...Object.values(files).map(plain), ...Object.values(scripts)];
  const defined = new Set(sources.flatMap(text => [...text.matchAll(/(--[\w-]+)['"]?\]?\s*:/g)].map(match => match[1])));
  const missing = styles.flatMap(([name, css]) => [...css.matchAll(/var\((--[\w-]+)\s*\)/g)].filter(match => !defined.has(match[1])).map(match => name + ' ' + match[1]));
  expect([...new Set(missing)]).toEqual([]);
});

/** WCAG 상대 휘도 대비. 본문 글자는 4.5 이상이어야 한다. */
function contrast(front: string, back: string) {
  const value = (name: string) => tokens.match(new RegExp('--' + name + '\\s*:\\s*#([0-9a-f]{6})', 'i'))![1];
  const light = (name: string) => [0, 2, 4].map(at => parseInt(value(name).slice(at, at + 2), 16) / 255)
    .map(part => part <= .03928 ? part / 12.92 : ((part + .055) / 1.055) ** 2.4)
    .reduce((sum, part, i) => sum + part * [.2126, .7152, .0722][i], 0);
  const [a, b] = [light(front), light(back)].sort((x, y) => y - x);
  return (a + .05) / (b + .05);
}

it.each([
  ['ink-1', 'surface'], ['ink-2', 'surface-3'], ['ink-3', 'surface-3'], ['ink-3', 'canvas'], ['ink-4', 'surface'], ['ink-4', 'canvas'],
  ['accent', 'surface'], ['accent', 'accent-soft'], ['on-accent', 'accent'], ['evidence-ink', 'evidence-surface'],
  ['comparison-ink', 'comparison-surface'], ['ok', 'ok-soft'], ['warn', 'warn-soft'], ['bad', 'bad-soft'],
  ['ink-2', 'frame-2'], ['ink-3', 'frame'], ['ink-3', 'frame-2'], ['accent', 'frame'],
])('%s 글자는 %s 바탕에서 읽힌다', (front, back) => {
  expect(contrast(front, back)).toBeGreaterThanOrEqual(4.5);
});
