import { describe, expect, it } from 'vitest';

// jsdom은 미디어 쿼리를 계산하지 않아 원문으로 규칙을 확인한다.
const styles = import.meta.glob<string>('../**/*.css', { query: '?raw', import: 'default', eager: true });
const sources = import.meta.glob<string>(['../**/*.tsx', '!../__tests__/**'], { query: '?raw', import: 'default', eager: true });

/** '@media (prefers-reduced-motion: reduce) { … }' 안의 [선택자 목록, 선언] */
function reducedMotionRules(css: string): [string, string][] {
  const rules: [string, string][] = [];
  const opening = /@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)\s*\{/g;
  for (let found = opening.exec(css); found; found = opening.exec(css)) {
    let depth = 1, end = opening.lastIndex;
    for (; depth && end < css.length; end++) depth += css[end] === '{' ? 1 : css[end] === '}' ? -1 : 0;
    const body = css.slice(opening.lastIndex, end - 1).replace(/\/\*[\s\S]*?\*\//g, '');
    for (const rule of body.matchAll(/([^{}]+)\{([^{}]*)\}/g)) rules.push([rule[1].trim(), rule[2]]);
  }
  return rules;
}

/** 괄호 안 쉼표(:is(a,b))는 나누지 않는다. */
function selectors(list: string): string[] {
  const out: string[] = [];
  let depth = 0, start = 0;
  [...list].forEach((char, index) => {
    if (char === '(') depth++;
    else if (char === ')') depth--;
    else if (char === ',' && !depth) { out.push(list.slice(start, index).trim()); start = index + 1; }
  });
  return [...out, list.slice(start).trim()];
}

describe('진행 중 회전 표시', () => {
  it('로딩 아이콘과 원형 스피너는 공통 회전 클래스 하나만 쓴다', () => {
    expect(Object.keys(sources).length).toBeGreaterThan(20);
    for (const [file, source] of Object.entries(sources)) {
      for (const tag of source.match(/<LoaderCircle\b[^>]*>/g) ?? []) expect(tag, file).toContain('ui-spin');
      // 표(상태 → 아이콘)에 값으로 넣으면 위 검사를 비켜 가 회전 없이 그려진다: 가져오기와 JSX 태그로만 쓴다.
      const loose = source.replace(/^import[^;]*;/gm, '').replace(/<LoaderCircle\b/g, '').match(/\bLoaderCircle\b/g) ?? [];
      expect(loose, file).toEqual([]);
      for (const tag of source.match(/className="shell-spinner[^"]*"/g) ?? []) expect(tag, file).toContain('ui-spin');
      expect(source.match(/\b(?!ui-)[a-z]+-spin\b/g) ?? [], file).toEqual([]);
    }
    for (const [file, css] of Object.entries(styles)) expect(css.match(/\.(?!ui-)[a-z]+-spin\b/g) ?? [], file).toEqual([]);
  });

  it('모션 감소 설정(Windows 애니메이션 효과 끔 포함)에서도 회전 표시는 멈추지 않는다', () => {
    expect(Object.values(styles).join('\n')).toMatch(/\.ui-spin\s*\{\s*animation:\s*ui-spin\s[^}]*infinite/);
    let checked = 0;
    for (const [file, css] of Object.entries(styles)) for (const [list, declarations] of reducedMotionRules(css)) {
      if (!/animation/.test(declarations)) continue;
      for (const selector of selectors(list)) {
        checked++;
        const last = selector.split(/[\s>+~]+/).pop() ?? '';
        if (last.startsWith('*') && !last.includes('::')) expect(last, `${file}: ${selector}`).toContain(':not(.ui-spin)');
        if (/\.ui-spin\b/.test(selector.replace(/:not\(\.ui-spin\)/g, ''))) {
          expect(declarations, `${file}: ${selector}`).not.toMatch(/animation(-name)?\s*:\s*none|iteration-count\s*:\s*1\b|play-state\s*:\s*paused/);
        }
      }
    }
    expect(checked).toBeGreaterThan(10);
  });
});
