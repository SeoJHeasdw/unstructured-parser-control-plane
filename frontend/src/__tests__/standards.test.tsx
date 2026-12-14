import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StandardsNaming from '../standards/StandardsNaming';
import StandardsDictionary from '../standards/StandardsDictionary';
import StandardsShell from '../standards/StandardsShell';
import StandardsTerms from '../standards/StandardsTerms';
import { memoryStorage } from './testEnv';
import { readSheetFile, toTsv } from '../standards/api';
import type { DictionaryState, DictionarySummary, NameResult, NameRow, Piece, TermResult, TermRow } from '../standards/api';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
const words: DictionarySummary = {
  kind: 'words', label: '합성 판', saved_at: '2026-12-14T06:00:00+00:00', count: 14, fingerprint: 'a1b2c3d4e5f6', headers: [], columns: {},
  issue_counts: { missing_abbr: 1 }, issue_labels: { missing_abbr: '영문약어명이 빈 항목' }, issues: [{ line: 7, code: 'missing_abbr', name: '명', detail: '' }],
};
const fields = {
  words: [{ key: 'name', label: '표준단어명', required: true }, { key: 'abbr', label: '영문약어명', required: false }],
  terms: [{ key: 'name', label: '표준용어명', required: true }],
};
const state = (overrides: Partial<DictionaryState> = {}): DictionaryState => ({
  words, terms: null, fields, labels: { words: '표준 단어 사전', terms: '표준 용어 사전' }, issue_labels: {}, ...overrides,
});
const piece = (text: string, abbr: string, kind: Piece['kind'] = 'word', name = text): Piece => ({ text, kind, name, abbr });
const row = (line: number, name: string, abbr: string, pieces: Piece[], codes: string[] = [], extra: Partial<NameRow> = {}): NameRow => ({
  line, name, given: '', given_source: null, abbr, standard_name: name, length: abbr.length, pieces, options: [], codes, term: null, ...extra,
});
const named: NameResult = {
  headers: ['용어명'], has_header: true, columns: { name: 0, given: null }, fields: [{ key: 'name', label: '한글명', required: true }, { key: 'given', label: '기존 영문약어', required: false }],
  rows: [
    row(2, '고객번호', 'CUST_NO', [piece('고객', 'CUST'), piece('번호', 'NO')]),
    row(3, '', '', [], ['empty']),
    row(4, '가나다', 'GA_NADA', [piece('가', 'GA'), piece('나다', 'NADA')], ['ambiguous'], {
      options: [{ abbr: 'GA_NADA', pieces: [piece('가', 'GA'), piece('나다', 'NADA')] }, { abbr: 'GANA_DA', pieces: [piece('가나', 'GANA'), piece('다', 'DA')] }] }),
    row(5, '고객등급', '', [piece('고객', 'CUST'), piece('등급', '', 'unknown', '')], ['unknown_word']),
  ],
  counts: { total: 3, ok: 1, person: 2, warn: 0, ambiguous: 1, unknown_word: 1 }, new_words: [{ text: '등급', count: 1, names: ['고객등급'], lines: [5] }], max_length: 30,
  code_labels: { unknown_word: '사전에 없는 단어', ambiguous: '나누는 방법이 여럿' }, needs_person: ['unknown_word', 'ambiguous', 'no_abbr'],
  warnings: ['forbidden', 'differs', 'duplicate', 'too_long'], dictionary: { words: 'a1b2c3d4e5f6', terms: null },
};

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('데이터 표준 › 영문 약어', () => {
  it('단어 사전이 없으면 사전 넣기로 안내하고 실행하지 않는다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(state({ words: null }))));
    render(<StandardsNaming active onNavigate={() => {}} />);
    expect(await screen.findByText('표준 단어 사전을 먼저 넣어 주세요.')).toBeTruthy();
    expect(screen.getByRole('link', { name: '표준 사전 넣기' }).getAttribute('href')).toContain('view=dictionary');
    expect((screen.getByRole('button', { name: '약어 만들기' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('붙여 넣은 한글명의 약어를 보여 주고, 여럿으로 나뉘는 줄은 고른 뒤에야 약어 열에 넣는다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => url.endsWith('/abbreviate') ? json(named) : json(state()));
    vi.stubGlobal('fetch', fetchMock);
    render(<StandardsNaming active onNavigate={() => {}} />);
    expect(await screen.findByText('a1b2c3d4e5f6')).toBeTruthy();
    await user.click(screen.getByLabelText('한글명'));
    await user.paste('용어명\n고객번호\n\n가나다\n고객등급');
    await user.click(screen.getByRole('button', { name: '약어 만들기' }));
    expect(JSON.parse(String(fetchMock.mock.calls.at(-1)![1]!.body))).toEqual({ text: '용어명\n고객번호\n\n가나다\n고객등급', max_length: 30 });
    const table = within(await screen.findByRole('region', { name: '결과' })).getByRole('table');
    expect(within(table).getByText('CUST_NO')).toBeTruthy();
    expect(within(table).getByText('선택 필요')).toBeTruthy();
    expect(within(table).getByText('만들 수 없음')).toBeTruthy();
    expect(within(table).getByText('사전에 없음')).toBeTruthy();
    expect(screen.getByRole('checkbox', { name: /머리글 줄 있음/ })).toHaveProperty('checked', true);

    await user.click(screen.getByRole('button', { name: /약어 열 복사/ }));
    expect(await navigator.clipboard.readText()).toBe('CUST_NO\r\n\r\n\r\n');
    await user.click(within(table).getAllByRole('radio')[1]);
    await user.click(screen.getByRole('button', { name: /약어 열 복사/ }));
    expect(await navigator.clipboard.readText()).toBe('CUST_NO\r\n\r\nGANA_DA\r\n');

    await user.click(screen.getByRole('button', { name: /확인 필요/ }));
    expect(within(within(screen.getByRole('region', { name: '결과' })).getByRole('table')).queryByText('CUST_NO')).toBeNull();
    await user.type(screen.getByLabelText('한글명'), 'x');
    expect(screen.getByText(/붙여 넣은 글이 바뀌었습니다/)).toBeTruthy();
  });

  it('사전에 없는 말을 신규 단어 후보로 보여 주고, 결과와 후보를 Excel 시트로 내려받는다', async () => {
    const user = userEvent.setup();
    const saved: { name: string; blob: Blob }[] = [];
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: (blob: Blob) => { saved.push({ name: '', blob }); return 'blob:x'; } });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: () => {} });
    const clicked: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { clicked.push(this.download); });
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => url.endsWith('/abbreviate') ? json(named)
      : url.endsWith('/xlsx') ? new Response('PK', { status: 200 }) : json(state()));
    vi.stubGlobal('fetch', fetchMock);
    render(<StandardsNaming active onNavigate={() => {}} />);
    await screen.findByText('a1b2c3d4e5f6');
    await user.click(screen.getByLabelText('한글명'));
    await user.paste('용어명\n고객번호');
    await user.click(screen.getByRole('button', { name: '약어 만들기' }));
    const panel = await screen.findByRole('region', { name: '신규 단어 후보' });
    expect(within(panel).getByRole('cell', { name: '등급' })).toBeTruthy();
    await user.click(within(panel).getByRole('button', { name: /후보 표 복사/ }));
    expect(await navigator.clipboard.readText()).toBe('사전에 없는 말\t나온 줄 수\t예시 한글명\t나온 줄\r\n등급\t1\t고객등급\t5');

    await user.click(screen.getByRole('button', { name: /Excel 내려받기/ }));
    const call = fetchMock.mock.calls.find(([url]) => url === '/api/standards/xlsx')!;
    const body = JSON.parse(String(call[1]!.body));
    expect(body.sheets.map((sheet: { name: string }) => sheet.name)).toEqual(['약어 결과', '신규 단어 후보']);
    expect(body.sheets[0].rows.map((row: unknown[]) => row[3])).toEqual(['CUST_NO', '', '', '']);
    expect(body.sheets[0].rows[1]).toEqual([3, '', '', '', null, '', '', '', '빈 줄']);
    expect(await screen.findByText(/내려받았습니다/)).toBeTruthy();
    expect(clicked[0]).toMatch(/^영문약어_\d{8}-\d{4}\.xlsx$/);
    expect(saved).toHaveLength(1);
    vi.restoreAllMocks();
  });

  it('머리글·열을 바꾸면 그 선택으로 다시 계산한다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => url.endsWith('/abbreviate') ? json(named) : json(state()));
    vi.stubGlobal('fetch', fetchMock);
    render(<StandardsNaming active onNavigate={() => {}} />);
    await screen.findByText('a1b2c3d4e5f6');
    await user.click(screen.getByLabelText('한글명'));
    await user.paste('용어명\n고객번호');
    await user.click(screen.getByRole('button', { name: '약어 만들기' }));
    await user.click(await screen.findByRole('checkbox', { name: /머리글 줄 있음/ }));
    expect(JSON.parse(String(fetchMock.mock.calls.at(-1)![1]!.body))).toMatchObject({ has_header: false, columns: null });
  });

  it('컬럼명은 한글 후보와 표준 용어로 풀고, 하나로 정해진 것만 한글명 열에 넣는다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/interpret') ? json({
      headers: ['1열'], has_header: false, columns: { column: 0 }, fields: [{ key: 'column', label: '컬럼명', required: true }],
      rows: [
        { line: 1, column: 'CUST_NO', normalized: 'CUST_NO', pieces: [piece('CUST', 'CUST', 'word', '고객'), piece('NO', 'NO', 'word', '번호')],
          candidates: [{ name: '고객번호', pieces: [], term: { name: '고객번호', abbr: 'CUST_NO', domain: '번호V20' }, evidence: 'term_abbr' }], codes: [], status: 'term' },
        { line: 2, column: 'ZZZ', normalized: 'ZZZ', pieces: [piece('ZZZ', '', 'unknown', '')], candidates: [], codes: ['unknown_word'], status: 'unknown' },
      ],
      counts: { total: 2, term: 1, unknown: 1 }, code_labels: {}, dictionary: { words: 'a1b2c3d4e5f6', terms: null },
    }) : json(state())));
    render(<StandardsNaming active onNavigate={() => {}} />);
    await screen.findByText('a1b2c3d4e5f6');
    await user.click(screen.getByRole('radio', { name: '컬럼명 → 한글 후보' }));
    await user.click(screen.getByLabelText('컬럼명'));
    await user.paste('CUST_NO\nZZZ');
    await user.click(screen.getByRole('button', { name: '한글 후보 찾기' }));
    const table = within(await screen.findByRole('region', { name: '결과' })).getByRole('table');
    expect(within(table).getByText('번호V20', { exact: false })).toBeTruthy();
    expect(within(table).getByText('표준 용어 있음')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: /한글명 열 복사/ }));
    expect(await navigator.clipboard.readText()).toBe('고객번호\r\n');
  });
});

describe('데이터 표준 › 표준 사전', () => {
  it('Excel 파일을 올리면 사전 이름이 든 시트를 골라 바로 읽어 보고, 판 이름과 고른 열을 함께 저장한다', async () => {
    const user = userEvent.setup();
    const preview = { ...words, label: '', saved_at: null, headers: ['단어', '약어'], has_header: true, columns: { name: 0, abbr: 1 }, fields: fields.words,
      sample: [{ name: '고객', abbr: 'CUST', line: 2 }] };
    const file = { filename: '표준사전.xlsx', selected: 0, sheets: [
      { name: '용어', hidden: false, lines: 2, text: '용어\t약어\n고객 번호\tCUST_NO\n' },
      { name: '단어', hidden: false, lines: 2, text: '단어\t약어\n고객\tCUST\n' }] };
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.includes('/file?')) return json(file);
      if (url.endsWith('/preview')) return json(preview);
      if (init?.method === 'PUT') return json({ ...words, label: '12월 판', count: 1 });
      if (url.includes('/entries')) return json({ total: 1, matched: 1, entries: [{ name: '고객', abbr: 'CUST', line: 2 }] });
      return json(state({ words: null }));
    });
    vi.stubGlobal('fetch', fetchMock);
    memoryStorage();
    render(<StandardsDictionary active onNavigate={() => {}} />);
    await user.click(await screen.findByRole('button', { name: /사전 넣기/ }));
    const dialog = screen.getByRole('dialog');
    expect((within(dialog).getByRole('button', { name: '저장' }) as HTMLButtonElement).disabled).toBe(true);
    await user.upload(within(dialog).getByLabelText('표준 단어 사전 표 파일'), new File(['PK'], '표준사전.xlsx'));
    const upload = fetchMock.mock.calls.find(([url]) => url.includes('/file?'))!;
    expect(upload[1]?.method).toBe('POST');
    expect(upload[0]).toBe('/api/standards/file?filename=%ED%91%9C%EC%A4%80%EC%82%AC%EC%A0%84.xlsx');
    expect(new TextDecoder().decode(new Uint8Array(upload[1]?.body as ArrayBuffer))).toBe('PK');
    expect((within(dialog).getByRole('combobox', { name: '시트' }) as HTMLSelectElement).value).toBe('1');
    expect(await within(dialog).findByText('항목 14개')).toBeTruthy();
    expect(within(within(dialog).getByRole('region', { name: '읽은 표 앞부분' })).getByRole('cell', { name: 'CUST' })).toBeTruthy();
    expect(JSON.parse(String(fetchMock.mock.calls.find(([url]) => url.endsWith('/preview'))![1]!.body))).toEqual({ text: '단어\t약어\n고객\tCUST\n' });
    expect(within(dialog).getAllByText('영문약어명이 빈 항목', { exact: false })).toHaveLength(2);
    await user.selectOptions(within(dialog).getByRole('combobox', { name: '영문약어명 열' }), '');
    expect(JSON.parse(String(fetchMock.mock.calls.at(-1)![1]!.body))).toEqual({ text: '단어\t약어\n고객\tCUST\n', has_header: true, columns: { name: 0, abbr: null } });
    await user.type(within(dialog).getByRole('textbox', { name: '판 이름' }), '12월 판');
    await user.type(within(dialog).getByRole('textbox', { name: '저장하는 사람' }), '김표준');
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    const put = fetchMock.mock.calls.find(call => call[1]?.method === 'PUT')!;
    expect(put[0]).toBe('/api/standards/dictionary/words');
    expect(JSON.parse(String(put[1]!.body))).toEqual({ text: '단어\t약어\n고객\tCUST\n', has_header: true, columns: { name: 0, abbr: 1 }, label: '12월 판', saved_by: '김표준', base: null });
    expect(localStorage.getItem('docops.standards.user')).toBe('김표준');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByRole('cell', { name: 'CUST' })).toBeTruthy();
    expect(screen.getByRole('link', { name: /Excel 내려받기/ }).getAttribute('href')).toBe('/api/standards/dictionary/words/xlsx');
  });
});

describe('데이터 표준 › 끌어 놓기', () => {
  it('표준 사전 화면에 파일을 끌어 놓으면 넣기 창이 열리고 그 파일을 읽는다', async () => {
    const preview = { ...words, label: '', saved_at: null, headers: ['단어', '약어'], has_header: true, header_line: 1, columns: { name: 0, abbr: 1 }, fields: fields.words, sample: [] };
    const file = { filename: '단어사전.xlsx', selected: 0, sheets: [{ name: 'Sheet1', hidden: false, lines: 2, text: '단어\t약어\n고객\tCUST\n' }] };
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('/file?') ? json(file) : url.endsWith('/preview') ? json(preview)
      : url.includes('/entries') ? json({ total: 0, matched: 0, entries: [] }) : json(state({ words: null }))));
    render(<StandardsDictionary active onNavigate={() => {}} />);
    await screen.findByRole('button', { name: /사전 넣기/ });
    fireEvent.drop(document.body, { dataTransfer: { files: [new File(['PK'], '단어사전.xlsx')], types: ['Files'] } });
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText('단어사전.xlsx')).toBeTruthy();
    expect(await within(dialog).findByText('항목 14개')).toBeTruthy();
    expect(within(dialog).getByRole('checkbox', { name: '머리글 줄 있음 (1줄)' })).toBeTruthy();
  });
});

describe('데이터 표준 › 함께 쓰기', () => {
  it('다른 사람이 먼저 사전을 바꿨으면 그 이유를 보여 주고 새 판을 읽어, 다시 저장하면 새 판을 기준으로 보낸다', async () => {
    const user = userEvent.setup();
    memoryStorage().set('docops.standards.user', '나');
    const theirs = { ...words, fingerprint: 'ffffffffffff', saved_by: '가', count: 20 };
    let current: DictionarySummary = words;
    const puts: Record<string, unknown>[] = [];
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/preview')) return json({ ...words, headers: ['단어', '약어'], has_header: true, columns: { name: 0, abbr: 1 }, fields: fields.words, sample: [] });
      if (init?.method === 'PUT') {
        const body = JSON.parse(String(init.body));
        puts.push(body);
        if (body.base !== current.fingerprint) return json({ detail: '다른 사람이 먼저 표준 단어 사전을 바꿨습니다(판 ffffffffffff, 가). 화면을 새로 읽은 뒤 다시 저장해 주세요.' }, 409);
        return json({ ...words, fingerprint: '111111111111', saved_by: body.saved_by });
      }
      if (url.includes('/entries')) return json({ total: 0, matched: 0, entries: [] });
      return json(state({ words: current }));
    }));
    render(<StandardsDictionary active onNavigate={() => {}} />);
    await user.click(await screen.findByRole('button', { name: /새 판으로 바꾸기/ }));
    current = theirs;
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Excel에서 복사해 붙여 넣기' }));
    await user.click(within(dialog).getByLabelText('표준 단어 사전 표'));
    await user.paste('단어\t약어\n고객\tCUST');
    await within(dialog).findByText('항목 14개');
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    expect((await within(dialog).findByRole('alert')).textContent).toContain('다른 사람이 먼저');
    expect(puts[0]).toMatchObject({ base: 'a1b2c3d4e5f6', saved_by: '나' });
    expect(await within(dialog).findByText(/판 ffffffffffff, 가 저장/)).toBeTruthy();
    await user.click(within(dialog).getByRole('button', { name: '저장' }));
    expect(puts[1]).toMatchObject({ base: 'ffffffffffff' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('공유 서버 화면은 표준 사전·용어 점검·영문 약어 세 탭을 쓰는 순서대로 두고, 처음에는 표준 사전을 연다', async () => {
    window.history.replaceState(null, '', '/');
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('/entries') ? json({ total: 0, matched: 0, entries: [] }) : json(state())));
    const user = userEvent.setup();
    render(<StandardsShell />);
    const tabs = screen.getByRole('navigation', { name: '데이터 표준 화면' });
    expect(within(tabs).getAllByRole('link').map(link => link.textContent)).toEqual(['표준 사전', '용어 점검', '영문 약어']);
    expect(within(tabs).getByRole('link', { name: '표준 사전' }).getAttribute('aria-current')).toBe('page');
    expect(await screen.findByRole('region', { name: '표준 단어 사전' })).toBeTruthy();
    expect(screen.getByRole('list', { name: '쓰는 순서' }).textContent).toContain('Excel 파일');
    expect(screen.queryByText('문서함')).toBeNull();
    await user.click(within(tabs).getByRole('link', { name: '영문 약어' }));
    expect(window.location.search).toBe('?view=naming');
    expect(await screen.findByRole('button', { name: '약어 만들기' })).toBeTruthy();
    await user.click(within(tabs).getByRole('link', { name: '용어 점검' }));
    expect(window.location.search).toBe('?view=termcheck');
    expect(await screen.findByRole('button', { name: '점검하기' })).toBeTruthy();
    window.history.replaceState(null, '', '/');
  });
});

const termRow = (line: number, name: string, extra: Partial<TermRow> = {}): TermRow => ({
  line, name, standard_name: name.replace(/\s+/g, ''), words_given: '', pieces: [], words: '', length_given: '', length: 0, abbr_given: '', abbr: '', abbr_diff: [],
  english_given: '', english: '', word_ids: '', word_definitions: '', fill: {}, codes: [], notes: [], status: 'ok', ...extra,
});
const checked: TermResult = {
  headers: ['ID', '용어', '단어 조합', 'LEN', '약어', '구성 단어 ID', '구성 단어 정의'], has_header: true,
  columns: { name: 1, words: 2, length: 3, abbr: 4, word_ids: 5, word_definitions: 6, english: null, domain: null, description: null, id: 0 },
  fields: [{ key: 'name', label: '표준용어명', required: true }, { key: 'words', label: '단어 조합', required: false }, { key: 'length', label: '단어 수(LEN)', required: false },
    { key: 'word_ids', label: '구성 단어 ID', required: false }, { key: 'word_definitions', label: '구성 단어 정의', required: false }],
  rows: [
    termRow(2, '고객 번호', { words_given: '고객+번호', pieces: [piece('고객', 'CUST'), piece('번호', 'NO')], abbr_given: 'CUST_NO', abbr: 'CUST_NO',
      fill: { word_ids: 'W01+W02', word_definitions: '고객: 상품을 사는 사람\n번호: 차례를 나타내는 수' } }),
    termRow(3, '상위 참조 번호', { words_given: '상위+참조+번호', pieces: [piece('상위', 'UP'), piece('참조', 'REF'), piece('번호', 'NO')], abbr_given: 'UP_FT_NO', abbr: 'UP_REF_NO',
      abbr_diff: [{ word: '참조', given: 'FT', expected: 'REF' }], codes: ['abbr_differs'], notes: ['약어 UP_FT_NO ≠ 사전 UP_REF_NO (참조 FT → REF)'], status: 'warn' }),
    termRow(4, '', { codes: ['empty'], status: 'empty' }),
    termRow(5, '고객 등급', { pieces: [piece('고객', 'CUST'), piece('등급', '', 'unknown', '')], codes: ['unknown_word'], notes: ['단어 사전에 없음: 등급'], status: 'person' }),
  ],
  counts: { total: 3, ok: 1, person: 1, warn: 1, filled: 1, abbr_differs: 1, unknown_word: 1 }, new_words: [{ text: '등급', count: 1, names: ['고객 등급'], lines: [5] }],
  code_labels: { unknown_word: '단어 사전에 없는 단어', abbr_differs: '약어가 단어 약어의 조합과 다름' }, needs_person: ['unknown_word'], warnings: ['abbr_differs'],
  fills: ['words', 'length', 'word_ids', 'word_definitions'], max_length: 30, dictionary: { words: 'a1b2c3d4e5f6', terms: null },
};

describe('데이터 표준 › 용어 점검', () => {
  it('올린 통합문서의 용어 시트를 점검해 틀린 곳과 채울 빈 칸을 보이고, 같은 글과 열로 채운 Excel을 받는다', async () => {
    const user = userEvent.setup();
    const sheet = 'ID\t용어\t단어 조합\n1\t고객 번호\t고객+번호\n';
    const file = { filename: '사전.xlsx', selected: 0, sheets: [{ name: '단어', hidden: false, lines: 2, text: '단어\t약어\n고객\tCUST\n' },
      { name: '용어 정리', hidden: false, lines: 2, text: sheet }] };
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => url.endsWith('/terms/check/xlsx') ? new Response('PK')
      : url.endsWith('/terms/check') ? json(checked) : url.includes('/file?') ? json(file) : json(state()));
    vi.stubGlobal('fetch', fetchMock);
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:x') });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() });
    render(<StandardsTerms active onNavigate={() => {}} />);
    expect(await screen.findByText('a1b2c3d4e5f6')).toBeTruthy();
    expect(screen.getByRole('list', { name: '쓰는 순서' }).textContent).toContain('빈 칸만');
    await user.upload(screen.getByLabelText('용어 사전 시트 파일'), new File(['PK'], '사전.xlsx'));
    expect(await screen.findByText('사전.xlsx')).toBeTruthy();
    expect((screen.getByRole('combobox', { name: '시트' }) as HTMLSelectElement).value).toBe('1');
    await user.click(screen.getByRole('button', { name: '점검하기' }));
    expect(JSON.parse(String(fetchMock.mock.calls.find(([url]) => url.endsWith('/terms/check'))![1]!.body)).text).toBe(sheet);
    const results = await screen.findByRole('region', { name: '결과' });
    expect(within(results).getByText('약어 UP_FT_NO ≠ 사전 UP_REF_NO (참조 FT → REF)')).toBeTruthy();
    expect(within(results).getByText('W01+W02')).toBeTruthy();
    expect(within(results).getByText('2개 단어 정의')).toBeTruthy();
    expect(screen.getByRole('region', { name: '신규 단어 후보' }).textContent).toContain('등급');
    await user.click(within(results).getByRole('button', { name: /빈 칸 채움/ }));
    expect(within(results).queryByText('고객 등급')).toBeNull();
    expect(within(results).getByText('고객 번호')).toBeTruthy();
    await user.click(within(results).getByRole('button', { name: 'Excel 내려받기' }));
    const call = fetchMock.mock.calls.find(([url]) => url.endsWith('/terms/check/xlsx'));
    const body = JSON.parse(String(call?.[1]?.body));
    expect(body.text).toBe(sheet);
    expect(body.columns).toEqual(checked.columns);
    expect(body.filename).toMatch(/^용어점검_\d{8}-\d{4}\.xlsx$/);
    expect(await screen.findByText(/빈 칸만 채우고/)).toBeTruthy();
  });

  it('Excel 파일을 칸에 끌어 놓아도 읽고, 칸 밖에 놓아도 화면을 떠나지 않고 같은 칸으로 읽는다', async () => {
    const file = { filename: '사전.xlsx', selected: 0, sheets: [{ name: '용어', hidden: false, lines: 2, text: 'ID\t용어\n1\t고객 번호\n' }] };
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => url.includes('/file?') ? json(file) : json(state()));
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    render(<StandardsTerms active onNavigate={() => {}} />);
    await screen.findByText('a1b2c3d4e5f6');
    const dropped = (name: string) => ({ dataTransfer: { files: [new File(['PK'], name)], types: ['Files'], dropEffect: 'none' } });
    const zone = screen.getByText('Excel 파일을 고르거나 여기에 끌어 놓으세요.').closest('.std-paste')!;
    fireEvent.dragOver(zone, dropped('사전.xlsx'));
    expect(zone.className).toContain('is-over');
    fireEvent.drop(zone, dropped('사전.xlsx'));
    expect(await screen.findByText('사전.xlsx')).toBeTruthy();
    expect(zone.className).not.toContain('is-over');
    await user.click(screen.getByRole('button', { name: '다른 파일' }));
    const outside = fireEvent.drop(document.body, dropped('다른.xlsx'));
    expect(outside).toBe(false);
    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.includes('/file?'))).toHaveLength(2));
  });

  it('파일 전송이 막힌 PC는 서버 폴더의 파일을 골라 읽는다', async () => {
    const listing = { folders: [{ index: 0, path: 'C:\\data\\standards\\inbox', exists: true }], truncated: false,
      files: [{ folder: 0, path: '12월/용어사전.xlsx', name: '용어사전.xlsx', size: 20480, modified: '2026-12-14T06:00:00+00:00' }] };
    const file = { filename: '용어사전.xlsx', selected: 0, sheets: [{ name: '용어', hidden: false, lines: 2, text: 'ID\t용어\n1\t고객 번호\n' }] };
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => url.endsWith('/folder') ? json(listing) : url.endsWith('/folder/read') ? json(file) : json(state()));
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    render(<StandardsTerms active onNavigate={() => {}} />);
    await screen.findByText('a1b2c3d4e5f6');
    expect(document.querySelector('.std-paste-hint')?.textContent).toContain('서버 폴더에서 고르기 또는 Excel에서 복사해 붙여 넣기');
    await user.click(screen.getByRole('button', { name: '서버 폴더에서 고르기' }));
    const folder = await screen.findByRole('region', { name: '서버 폴더의 파일' });
    expect(within(folder).getByText('C:\\data\\standards\\inbox')).toBeTruthy();
    await user.click(await within(folder).findByRole('button', { name: /12월\/용어사전.xlsx/ }));
    expect(await screen.findByText('용어사전.xlsx')).toBeTruthy();
    const read = fetchMock.mock.calls.find(([url]) => url.endsWith('/folder/read'))!;
    expect(JSON.parse(String(read[1]!.body))).toEqual({ folder: 0, path: '12월/용어사전.xlsx' });
  });

  it('단어 사전이 없으면 표준 사전으로 안내하고 점검하지 않는다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(state({ words: null }))));
    render(<StandardsTerms active onNavigate={() => {}} />);
    expect(await screen.findByText('표준 단어 사전을 먼저 넣어 주세요.')).toBeTruthy();
    expect((screen.getByRole('button', { name: '점검하기' }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe('데이터 표준 › 파일 올리기가 막힐 때', () => {
  const sheet = new File(['PK'], '사전.xlsx');

  it('파일 바이트를 multipart가 아닌 본문 그대로 보내고, 서버 응답이 아니면 어느 단계에서 막혔는지 알린다', async () => {
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => url.includes('/file?')
      ? new Response('<html>보안정책에 의거 파일전송이 통제됩니다</html>', { status: 200, headers: { 'Content-Type': 'text/html' } })
      : json(state()));
    vi.stubGlobal('fetch', fetchMock);
    await expect(readSheetFile(sheet)).rejects.toThrow('파일을 보냈지만 이 서버의 응답이 아닙니다(HTTP 200, text/html)');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`/api/standards/file?filename=${encodeURIComponent('사전.xlsx')}`);
    expect(new Headers(init?.headers).get('Content-Type')).toBe('application/octet-stream');
    expect(new TextDecoder().decode(new Uint8Array(init?.body as ArrayBuffer))).toBe('PK');
  });

  it('전송이 끊기면 서버가 켜져 있는지 따로 물어 전송만 막힌 것인지 가린다', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => { if (url.includes('/file?')) throw new TypeError('Failed to fetch'); return json(state()); }));
    await expect(readSheetFile(sheet)).rejects.toThrow('서버는 켜져 있는데 파일 전송만 서버에 닿지 못했습니다');
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    await expect(readSheetFile(sheet)).rejects.toThrow('서버에 연결하지 못했습니다');
  });

  it('브라우저가 파일을 읽지 못하면 보내지 않고, 서버가 읽지 못한 까닭은 그대로 보인다', async () => {
    const fetchMock = vi.fn(async () => json({ detail: 'xlsx 파일인데 Excel 통합문서 형식(ZIP)이 아닙니다' }, 422));
    vi.stubGlobal('fetch', fetchMock);
    await expect(readSheetFile(sheet)).rejects.toThrow('Excel 통합문서 형식(ZIP)이 아닙니다');
    class Refused {
      error = new DOMException('blocked', 'NotReadableError');
      onerror: (() => void) | null = null;
      readAsArrayBuffer() { setTimeout(() => this.onerror?.()); }
    }
    vi.stubGlobal('FileReader', Refused);
    await expect(readSheetFile(sheet)).rejects.toThrow('브라우저가 이 파일을 읽지 못했습니다(보내기 전)');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe('Excel로 돌려보낼 TSV', () => {
  it('탭·줄바꿈·큰따옴표가 든 칸만 Excel처럼 감싼다', () => {
    expect(toTsv([['a', 'b\tc'], ['줄\n바꿈', '"인용"']])).toBe('a\t"b\tc"\r\n"줄\n바꿈"\t"""인용"""');
  });
});
