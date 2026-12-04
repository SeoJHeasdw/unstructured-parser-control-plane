/** 원문 대조의 텍스트 찾기: 결과 줄·화면에 그린 원본에서 찾을 글자의 위치. 서버 원본 찾기(source_text.search)와 같은 기준이다. */

// 대소문자와 특수 공백(줄바꿈 없는 공백·전각 공백 등)은 같은 글자로 본다.
const SPECIAL_SPACE = /[  -   　]/;
const SPECIAL_SPACES = /[  -   　]/g;
// 띄어쓰기 무시: 줄바꿈은 줄·칸의 경계로 남긴다(다른 문단끼리 이어 붙여 찾지 않는다).
const GAP = /[ \t\f\v  -​  　]/;

export type FindQuery = { text: string; ignoreSpaces: boolean };

export function findKey(text: string, ignoreSpaces: boolean) {
  const folded = text.replace(SPECIAL_SPACES, ' ').toLowerCase();
  return ignoreSpaces ? folded.replace(/\s+/g, '') : folded;
}

export const isSearchable = (query: FindQuery | null | undefined): query is FindQuery => !!query && findKey(query.text, query.ignoreSpaces).trim() !== '';

/** text에서 찾은 [시작, 끝) 범위(원래 글자 기준, 겹치지 않게). */
export function findRanges(text: string, query: FindQuery, limit = Infinity): Array<[number, number]> {
  const key = findKey(query.text, query.ignoreSpaces);
  const out: Array<[number, number]> = [];
  if (!key.trim() || !text) return out;
  const lower = text.toLowerCase();
  if (!query.ignoreSpaces && lower.length === text.length && !SPECIAL_SPACE.test(text)) {
    for (let at = lower.indexOf(key); at >= 0 && out.length < limit; at = lower.indexOf(key, at + key.length)) out.push([at, at + key.length]);
    return out;
  }
  let folded = '';
  const origin: number[] = [];
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (query.ignoreSpaces && GAP.test(ch)) continue;
    const low = (SPECIAL_SPACE.test(ch) ? ' ' : ch).toLowerCase();
    for (let k = 0; k < low.length; k++) { folded += low[k]; origin.push(i); }
  }
  for (let at = folded.indexOf(key); at >= 0 && out.length < limit; at = folded.indexOf(key, at + key.length)) {
    out.push([origin[at], origin[at + key.length - 1] + 1]);
  }
  return out;
}

/** 결과 줄에서 찾은 줄 번호(1부터)와 모두 몇 번 나왔는지. */
export function findLines(lines: string[], query: FindQuery | null) {
  const hits: number[] = [];
  let occurrences = 0;
  if (!isSearchable(query)) return { lines: hits, occurrences };
  const key = findKey(query.text, query.ignoreSpaces);
  lines.forEach((line, index) => {
    if (!findKey(line, query.ignoreSpaces).includes(key)) return;
    const count = findRanges(line, query).length;
    if (!count) return;
    hits.push(index + 1);
    occurrences += count;
  });
  return { lines: hits, occurrences };
}

// ---------------------------------------------------------------- 화면에 그린 원본(DOCX·PPTX·시트·텍스트)

const BLOCK = 'p, li, td, th, h1, h2, h3, h4, h5, h6, pre, div, tr, table, section, article, figure, dd, dt, blockquote';
/** 원본 내용이 아닌 글자: 머리(파일 이름)·단추·안내, 시트의 행·열 머리, 슬라이드 제목표 */
const SKIP = [
  'header', 'button', 'select', 'option', 'input', 'textarea', 'script', 'style', 'summary', '[hidden]', '[aria-hidden="true"]',
  '.office-note', '.office-status', '.compare-sheet-selector', '.compare-sheet-scroll th', '.compare-sheet-cut', '.compare-source-pages',
  '.pptx-count', '.pptx-slide > figcaption', '.pptx-object-label', '.pptx-bullet',
].join(', ');

export type DomMatch = { range: Range; context: string };

/** 원본 칸 안의 글자에서 찾는다. 글자가 여러 조각(Word 런)으로 나뉘어도 한 문단·칸 안이면 찾는다. */
export function domMatches(root: HTMLElement, query: FindQuery, limit = 3000): DomMatch[] {
  if (!isSearchable(query)) return [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  const starts: number[] = [];
  let text = '';
  let block: Element | null = null;
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    const parent = node.parentElement;
    if (!parent || !node.data || parent.closest(SKIP)) continue;
    const here = parent.closest(BLOCK);
    if (here !== block) { if (text) text += '\n'; block = here; }
    nodes.push(node); starts.push(text.length);
    text += node.data;
  }
  if (!nodes.length) return [];
  const locate = (index: number) => {
    let lo = 0, hi = starts.length - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (starts[mid] <= index) lo = mid; else hi = mid - 1; }
    return { node: nodes[lo], offset: index - starts[lo] };
  };
  return findRanges(text, query, limit).map(([start, end]) => {
    const from = locate(start), to = locate(end - 1);
    const range = document.createRange();
    range.setStart(from.node, from.offset);
    range.setEnd(to.node, Math.min(to.node.data.length, to.offset + 1));
    const context = text.slice(text.lastIndexOf('\n', start - 1) + 1, (text.indexOf('\n', end) + 1 || text.length + 1) - 1);
    return { range, context };
  });
}

/** 서버가 찾은 원본 줄을 화면의 찾은 자리에 차례대로 맞춘다(같은 글자가 여러 번 나와도 앞에서부터 하나씩). */
export function alignHits(hits: { text: string; count?: number }[], matches: DomMatch[]): number[] {
  const flat = (value: string) => findKey(value, true);
  const contexts = matches.map(match => flat(match.context));
  const related = (hit: string, index: number) => !!contexts[index] && (hit.includes(contexts[index]) || contexts[index].includes(hit));
  let cursor = 0;
  return hits.map(hit => {
    const want = flat(hit.text);
    let found = -1;
    for (let i = cursor; i < matches.length; i++) if (related(want, i)) { found = i; break; }
    if (found < 0) for (let i = 0; i < Math.min(cursor, matches.length); i++) if (related(want, i)) { found = i; break; }
    if (found >= cursor) cursor = found + Math.max(1, hit.count ?? 1);
    return found;
  });
}

type HighlightRegistry = { set: (name: string, value: unknown) => void; delete: (name: string) => void };
const registry = () => (globalThis.CSS as unknown as { highlights?: HighlightRegistry } | undefined)?.highlights;
const HighlightCtor = () => (globalThis as unknown as { Highlight?: new (...ranges: Range[]) => unknown }).Highlight;

/** 찾은 자리를 칠한다(CSS Custom Highlight: DOM을 바꾸지 않는다). 지원하지 않는 브라우저에서는 칠하지 않고 옮기기만 한다. */
export function paintMatches(matches: DomMatch[], current: number) {
  const highlights = registry(), Ctor = HighlightCtor();
  if (!highlights || !Ctor) return;
  if (!matches.length) { clearPaint(); return; }
  highlights.set('docops-find', new Ctor(...matches.map(match => match.range)));
  if (matches[current]) highlights.set('docops-find-current', new Ctor(matches[current].range));
  else highlights.delete('docops-find-current');
}

export function clearPaint() {
  const highlights = registry();
  highlights?.delete('docops-find');
  highlights?.delete('docops-find-current');
}

/** 찾은 자리가 원본 칸 가운데쯤 오게 그 칸만 스크롤한다(바깥 화면은 움직이지 않는다). */
export function scrollToRange(range: Range, root: HTMLElement) {
  const target = range.startContainer.parentElement;
  if (!target) return;
  const measure = () => typeof range.getBoundingClientRect === 'function' ? range.getBoundingClientRect() : target.getBoundingClientRect();
  let vertical = false, horizontal = false;
  for (let box: HTMLElement | null = target.parentElement; box && root.contains(box) && !(vertical && horizontal); box = box.parentElement) {
    const style = getComputedStyle(box);
    if (!vertical && /(auto|scroll)/.test(style.overflowY) && box.scrollHeight > box.clientHeight) {
      box.scrollTop += measure().top - box.getBoundingClientRect().top - box.clientHeight / 3;
      vertical = true;
    }
    if (!horizontal && /(auto|scroll)/.test(style.overflowX) && box.scrollWidth > box.clientWidth) {
      const rect = measure(), frame = box.getBoundingClientRect();
      if (rect.left < frame.left || rect.right > frame.right) box.scrollLeft += rect.left - frame.left - box.clientWidth / 3;
      horizontal = true;
    }
  }
}
