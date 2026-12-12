import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import EdgeCases from '../EdgeCases';
import type { EdgeCaseCatalog } from '../api/live';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
const catalog: EdgeCaseCatalog = {
  groups: ['Excel', 'Word', '그림'],
  kinds: { rule: '늘 같은 처리', setting: '파싱 설정으로 고름', person: '사람 확인으로 보냄' },
  cases: [
    { id: 'xlsx-number-format', group: 'Excel', title: '표시 형식', trap: '저장값은 47인데 화면에는 00047', failure: '저장값 47이 나온다',
      handling: 'Excel이 그리는 표시 형식대로 쓴다', kind: 'rule', check: '저장값과 화면 표기를 같은 값으로 본다',
      tests: ['test_visible_content.py::test_number_formats_show_what_excel_shows'], samples: ['samples/a.xlsx'], policy: null },
    { id: 'docx-comments', group: 'Word', title: '메모(댓글)', trap: '검토자가 메모를 단 문서', failure: '메모가 빠진다',
      handling: '본문 뒤에 넣는다', kind: 'setting', check: '', tests: ['test_parse_policy.py::test_word'], samples: [],
      policy: { key: 'docx_comments', label: 'Word 메모(댓글)', default: 'include', value: 'exclude',
        choices: [{ value: 'include', label: '넣기 — 본문 뒤에' }, { value: 'exclude', label: '빼기 — 본문만' }] } },
    { id: 'image-human', group: '그림', title: '사진·스캔 이미지', trap: '명판 사진', failure: 'OCR을 믿는다',
      handling: '사람이 대조한다', kind: 'person', check: '', tests: ['test_verify.py::test_image'], samples: [], policy: null },
  ],
};

afterEach(() => { cleanup(); vi.unstubAllGlobals(); history.replaceState(null, '', '/'); });

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const article = (title: string) => within(button(title).closest('article')!);
const expanded = (name: string) => button(name).getAttribute('aria-expanded');
const formats = () => within(screen.getByRole('group', { name: '형식' }));
const titles = () => screen.getAllByRole('article').map(el => el.querySelector('strong')?.textContent);

async function mount(data = catalog, focus?: string) {
  const user = userEvent.setup();
  const navigate = vi.fn();
  vi.stubGlobal('fetch', vi.fn(async () => json(data)));
  const view = render(<EdgeCases onNavigate={navigate} focus={focus}/>);
  await screen.findByRole('searchbox');
  return { user, navigate, view };
}

describe('엣지 케이스 화면', () => {
  it('사례의 처리와 자동 대조, 시험 코드·표본을 필요한 시점에 열고 파싱 설정으로 이어 간다', async () => {
    const { user, navigate } = await mount();
    expect(titles()).toEqual(catalog.cases.map(item => item.title));
    expect(article('표시 형식').getByText('고정 규칙')).toBeTruthy();
    expect(screen.queryByText(catalog.cases[0].trap)).toBeNull();
    await user.click(button('표시 형식'));
    expect(expanded('표시 형식')).toBe('true');
    expect(screen.getByText(catalog.cases[0].trap)).toBeTruthy();
    expect(screen.getByText(catalog.cases[0].failure)).toBeTruthy();
    expect(screen.getByText(catalog.cases[0].check)).toBeTruthy();
    expect(screen.queryByText('samples/a.xlsx')).toBeNull();
    expect(screen.getByRole('link', {name:'이 항목 주소'}).getAttribute('href')).toBe('/?view=edgecases&edge=xlsx-number-format');
    await user.click(button(/시험 1 표본 1/));
    expect(await screen.findByText('samples/a.xlsx')).toBeTruthy();
    await user.click(button(/test_number_formats_show_what_excel_shows/));
    expect(screen.getByLabelText(/시험 코드/).textContent).toContain('def test_number_formats_show_what_excel_shows(');
    expect(article('메모(댓글)').getByText('추천과 다름')).toBeTruthy();
    await user.click(button('메모(댓글)'));
    const settings = screen.getByRole('link', {name:/파싱 설정에서 바꾸기/});
    expect(settings.getAttribute('href')).toBe('/?view=parsing&policy=docx_comments');
    await user.click(settings);
    expect(navigate).toHaveBeenCalledWith({page:'parsing',policy:'docx_comments'});
    await user.click(button('모두 펼치기'));
    expect(catalog.cases.every(item => expanded(item.title) === 'true')).toBe(true);
    await user.click(button('모두 접기'));
    expect(screen.queryByText('samples/a.xlsx')).toBeNull();
  });

  it('형식, 처리 방식, 여러 검색어를 함께 적용하고 상세와 시험에만 있는 단어를 강조한다', async () => {
    const { user } = await mount();
    const kinds = screen.getByRole('combobox', { name:'처리 방식' });
    await user.selectOptions(kinds, 'person');
    expect(titles()).toEqual(['사진·스캔 이미지']);
    expect(formats().getByRole('button', { name:'Word 0' })).toHaveProperty('disabled', true);
    await user.selectOptions(kinds, '');
    await user.click(formats().getByRole('button', { name:'Word 1' }));
    expect(titles()).toEqual(['메모(댓글)']);
    await user.click(button('조건 지우기'));
    const search = screen.getByRole('searchbox', { name:'엣지 케이스 찾기' });
    await user.type(search, '사진 test_image');
    expect(titles()).toEqual(['사진·스캔 이미지']);
    expect(within(kinds).getByRole('option', { name:'고정 규칙 (0)' })).toBeTruthy();
    expect(screen.getByText('test_image', {selector:'mark'})).toBeTruthy();
    await user.click(button('사진·스캔 이미지'));
    expect(await screen.findByText('test_image', {selector:'code mark'})).toBeTruthy();
    await user.clear(search);
    await user.type(search, '00047');
    expect(titles()).toEqual(['표시 형식']);
    expect(screen.getByText('00047', {selector:'mark'})).toBeTruthy();
    await user.clear(search);
    await user.type(search, '없는말');
    expect(screen.getByText('조건에 맞는 엣지 케이스가 없습니다.')).toBeTruthy();
    await user.click(button('조건 지우기'));
    expect(titles()).toHaveLength(3);
  });

  it('현재 형식만 한꺼번에 여닫고 직접 주소를 받으면 검색을 풀고 그 사례를 연다', async () => {
    const { user, navigate, view } = await mount();
    await user.click(button('표시 형식'));
    await user.selectOptions(screen.getByRole('combobox', { name:'문서 형식' }), 'Word');
    expect(formats().getByRole('button', {name:'Word 1'}).getAttribute('aria-pressed')).toBe('true');
    await user.click(button('모두 펼치기'));
    await user.click(button('모두 접기'));
    view.rerender(<EdgeCases focus="image-human" onNavigate={navigate}/>);
    expect(expanded('사진·스캔 이미지')).toBe('true');
    expect(expanded('표시 형식')).toBe('true');
    expect(expanded('메모(댓글)')).toBe('false');
  });

  it('형식을 바꿔도 비교 선택을 유지하며, 두 건을 같은 항목 순서로 읽고 닫는다', async () => {
    const { user } = await mount();
    await user.click(button('표시 형식 비교에 추가'));
    await user.click(formats().getByRole('button', { name:'Word 1' }));
    await user.click(button('메모(댓글) 비교에 추가'));
    await user.click(button('조건 지우기'));
    expect(button(/사진·스캔 이미지 비교 중인/)).toHaveProperty('disabled', true);
    await user.click(button('나란히 비교'));
    const pair = within(screen.getByRole('dialog', { name:'두 사례 비교' }));
    expect(pair.getByText(catalog.cases[0].failure)).toBeTruthy();
    expect(pair.getByText(catalog.cases[1].handling)).toBeTruthy();
    expect(pair.getByText('별도 규칙 없음')).toBeTruthy();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    await user.click(within(screen.getByRole('group', { name:'비교할 사례' })).getByRole('button', { name:'표시 형식 비교에서 빼기' }));
    expect(screen.queryByRole('button', {name:'나란히 비교'})).toBeNull();
    expect(button('사진·스캔 이미지 비교에 추가')).toHaveProperty('disabled', false);
  });

  it('교정성적서의 두 층을 대조하고, 카탈로그의 다른 예와 합성 표본을 구별한다', async () => {
    const pdf = { ...catalog.cases[2], group:'PDF', title:'스캔 위의 보이지 않는 글자 층', id:'pdf-hidden-layer',
      failure:'그림에는 0.08인데 숨은 층의 0.80을 그대로 믿는다',
      samples:['samples/ocr-edge-cases/inputs/05_교정성적서_불일치_글자층.pdf'] };
    const { user } = await mount({ ...catalog, groups:[...catalog.groups,'PDF'], cases:[pdf,...catalog.cases] });
    const original = await screen.findByRole('button', { name:/원본 그림 0.47/ });
    expect(original.getAttribute('aria-pressed')).toBe('true');
    await user.click(button(/숨은 글자층 0.74/));
    expect(screen.getByText('0.74 bar', {selector:'mark'})).toBeTruthy();
    expect(original.getAttribute('aria-pressed')).toBe('false');
    await user.type(screen.getByRole('searchbox'), '0.47');
    expect(titles()).toEqual([pdf.title]);
    const search = screen.getByRole('searchbox');
    await user.clear(search);
    await user.type(search, '0.80');
    expect(screen.getByText('목록의 예시').parentElement?.textContent).toContain('0.80');
    await user.click(button('조건 지우기'));
    await user.click(button('사례 접기'));
    await user.click(button('PDF 숨은 글자층'));
    expect(await screen.findByRole('img',{name:/0.47 bar/})).toBeTruthy();
  });

  it('다른 표본을 검색해서 펼친 뒤 조건을 지우면 방금 본 표본을 위에 둔다', async () => {
    const sheet = 'samples/ocr-edge-cases/inputs/02_교정대장_숨김과표시값.xlsx';
    const pdf = { ...catalog.cases[2], id:'pdf-hidden-layer',
      samples:['samples/ocr-edge-cases/inputs/05_교정성적서_불일치_글자층.pdf'] };
    const { user } = await mount({ ...catalog, cases:[pdf, { ...catalog.cases[0], samples:[sheet] }, catalog.cases[1]] });
    await user.type(screen.getByRole('searchbox'), 'Excel');
    await user.click(button('표시 형식'));
    await user.click(button('조건 지우기'));
    expect(button('Excel 셀 표시 형식').getAttribute('aria-pressed')).toBe('true');
    expect(expanded('번호 앞의 0이 사라질 때')).toBe('true');
    await user.click(button('모두 펼치기'));
    expect(screen.getAllByRole('article')).toHaveLength(3);
    await user.click(button('모두 접기'));
    expect(button('Excel 셀 표시 형식').getAttribute('aria-pressed')).toBe('false');
  });

  it('제목을 먼저 보여 주고, 설명을 꺼도 본문에만 일치하는 검색어를 표시한다', async () => {
    const { user } = await mount();
    const explanation = catalog.cases[0].handling;
    expect(screen.queryByText(explanation)).toBeNull();
    await user.click(button('설명 보기'));
    expect(screen.getByText(explanation)).toBeTruthy();
    expect(button('설명 보기').getAttribute('aria-pressed')).toBe('true');
    await user.click(button('설명 보기'));
    await user.type(screen.getByRole('searchbox'), '그리는');
    expect(screen.getByText('그리는', { selector:'mark' })).toBeTruthy();
    expect(expanded('표시 형식')).toBe('false');
    await user.click(button('표시 형식'));
    expect(screen.getByText('그리는', { selector:'mark' })).toBeTruthy();
  });

  it('형식별로 같은 처리 방식을 모으고 순서를 복원할 때 펼친 항목과 비교 선택을 보존한다', async () => {
    const { user } = await mount({ ...catalog, groups:['Excel'],
      cases:[catalog.cases[2], catalog.cases[0], catalog.cases[1]].map(item => ({...item, group:'Excel'})) });
    const before = titles();
    await user.click(button('메모(댓글)'));
    await user.click(button('표시 형식 비교에 추가'));
    await user.click(button('처리 방식순'));
    expect(titles()).toEqual(['표시 형식','메모(댓글)','사진·스캔 이미지']);
    expect(expanded('메모(댓글)')).toBe('true');
    expect(screen.getByRole('group', {name:'비교할 사례'})).toBeTruthy();
    await user.click(button('처리 방식순'));
    expect(titles()).toEqual(before);
    expect(expanded('메모(댓글)')).toBe('true');
  });

  it('형식을 접어도 검색 결과와 개별 주소에서 해당 항목을 열 수 있다', async () => {
    const { user, view, navigate } = await mount();
    const section = within(screen.getByRole('heading', {name:'Excel 1'}));
    await user.click(section.getByRole('button'));
    expect(titles()).not.toContain('표시 형식');
    await user.type(screen.getByRole('searchbox'), '00047');
    expect(titles()).toEqual(['표시 형식']);
    view.rerender(<EdgeCases focus="xlsx-number-format" onNavigate={navigate}/>);
    expect(expanded('표시 형식')).toBe('true');
    expect(titles()).toHaveLength(3);
  });

  it('서버에서 실패한 뒤 다시 시도하면 새 목록으로 복구한다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new Error('불러오기 실패')).mockResolvedValueOnce(json(catalog)));
    render(<EdgeCases onNavigate={vi.fn()}/>);
    await user.click(await screen.findByRole('button', {name:'다시 시도'}));
    expect(await screen.findByRole('button', {name:'표시 형식'})).toBeTruthy();
  });
});
