import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../App';
import { alignHits, domMatches, findLines, findRanges } from '../compare/textSearch';

/* 원문 대조의 텍스트 찾기와 상단 경로. 합성 응답만 쓴다. */
describe('찾기 위치 계산', () => {
  it('대소문자·특수 공백을 같게 보고, 띄어쓰기 무시는 원래 글자 범위로 돌려준다', () => {
    expect(findRanges('pH 7.0 · PH 7.1 · ph', { text: 'ph', ignoreSpaces: false })).toEqual([[0, 2], [9, 11], [18, 20]]);
    expect(findRanges('시험 성적서', { text: '시험 성적서', ignoreSpaces: false })).toEqual([[0, 6]]);
    expect(findRanges('시험 성 적서 / 시험성적서', { text: '시험성적서', ignoreSpaces: true })).toEqual([[0, 7], [10, 15]]);
    expect(findRanges('아무 글', { text: '  ', ignoreSpaces: false })).toEqual([]);
    expect(findLines(['적합', '부적합 · 적합', '없음'], { text: '적합', ignoreSpaces: false })).toEqual({ lines: [1, 2], occurrences: 3 });
  });

  it('화면에 그린 원본은 글자가 여러 조각으로 나뉘어도 문단 안에서 찾고, 머리·단추·시트 행 번호는 찾지 않는다', () => {
    const root = document.createElement('div');
    root.innerHTML = '<header>시험 성적서.docx</header><p><span>시험 </span><span>성적</span><span>서</span></p><p>시험</p><p>성적서</p>'
      + '<button>시험 성적서</button><table class="compare-sheet-scroll"><tr><th>12</th><td>12 mL</td></tr></table>';
    document.body.append(root);
    const found = domMatches(root, { text: '시험 성적서', ignoreSpaces: false });
    expect(found.map(match => match.range.toString())).toEqual(['시험 성적서']); // 다른 문단에 걸친 '시험'+'성적서'는 아니다
    expect(found[0].context).toBe('시험 성적서');
    expect(domMatches(root, { text: '12', ignoreSpaces: false }).map(match => match.context)).toEqual(['12 mL']);
    root.remove();
  });

  it('원본에서 찾은 줄을 화면의 찾은 자리에 앞에서부터 차례로 맞춘다', () => {
    const contexts = ['구분', '적합', '적합', '부적합'].map(context => ({ context } as unknown as ReturnType<typeof domMatches>[number]));
    expect(alignHits([{ text: '1행 | 적합 | 적합', count: 2 }, { text: '2행 | 부적합', count: 1 }], contexts)).toEqual([1, 3]);
  });
});

const RUN = 'c'.repeat(32);
const pdfDoc = { id: 'doc-f', name: '시험 성적서.pdf', format: 'PDF', size_bytes: 10, status: 'completed', seq: 3,
  created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', parser: 'pdf-text', error: null };
// 300줄: 1~150줄은 1쪽, 151~300줄은 2쪽. '보관 온도'는 5줄과 250줄(둘째 화면 쪽)에 있다.
const markdown = Array.from({ length: 300 }, (_, i) => i === 4 ? '보관 온도 2~8℃' : i === 249 ? '재시험 보관 온도 기록' : `줄 ${i + 1}`).join('\n');
const hits = [
  { unit: 'p1', label: '1쪽', page: 1, sheet: null, ref: '1쪽 5줄', row: null, text: '보관 온도 2~8℃', count: 1 },
  { unit: 'p2', label: '2쪽', page: 2, sheet: null, ref: '2쪽 100줄', row: null, text: '재시험 보관 온도 기록', count: 1 },
];
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

/** text: 원문 위치를 기록하지 않는 텍스트 문서(원본은 화면에 글자로 그린다) */
function serve(kind: 'pdf' | 'text' = 'pdf') {
  const text = kind === 'text';
  const doc = text ? { ...pdfDoc, name: '점검 기록.txt', format: 'TXT', parser: 'python-text' } : pdfDoc;
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input);
    if (path.split('?')[0] === '/api/live/documents') return json({ documents: [doc] });
    if (path === `/api/live/documents/${doc.id}`) return json(doc);
    if (path === `/api/live/documents/${doc.id}/runs`) return json({ runs: [{ run_id: RUN, completed_at: '2026-12-01T01:00:00Z', parser: 'pdf-text', parser_version: 'pypdfium2 5', ocr_enabled: false, is_latest: true }] });
    if (path === `/api/live/documents/${doc.id}/runs/${RUN}`) return json({ run_id: RUN, completed_at: '2026-12-01T01:00:00Z', parser: 'pdf-text', parser_version: 'pypdfium2 5',
      ocr_enabled: false, is_latest: true, markdown, warnings: [], locations: text ? [] : [{ start_line: 1, end_line: 150, page: 1 }, { start_line: 151, end_line: 300, page: 2 }] });
    if (path.startsWith(`/api/live/reviews?doc=${doc.id}`)) return json({ reviews: [], counts: {} });
    if (path.startsWith(`/api/live/documents/${doc.id}/verify?run=${RUN}`)) return json({ id: doc.id, run_id: RUN, is_latest: true, method: 'PDF 글자 층', format: 'PDF', parser: 'pdf-text',
      summary: { units: 2, checked: 2, source_chars: 100, matched_chars: 100, coverage: 1, spots: 0, high: 0, medium: 0, low: 0, scan_units: 0 }, units: [], top: [], notes: [], spots_total: 0, spots: [] });
    if (path.startsWith(`/api/live/documents/${doc.id}/source-text?`)) {
      const params = new URLSearchParams(path.split('?')[1]);
      const found = params.get('find') !== '보관 온도' ? [] : text ? hits.map((hit, i) => ({ ...hit, unit: 'body', label: '본문', page: null, ref: i ? '250줄' : '5줄' })) : hits;
      return json({ id: doc.id, format: 'PDF', method: 'PDF 글자 층', find: params.get('find'), hits: found, total: found.length, more: false, truncated: false,
        no_text_units: text ? 0 : 1, no_text_labels: text ? [] : ['3쪽'] });
    }
    if (path.startsWith(`/api/live/documents/${doc.id}/source-page-find?`)) {
      const params = new URLSearchParams(path.split('?')[1]);
      const page = Number(params.get('page'));
      const found = params.get('find') === '보관 온도' ? [[[0.1, 0.1 * page, 0.3, 0.1 * page + 0.02]]] : [];
      return json({ page, pages: 3, hits: found, more: false });
    }
    if (path.startsWith(`/api/live/documents/${doc.id}/source-preview`)) return json({ kind: 'text', text: markdown, truncated: false });
    if (path.endsWith('/result')) return json({ id: doc.id, markdown: '줄 1', parser: 'pdf-text', parser_version: '5', is_stale: false, warnings: [] });
    return json({ detail: '없음' }, 404);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}
const iframePage = () => document.querySelector<HTMLIFrameElement>('iframe[title="PDF 원문"]')?.getAttribute('src')?.match(/#page=(\d+)/)?.[1];
/** 찾는 동안 PDF 원본은 쪽 그림 위에 찾은 글자를 칠한다 */
const paintedPage = () => document.querySelector<HTMLImageElement>('.pdf-page-sheet img')?.getAttribute('alt')?.match(/원본 (\d+)쪽/)?.[1];
const marks = () => Array.from(document.querySelectorAll<HTMLElement>('.pdf-find-mark')).map(mark => `${mark.style.top}${mark.classList.contains('is-current') ? ' current' : ''}`);
const litLines = () => Array.from(document.querySelectorAll('.source-line.is-evidence')).map(line => line.querySelector('small')?.textContent);

beforeEach(() => { localStorage.clear(); history.replaceState(null, '', '/'); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('원문 대조 텍스트 찾기', () => {
  it('Ctrl+F로 열어 결과 전체(나눠 그린 다른 쪽 포함)와 원본 파일에서 찾고, 두 칸이 같은 쪽으로 함께 옮겨 간다', async () => {
    const user = userEvent.setup();
    const fetchMock = serve();
    history.replaceState(null, '', `/?view=live&doc=${pdfDoc.id}&review=source`);
    render(<App />);
    const bar = await screen.findByRole('region', { name: '확인할 곳' });
    await screen.findByText('줄 1');
    expect(within(bar).getByRole('button', { name: '텍스트 찾기' }).getAttribute('aria-pressed')).toBe('false');
    const opened = fireEvent.keyDown(document, { key: 'f', ctrlKey: true });
    expect(opened).toBe(false); // 브라우저 찾기 대신 이 찾기를 연다
    const finder = await screen.findByRole('search', { name: '텍스트 찾기' });
    const input = within(finder).getByLabelText('찾을 글자');
    await waitFor(() => expect(document.activeElement).toBe(input));
    expect(fireEvent.keyDown(input, { key: 'f', ctrlKey: true })).toBe(true); // 찾기 칸에서 한 번 더 누르면 브라우저 찾기

    await user.type(input, '보관 온도');
    const results = within(finder).getByRole('group', { name: '추출 결과에서 찾은 줄' });
    const originals = within(finder).getByRole('group', { name: '원본에서 찾은 곳' });
    await waitFor(() => expect(within(results).getByText('1 / 2줄')).toBeTruthy());
    await waitFor(() => expect(within(originals).getByText('1 / 2곳')).toBeTruthy(), { timeout: 10_000 });
    const request = fetchMock.mock.calls.map(([url]) => String(url)).find(url => url.includes('/source-text?'));
    expect(new URLSearchParams(request!.split('?')[1]).get('find')).toBe('보관 온도');
    expect(new URLSearchParams(request!.split('?')[1]).get('run')).toBe(RUN); // 대조하는 실행의 파싱 설정으로 읽은 원본에서 찾는다
    expect(litLines()).toEqual(['5']);
    expect(document.querySelector('.source-line.is-evidence mark.find-hit')?.textContent).toBe('보관 온도');
    expect(iframePage()).toBeUndefined(); // 브라우저 PDF 뷰어는 쪽 안을 칠할 수 없어 쪽 그림으로 바꾼다
    await waitFor(() => expect(marks()).toEqual(['10% current']));
    expect(paintedPage()).toBe('1');
    expect(document.querySelector('.pdf-page-sheet img')?.getAttribute('src')).toBe(`/api/live/documents/${pdfDoc.id}/source-page?page=1`);
    const pageFind = fetchMock.mock.calls.map(([url]) => String(url)).find(url => url.includes('/source-page-find?'))!;
    expect(Object.fromEntries(new URLSearchParams(pageFind.split('?')[1]))).toEqual({ page: '1', find: '보관 온도' });
    expect(within(finder).getByText('1쪽 5줄')).toBeTruthy();
    expect(within(finder).getByText(/글자 층이 없거나 깨진 1쪽\(3쪽\)/)).toBeTruthy();

    await user.keyboard('{Enter}'); // 결과 다음 → 둘째 화면 쪽(250줄), 원본도 2쪽으로
    await waitFor(() => expect(litLines()).toEqual(['250']));
    expect(screen.getByText('3 / 3')).toBeTruthy(); // 결과 칸의 쪽 넘김
    expect(within(results).getByText('2 / 2줄')).toBeTruthy();
    await waitFor(() => expect(paintedPage()).toBe('2'));
    await waitFor(() => expect(marks()).toEqual(['20% current']));
    expect(within(originals).getByText('2 / 2곳')).toBeTruthy();
    expect(screen.getByText('2 / 3쪽')).toBeTruthy(); // 쪽 그림 보기에서도 쪽을 넘길 수 있다

    await user.click(within(originals).getByRole('button', { name: '원본에서 이전' }));
    await waitFor(() => expect(paintedPage()).toBe('1'));
    expect(litLines()).toEqual(['5']);
    await user.click(within(originals).getByRole('button', { name: /^목록/ }));
    await user.click(within(within(originals).getByRole('list', { name: '원본에서 찾은 곳 목록' })).getByText('2쪽 100줄'));
    await waitFor(() => expect(paintedPage()).toBe('2'));
    const toggle = screen.getByRole('button', { name: '찾은 글자 칠하기' });
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    await user.click(toggle); // 확대·글자 선택이 필요하면 브라우저 PDF 뷰어로 돌아간다
    expect(iframePage()).toBe('2');
    expect(marks()).toEqual([]);
    await user.click(toggle);
    await waitFor(() => expect(marks()).toEqual(['20% current']));

    await user.click(within(finder).getByLabelText('찾을 글자'));
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('search', { name: '텍스트 찾기' })).toBeNull();
    expect(document.querySelector('mark.find-hit')).toBeNull();
    expect(iframePage()).toBe('2'); // 찾기를 닫으면 다시 브라우저 PDF 뷰어
    await waitFor(() => expect(document.activeElement).toBe(within(bar).getByRole('button', { name: '텍스트 찾기' })));
  }, 30_000);

  it('없는 글자는 양쪽 모두 없음으로 보이고, 띄어쓰기 무시를 켜면 다시 찾는다', async () => {
    const user = userEvent.setup();
    const fetchMock = serve();
    history.replaceState(null, '', `/?view=live&doc=${pdfDoc.id}&review=source`);
    render(<App />);
    const bar = await screen.findByRole('region', { name: '확인할 곳' });
    await screen.findByText('줄 1');
    await user.click(within(bar).getByRole('button', { name: '텍스트 찾기' }));
    const finder = await screen.findByRole('search', { name: '텍스트 찾기' });
    await user.type(within(finder).getByLabelText('찾을 글자'), '보관온도{Enter}');
    await waitFor(() => expect(within(finder).getAllByText('없음')).toHaveLength(2));
    await user.click(within(finder).getByLabelText('띄어쓰기 무시'));
    await waitFor(() => expect(within(within(finder).getByRole('group', { name: '추출 결과에서 찾은 줄' })).getByText('1 / 2줄')).toBeTruthy());
    const last = fetchMock.mock.calls.map(([url]) => String(url)).filter(url => url.includes('/source-text?')).pop()!;
    expect(new URLSearchParams(last.split('?')[1]).get('ignore_spaces')).toBe('true');
  });
});

describe('원문 대조 텍스트 찾기: 원문 위치가 없는 형식', () => {
  it('양쪽에서 찾은 수가 같으면 같은 차례끼리 짝지어, 결과를 넘기면 화면에 그린 원본도 그 자리를 고른다', async () => {
    const user = userEvent.setup();
    serve('text');
    history.replaceState(null, '', `/?view=live&doc=${pdfDoc.id}&review=source`);
    render(<App />);
    await screen.findByRole('region', { name: '확인할 곳' });
    await screen.findAllByText('줄 1');
    fireEvent.keyDown(document, { key: 'f', metaKey: true });
    const finder = await screen.findByRole('search', { name: '텍스트 찾기' });
    await user.type(within(finder).getByLabelText('찾을 글자'), '보관 온도');
    const originals = within(finder).getByRole('group', { name: '원본에서 찾은 곳' });
    await waitFor(() => expect(within(originals).getByText('1 / 2곳')).toBeTruthy(), { timeout: 10_000 });
    expect(within(finder).getByText('본문 · 5줄')).toBeTruthy();
    await user.keyboard('{Enter}');
    await waitFor(() => expect(litLines()).toEqual(['250']));
    expect(within(originals).getByText('2 / 2곳')).toBeTruthy();
    expect(within(finder).getByText('본문 · 250줄')).toBeTruthy();
    await user.keyboard('{Alt>}{Enter}{/Alt}'); // 원본 다음 → 처음으로 돌고 결과도 따라간다
    await waitFor(() => expect(within(originals).getByText('1 / 2곳')).toBeTruthy(), { timeout: 10_000 });
    expect(litLines()).toEqual(['5']);
  }, 30_000);
});

describe('찾기 칸 입력', () => {
  it('찾기를 연 직후 친 글자가 다음 프레임에 골라져 덮이지 않는다', async () => {
    const user = userEvent.setup();
    serve('text');
    history.replaceState(null, '', `/?view=live&doc=${pdfDoc.id}&review=source`);
    render(<App />);
    await screen.findByRole('region', { name: '확인할 곳' });
    await screen.findAllByText('줄 1');
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => frames.push(callback));
    fireEvent.keyDown(document, { key: 'f', ctrlKey: true });
    const input = within(await screen.findByRole('search', { name: '텍스트 찾기' })).getByLabelText<HTMLInputElement>('찾을 글자');
    expect(document.activeElement).toBe(input); // 그리자마자 칸에 있다
    await user.type(input, '보관 ', { skipClick: true });
    act(() => { frames.splice(0).forEach(callback => callback(0)); }); // 느린 화면: 입력 중에 다음 프레임이 온다
    await user.type(input, '온도', { skipClick: true });
    expect(input.value).toBe('보관 온도');
  });
});

describe('상단 경로', () => {
  it('결과 검수에서 묶음(실제 문서)·문서함을 누르면 문서 목록으로 간다', async () => {
    const user = userEvent.setup();
    serve();
    history.replaceState(null, '', `/?view=live&doc=${pdfDoc.id}&review=source`);
    render(<App />);
    await screen.findByRole('region', { name: '확인할 곳' });
    const crumbs = screen.getByRole('navigation', { name: '현재 위치' });
    expect(within(crumbs).getByText('결과 검수').getAttribute('aria-current')).toBe('page');
    expect(within(crumbs).getByRole('link', { name: '실제 문서' }).getAttribute('href')).toBe('/?view=live');
    await user.click(within(crumbs).getByRole('link', { name: '문서함' }));
    await waitFor(() => expect(screen.queryByRole('region', { name: '확인할 곳' })).toBeNull());
    expect(location.search).toBe('?view=live');
    expect(within(crumbs).queryByRole('link')).toBeNull(); // 문서 목록에서는 갈 곳이 지금 화면뿐이다
    expect(within(crumbs).getByText('문서함').getAttribute('aria-current')).toBe('page');
  });
});
