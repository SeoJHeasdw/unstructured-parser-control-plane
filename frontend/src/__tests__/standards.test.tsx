import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StandardsNaming from '../standards/StandardsNaming';
import StandardsDictionary from '../standards/StandardsDictionary';
import StandardsShell from '../standards/StandardsShell';
import StandardsTerms from '../standards/StandardsTerms';
import { memoryStorage } from './testEnv';
import { readSheetFile, toTsv } from '../standards/api';
import type { DictionaryState, DictionarySummary, NameResult, NameRow, Piece, TermResult, TermRow } from '../standards/api';
import { ToastLayer } from '../ui';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
const words: DictionarySummary = {
  kind: 'words', label: '합성 판', saved_at: '2026-12-14T06:00:00+00:00', count: 14, fingerprint: 'a1b2c3d4e5f6', headers: [], columns: {},
  issue_counts: { missing_abbr: 1 }, issue_labels: { missing_abbr: '영문약어명이 빈 항목' }, issues: [{ line: 7, code: 'missing_abbr', name: '명', detail: '' }],
};
const fields = {
  domains: [],
  words: [{ key: 'name', label: '표준단어명', required: true }, { key: 'abbr', label: '영문약어명', required: false }],
  terms: [{ key: 'name', label: '표준용어명', required: true }],
};
const state = (overrides: Partial<DictionaryState> = {}): DictionaryState => ({
  words, terms: null, domains:null, fields, labels: { domains:'도메인 사전', words: '표준 단어 사전', terms: '표준 용어 사전' }, issue_labels: {}, ...overrides,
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
    render(<><StandardsNaming active onNavigate={() => {}} /><ToastLayer/></>);
    expect(await screen.findByText('표준 단어 사전을 먼저 넣어 주세요.')).toBeTruthy();
    expect(screen.getByRole('link', { name: '표준 사전 넣기' }).getAttribute('href')).toContain('view=dictionary');
    expect((screen.getByRole('button', { name: '약어 만들기' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('붙여 넣은 한글명의 약어를 보여 주고, 여럿으로 나뉘는 줄은 고른 뒤에야 약어 열에 넣는다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => url.endsWith('/abbreviate') ? json(named) : json(state()));
    vi.stubGlobal('fetch', fetchMock);
    render(<><StandardsNaming active onNavigate={() => {}} /><ToastLayer/></>);
    expect(await screen.findByText('14개')).toBeTruthy();
    expect(screen.queryByText(/a1b2c3d4e5f6/)).toBeNull();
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
    render(<><StandardsNaming active onNavigate={() => {}} /><ToastLayer/></>);
    await screen.findByText('14개');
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
    render(<><StandardsNaming active onNavigate={() => {}} /><ToastLayer/></>);
    await screen.findByText('14개');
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
    render(<><StandardsNaming active onNavigate={() => {}} /><ToastLayer/></>);
    await screen.findByText('14개');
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

describe('데이터 표준 › 끌어 놓기', () => {
  it('표준 사전 화면에 파일을 끌어 놓으면 넣기 창이 열리고 그 파일을 읽는다', async () => {
    const preview = { ...words, label: '', saved_at: null, headers: ['단어', '약어'], has_header: true, header_line: 1, columns: { name: 0, abbr: 1 }, fields: fields.words, sample: [] };
    const file = { filename: '단어사전.xlsx', selected: 0, sheets: [{ name: 'Sheet1', hidden: false, lines: 2, text: '단어\t약어\n고객\tCUST\n' }] };
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('/file?') ? json(file) : url.endsWith('/preview') ? json(preview)
      : url.includes('/entries') ? json({ total: 0, matched: 0, entries: [] }) : json(state({ words: null }))));
    render(<><StandardsDictionary active onNavigate={() => {}} /><ToastLayer/></>);
    fireEvent.click(await screen.findByRole('button', { name: '단어' }));
    await screen.findByRole('button', { name: /사전 넣기/ });
    fireEvent.drop(document.body, { dataTransfer: { files: [new File(['PK'], '단어사전.xlsx')], types: ['Files'] } });
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText('단어사전.xlsx')).toBeTruthy();
    expect(await within(dialog).findByText('항목 14개')).toBeTruthy();
    expect(within(dialog).getByRole('checkbox', { name: '머리글 줄 있음 (1줄)' })).toBeTruthy();
  });
});

it('용어 원천 오류는 신청 전에 셀 위치를 알리고 열 선택을 고치면 검토 요청을 허용한다', async () => {
  const user = userEvent.setup();
  memoryStorage().set('docops.standards.user', '나');
  const message = '2줄 주문 번호 · 컬럼 누락 · B2';
  const preview = { ...words, kind:'terms', headers:['용어','테이블 수','원천 매핑 현황'], has_header:true,
    fields:[...fields.terms, {key:'table',label:'원천 테이블',required:false}], sample:[] };
  vi.stubGlobal('fetch', vi.fn(async (url:string, init?: RequestInit) => {
    if (url.endsWith('/preview')) {
      const columns = JSON.parse(String(init?.body)).columns ?? {name:0,table:1,sources:2};
      return json({...preview,columns,blocking_error:columns.table == null ? null : message});
    }
    return url.includes('/entries') ? json({total:0,matched:0,entries:[]}) : json(state());
  }));
  render(<StandardsDictionary active onNavigate={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'용어'}));
  await user.click(await screen.findByRole('button',{name:/사전 넣기/}));
  const dialog = within(screen.getByRole('dialog'));
  await user.click(dialog.getByRole('button',{name:'Excel에서 복사해 붙여 넣기'}));
  await user.click(dialog.getByLabelText('표준 용어 사전 표'));
  await user.paste('용어\t테이블 수\t원천 매핑 현황\n주문 번호\t3\tSHOP.ORD.NO');
  expect((await dialog.findByRole('alert')).textContent).toContain(message);
  const submit = dialog.getByRole('button',{name:'검토 요청'});
  expect(submit).toHaveProperty('disabled',true);
  await user.selectOptions(dialog.getByLabelText('원천 테이블 열'),'');
  await waitFor(() => expect(submit).toHaveProperty('disabled',false));
  expect(dialog.queryByRole('alert')).toBeNull();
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
      if (url.endsWith('/proposals')) {
        const body = JSON.parse(String(init?.body));
        puts.push(body);
        if (body.base !== current.fingerprint) return json({ detail: '다른 사람이 먼저 표준 단어 사전을 바꿨습니다(판 ffffffffffff, 가). 화면을 새로 읽은 뒤 다시 저장해 주세요.' }, 409);
        return json({ batch: 12, count: 1 });
      }
      if (url.includes('/entries')) return json({ total: 0, matched: 0, entries: [] });
      return json(state({ words: current }));
    }));
    render(<><StandardsDictionary active onNavigate={() => {}} /><ToastLayer/></>);
    await user.click(await screen.findByRole('button', { name: '단어' }));
    await user.click(await screen.findByRole('button', { name: /Excel 일괄 요청/ }));
    current = theirs;
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Excel에서 복사해 붙여 넣기' }));
    await user.click(within(dialog).getByLabelText('표준 단어 사전 표'));
    await user.paste('단어\t약어\n고객\tCUST');
    await within(dialog).findByText('항목 14개');
    await user.click(within(dialog).getByRole('button', { name: '검토 요청' }));
    expect((await within(dialog).findByRole('alert')).textContent).toContain('다른 사람이 먼저');
    expect(puts[0]).toMatchObject({ base: 'a1b2c3d4e5f6', saved_by: '나' });
    expect(await within(dialog).findByText(/판 ffffffffffff, 가 저장/)).toBeTruthy();
    await user.click(within(dialog).getByRole('button', { name: '검토 요청' }));
    expect(puts[1]).toMatchObject({ base: 'ffffffffffff' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('공유 화면은 업무별 사이드바와 관련 탭만 제공하고 표준 사전에서 시작한다', async () => {
    window.history.replaceState(null, '', '/');
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('/entries') ? json({ total: 0, matched: 0, entries: [] }) : json(state())));
    const user = userEvent.setup();
    render(<StandardsShell />);
    const menu = screen.getByRole('navigation', { name: '데이터 표준 메뉴' });
    expect(within(menu).getAllByRole('link').map(link => link.textContent)).toEqual(['표준 사전', '업무 자료', '용어 생성 및 신청', '승인 관리']);
    expect(screen.queryByRole('link',{name:'용어 신청'})).toBeNull();
    expect(screen.getByRole('button',{name:'용어 신청'})).toBeTruthy();
    expect(await screen.findByRole('region', { name: '표준 용어 사전' })).toBeTruthy();
    const kinds = within(screen.getByRole('group', { name: '사전 선택' })).getAllByRole('button');
    expect(kinds.map(k => k.getAttribute('aria-label'))).toEqual(['용어','단어','도메인']);
    expect(kinds[0].getAttribute('aria-pressed')).toBe('true');
    expect(screen.queryByText('문서함')).toBeNull();
    await user.click(within(menu).getByRole('link', {name:'용어 생성 및 신청'}));
    const tabs=within(screen.getByRole('navigation',{name:'데이터 표준 화면'}));
    expect(tabs.getAllByRole('link').map(link => link.textContent)).toEqual(['원천 마스터','용어 등록 신청','이름 변환']);
    expect(tabs.getByRole('link',{name:'원천 마스터'}).getAttribute('aria-current')).toBe('page');
    expect(screen.getByRole('heading',{level:1,name:'용어 생성 및 신청'})).toBeTruthy();
    await user.click(tabs.getByRole('link', { name: '이름 변환' }));
    expect(window.location.search).toBe('?view=naming');
    expect(await screen.findByRole('button', { name: '약어 만들기' })).toBeTruthy();
    await user.click(within(menu).getByRole('link', {name:'표준 사전'}));
    await user.click(screen.getByRole('link', { name: '용어 점검' }));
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
    render(<><StandardsTerms active onNavigate={() => {}} /><ToastLayer/></>);
    expect(await screen.findByText('14개')).toBeTruthy();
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
    render(<><StandardsTerms active onNavigate={() => {}} /><ToastLayer/></>);
    await screen.findByText('14개');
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
    render(<><StandardsTerms active onNavigate={() => {}} /><ToastLayer/></>);
    await screen.findByText('14개');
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
    render(<><StandardsTerms active onNavigate={() => {}} /><ToastLayer/></>);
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

describe('거버넌스 협업', () => {
  it('검토자가 선택한 후보만 키와 함께 보내고 관리자 키를 기억하지 않는다', async () => {
    window.history.replaceState(null, '', '/?view=candidates');
    const user = userEvent.setup();
    const storage = memoryStorage();
    const batch = {id: 42, kind:'words', count:2, additions:2, edits:0, deletions:0, warnings:0, author:'신청자', label:'묶음'};
    const items = ['고객','번호'].map((name, i) => ({id:i+1, batch:42, kind:'words', name, action:'add', before:null, after:{name}, warnings:[]}));
    const fetchMock = vi.fn(async (url:string, init?: RequestInit) => {
      if (url.endsWith('/batches')) return json([batch]);
      if (url.includes('/changes?')) return json({total:2,items});
      if (url.endsWith('/review/impact')) return json({terms:[],domains:[],choices:{},version:'v1'});
      if (url.endsWith('/review') && init?.method === 'POST') return json({count:1});
      return json({});
    });
    vi.stubGlobal('fetch',fetchMock);
    render(<StandardsShell/>);
    await user.click(await screen.findByLabelText('번호 선택'));
    await user.click(screen.getByRole('button',{name:'선택 1건 처리'}));
    const dialog = within(screen.getByRole('dialog'));
    await user.type(dialog.getByLabelText('관리자 이름'),'검토자');
    await user.type(dialog.getByLabelText('관리자 키'),'test-key');
    expect((dialog.getByRole('button',{name:'반려'}) as HTMLButtonElement).disabled).toBe(true);
    await user.click(dialog.getByRole('button',{name:'승인하고 반영'}));
    expect(await screen.findByText(/1건을 승인했습니다/)).toBeTruthy();
    const review = fetchMock.mock.calls.find(([url]) => url.endsWith('/review'))![1]!;
    expect(review.headers).toMatchObject({'X-Standards-Key':'test-key'});
    expect(JSON.parse(String(review.body))).toEqual({impact:'v1',replacements:{},batch:42, ids:[2], reviewer:'검토자', note:'', decision:'approved'});
    expect([...storage.values()]).not.toContain('test-key');
    window.history.replaceState(null, '', '/');
  });

  it('요청이 하나면 목록에서 바로 전체를 처리하고 관리자 키 칸에서 Enter로 승인한다', async () => {
    window.history.replaceState(null, '', '/?view=candidates');
    const user = userEvent.setup();
    const batch = {id: 7, kind:'terms', count:3329, additions:3329, edits:0, deletions:0, warnings:0, author:'신청자', label:'일괄'};
    const items = [{id:1, batch:7, kind:'terms', name:'고객', action:'add', before:null, after:{name:'고객'}, warnings:[]}];
    const fetchMock = vi.fn(async (url:string, init?: RequestInit) => {
      if (url.endsWith('/batches')) return json([batch]);
      if (url.includes('/changes?')) return json({total:3329,items});
      if (url.endsWith('/review/impact')) return json({terms:[],domains:[],choices:{},version:'v1'});
      if (url.endsWith('/review') && init?.method === 'POST') return json({count:3329});
      return json({});
    });
    vi.stubGlobal('fetch',fetchMock);
    render(<StandardsShell/>);
    await user.click(await screen.findByRole('button',{name:'요청 #7 전체 3,329건 처리'}));
    const dialog = within(screen.getByRole('dialog'));
    await user.type(dialog.getByLabelText('관리자 이름'),'검토자');
    await user.type(dialog.getByLabelText('관리자 키'),'test-key');
    await waitFor(() => expect((dialog.getByRole('button',{name:'승인하고 반영'}) as HTMLButtonElement).disabled).toBe(false));
    await user.keyboard('{Enter}');
    expect(await screen.findByText(/3,329건을 승인했습니다/)).toBeTruthy();
    const review = fetchMock.mock.calls.find(([url]) => url.endsWith('/review'))![1]!;
    expect(JSON.parse(String(review.body))).toMatchObject({batch:7, all_pending:3329, decision:'approved'});
    window.history.replaceState(null, '', '/');
  });

  it('원천 매핑 현황은 사전과 근거만 보이고 생성 모델은 부르지 않는다', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null,'','/?view=mapping');
    const requests: Record<string, unknown>[] = [];
    const row = {line:1,column:'CUST_NO',name:'고객번호',abbr:'CUST_NO',basis:'단어 조합',sample:'',candidates:[],area:'판매',table:'ORD',system:'SHOP'};
    vi.stubGlobal('fetch',vi.fn(async (url:string, init?:RequestInit) => {
      if (url.endsWith('/sources')) return json({sources:[{id:3,domain:'판매',format:'txt',title:'업무'}],connected:true});
      if (url.endsWith('/designs/master')) return json({design:1});
      if (url.endsWith('/designs')) return json([]);
      if (url.includes('/designs/1?')) return json({
        design:{id:1,area:'',total:1,revision:1}, counts:{ready:1},systems:{SHOP:1},matched:1,ready:1,empty:0,
        rows:[{...row,version:1,state:'ready'}]});
      if (url.endsWith('/advice')) {
        const input = JSON.parse(String(init?.body));
        requests.push(input);
        return json({...row,hits:[{id:1,body:'고객번호',location:'2쪽',title:'설명서'}],suggestion:null});
      }
      return json(state());
    }));
    render(<StandardsShell/>);
    expect(screen.queryByRole('button',{name:/AI 제안/})).toBeNull();
    const column = await screen.findByRole('button',{name:/CUST_NO/});
    await waitFor(()=>expect(column).toHaveProperty('disabled',false));
    await user.click(column);
    await screen.findByText('설명서');
    expect(requests).toEqual([expect.objectContaining({generate:false,domain:'판매'})]);
    expect(screen.queryByRole('button',{name:'AI 이름 제안'})).toBeNull();
    window.history.replaceState(null,'','/');
  });
});

describe('데이터 표준 문서 대조와 이름 변환', () => {
  it('근거 주소를 열면 인용 행으로 가고, 같은 식별자를 눌러 연결 문서와 원래 시트 사이를 이동한다', async () => {
    window.history.replaceState(null,'','/?view=evidence&source=7&passage=13');
    const user = userEvent.setup();
    const source = {id:7, title:'설비.xlsx', domain:'설비', folder:'업무/원천', format:'xlsx', size:100, links:0, pages:0, created:''};
    const memo = {...source,id:9,title:'인터뷰.txt',folder:'인터뷰',format:'txt'};
    let saved = false;
    const drawn: string[] = [];
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      if (url.endsWith('/sources')) return json({sources:[source,memo],connected:false});
      if (url.includes('/7/sheet?')) {
        const params = new URLSearchParams(url.split('?')[1]);
        drawn.push(params.get('sheet') + '!' + params.get('cell'));
        return json({kind:'sheet', sheets:['표지','원천'], sheet:params.get('sheet') ?? '표지', first_row:95, cell:params.get('cell'), columns:['A'],
          rows:[['기타'],['기타'],['EQNO'],['기타']]});
      }
      if (url.endsWith('/7/reader?passage=13')) return json({item:source,focus:{location:'원천 · 97~102행',body:'EQNO'},
        sheets:[{name:'표지',rows:[['제목']]},{name:'원천',rows:Array.from({length:102},(_,i) => [i===96?'EQNO':'기타'])}]});
      if (url.endsWith('/9/reader?passage=14')) return json({item:memo,focus:{location:'1~1줄',body:'EQNO는 설비 번호'},
        sheets:[{name:'인터뷰',rows:[['EQNO는 설비 번호']]}]});
      if (url.endsWith('/7/links') && options?.method === 'POST') {
        expect(JSON.parse(String(options.body))).toEqual({target:9,enabled:true});
        saved = true;
        return json({saved});
      }
      if (url.includes('/7/links?')) return json([{...memo,saved,matches:[{token:'EQNO',passage:14,location:'1~1줄'}]}]);
      if (url.includes('/9/links?')) return json([{...source,saved,matches:[]}]);
      throw Error(url);
    });
    vi.stubGlobal('fetch',fetchMock);
    render(<StandardsShell/>);
    const first = within(await screen.findByRole('dialog',{name:'설비.xlsx'}));
    expect(await first.findByRole('cell',{name:'EQNO'})).toBeTruthy();
    expect(drawn).toEqual(['원천!A97']);
    expect(first.getByText('XLSX · 서식·도형 재현')).toBeTruthy();
    await user.click(first.getByText('읽은 글'));
    expect(first.getByLabelText('시트 선택')).toHaveProperty('value','1');
    expect(first.getByRole('cell',{name:'EQNO'}).closest('tr')?.className).toBe('is-cited');
    await user.click(await first.findByRole('button',{name:'연결 저장'}));
    await first.findByRole('button',{name:'연결 해제'});
    await user.click(first.getByRole('button',{name:'EQNO'}));
    const second = within(await screen.findByRole('dialog',{name:'인터뷰.txt'}));
    expect(second.getByRole('link',{name:'새 탭에서 원문 열기'}).getAttribute('href')).toBe('/?view=evidence&source=9&passage=14');
    expect(second.getByRole('link',{name:'원본 내려받기'}).getAttribute('href')).toBe('/api/standards/sources/9/original');
    expect(second.getByRole('table').textContent).toContain('EQNO는 설비 번호');
    await user.click(second.getByRole('button',{name:'이전 문서'}));
    expect(await screen.findByRole('dialog',{name:'설비.xlsx'})).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText('자료 본문'));
    await user.keyboard('{Escape}');
    expect(window.location.search).toBe('?view=evidence');
    expect(screen.getByRole('button',{name:'설비.xlsx'})).toBeTruthy();
    window.history.replaceState(null,'','/');
  });

  it('PDF 인용은 원문과 대조의 원본 보기처럼 그 쪽 그림 위에 인용 첫 줄을 칠하고, 끄면 브라우저 PDF 보기로 연다', async () => {
    window.history.replaceState(null,'','/?view=evidence&source=5&passage=8');
    const user = userEvent.setup();
    const pdf = {id:5, title:'정의서.pdf', domain:'설비', folder:'정의서', format:'pdf', size:900, links:0, pages:3, created:'', bytes:2048, error:''};
    const finds: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      if (url.endsWith('/sources')) return json({sources:[pdf],folders:[],connected:false});
      if (url.endsWith('/5/reader?passage=8')) return json({item:pdf,focus:{location:'2쪽',body:'2쪽 본문'},sheets:[]});
      if (url.includes('/5/pages/2/find?')) {
        finds.push(new URLSearchParams(url.split('?')[1]).toString());
        return json({page:2,pages:3,hits:[[[0.1,0.2,0.4,0.25]]],more:false});
      }
      if (url.includes('/5/links')) return json([]);
      throw Error(url);
    }));
    render(<StandardsShell/>);
    const dialog = within(await screen.findByRole('dialog',{name:'정의서.pdf'}));
    expect(dialog.getByText('2 / 3쪽')).toBeTruthy();
    await user.type(dialog.getByLabelText('쪽 안에서 찾아 칠하기'),'설비 자산 번호{Enter}');
    expect((await dialog.findByAltText('원본 2쪽')).getAttribute('src')).toBe('/api/standards/sources/5/pages/2');
    expect(await dialog.findByText('이 쪽에서 1곳을 칠했습니다.')).toBeTruthy();
    expect(finds).toEqual(['text=%EC%84%A4%EB%B9%84+%EC%9E%90%EC%82%B0+%EB%B2%88%ED%98%B8&ignore_spaces=true']);
    await user.click(dialog.getByRole('button',{name:'칠하기 끄기'}));
    expect(dialog.getByTitle('PDF 원문').getAttribute('src')).toBe('/api/standards/sources/5/original?inline=true#page=2&view=FitH&toolbar=0');
    window.history.replaceState(null,'','/');
  });

  it('폴더 업로드는 사용자가 등록을 눌러야 시작하고 상대 폴더와 원본 바이트를 보낸다', async () => {
    window.history.replaceState(null,'','/?view=evidence');
    const user = userEvent.setup();
    const post = vi.fn();
    vi.stubGlobal('fetch',vi.fn(async (url:string,init?:RequestInit) => {
      if (init?.method === 'POST') {post(url,init);return json({duplicate:false,size:4,empty:0});}
      return json({sources:[],connected:false});
    }));
    render(<StandardsShell/>);
    await user.click(screen.getByRole('button',{name:'파일 올리기'}));
    const dialog = within(screen.getByRole('dialog'));
    await user.type(dialog.getByLabelText('저장할 폴더'),'설비');
    await user.click(dialog.getByText('폴더째 올리기'));
    const file = new File(['EQNO'],'원천.txt');
    Object.defineProperty(file,'webkitRelativePath',{value:'자료/인터뷰/원천.txt'});
    await user.upload(dialog.getByLabelText(/폴더 선택/),file);
    expect(post).not.toHaveBeenCalled();
    await user.click(dialog.getByRole('button',{name:'올리기'}));
    await screen.findByText(/1건 저장/);
    const [url,options] = post.mock.calls[0];
    expect(new URL(url,location.href).searchParams.get('folder')).toBe('자료/인터뷰');
    expect(options.headers['Content-Type']).toBe('application/octet-stream');
    expect(new TextDecoder().decode(options.body)).toBe('EQNO');
    window.history.replaceState(null,'','/');
  });

  it('사전 행의 이력 버튼으로 이름을 검색하고 전체 보기로 전환할 수 있다', async () => {
    const user = userEvent.setup();
    const navigate = vi.fn();
    vi.stubGlobal('fetch',vi.fn(async (url: string) => url.includes('/entries') ?
      json({entries:[{line:2,name:'고객',abbr:'CUST'}],matched:1,total:1}) : url.includes('/changes?') ?
      json({total:0,items:[]}) : json(state())));
    render(<><StandardsDictionary active onNavigate={navigate}/><ToastLayer/></>);
    await user.click(await screen.findByRole('button',{name:'단어'}));
    await user.click(await screen.findByRole('button',{name:'고객 이력'}));
    const dialog = within(screen.getByRole('dialog',{name:'변경 이력'}));
    expect(dialog.getByLabelText('변경 항목 검색')).toHaveProperty('value','고객');
    await user.click(dialog.getByRole('link',{name:'전체 화면'}));
    expect(navigate).toHaveBeenCalledWith({page:'changes'});
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('사전에서 단어를 눌러 한글명을 이어 붙이고 계산한 약어를 복사한다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch',vi.fn(async (url: string,init?:RequestInit) => {
      if (url.includes('/entries')) return json({entries:[{line:2,name:'고객',abbr:'CUST'},{line:3,name:'번호',abbr:'NO'}]});
      if (url.endsWith('/abbreviate')) {
        const {text,has_header} = JSON.parse(String(init!.body));
        expect(has_header).toBe(false);
        return json({...named,rows:text === '고객 번호' ? [named.rows[0]] : [row(1,'고객','CUST',[piece('고객','CUST')])]});
      }
      return json(state());
    }));
    render(<><StandardsNaming active onNavigate={() => {}}/><ToastLayer/></>);
    await user.click(await screen.findByRole('button',{name:/고객.*CUST/}));
    await user.click(screen.getByRole('button',{name:/번호.*NO/}));
    expect(screen.getByLabelText('한글명')).toHaveProperty('value','고객 번호');
    await user.click(await screen.findByRole('button',{name:'결과 복사'}));
    expect(await navigator.clipboard.readText()).toBe('CUST_NO');
  });
});

describe('원천별 용어와 연쇄 반영', () => {
  it('승인 단어의 계산 결과와 두 원천을 한 신청으로 묶는다', async () => {
    const user = userEvent.setup();
    const requests: {text:string;mode:string}[] = [];
    vi.stubGlobal('fetch',vi.fn(async (url:string, init?:RequestInit) => {
      if (url.includes('/compose?')) return json({name:'고객 명',words:'고객+명',abbr:'CU_NM',english:'Customer Name',classifier:true,domains:['명 V50'],unknown:[]});
      if (url.endsWith('/proposals')) {requests.push(JSON.parse(String(init?.body)));return json({count:1,batch:12});}
      if (url.endsWith('/batches')) return json([]);
      return json(state());
    }));
    render(<><StandardsDictionary active onNavigate={() => {}}/><ToastLayer/></>);
    await user.click(await screen.findByRole('button',{name:'용어 신청'}));
    expect(await screen.findByRole('dialog',{name:'용어 신청'})).toBeTruthy();
    await user.type(await screen.findByLabelText('단어 조합'),'고객+명');
    await user.click(await screen.findByRole('button',{name:'조합 결과 넣기'}));
    await user.click(await screen.findByRole('button',{name:'명 V50'}));
    await user.click(screen.getByRole('button',{name:/원천 추가/}));
    for (const i of [1,2]) {
      await user.type(screen.getByLabelText('시스템 '+i),'SHOP');
      await user.type(screen.getByLabelText('테이블 '+i),'TABLE'+i);
      await user.type(screen.getByLabelText('컬럼 '+i),'NM');
    }
    await user.type(screen.getByLabelText('요청자 *'),'담당자');
    await user.click(screen.getByRole('button',{name:'용어 신청하기'}));
    await screen.findByText(/요청 #12/);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('link',{name:'내 신청 보기'}).getAttribute('href')).toContain('batch=12');
    expect(requests).toHaveLength(1);
    expect(requests[0].mode).toBe('add');
    expect(requests[0].text).toContain('고객+명\t명 V50\tCU_NM\tCustomer Name');
    expect(requests[0].text).toContain('SHOP.TABLE1.NM, SHOP.TABLE2.NM');
  });

  it('도메인 삭제 시 연결된 모든 용어에 대체 규격을 지정해야 승인된다',async () => {
    window.history.replaceState(null,'','/?view=candidates');
    const user = userEvent.setup();
    const batch = {id:43,kind:'domains',count:1,additions:0,edits:0,deletions:1,warnings:0,author:'신청자'};
    const terms = [3,6].map(line => ({before:{name:'고객 명',line,domain:'명 V10'},after:{name:'고객 명',line,domain:''},group:'명 V10'}));
    const fetcher = vi.fn(async (url:string,_init?:RequestInit) => {
      if(url.endsWith('/batches')) return json([batch]);
      if(url.includes('/changes?')) return json({total:1,items:[{id:9,batch:43,name:'명',kind:'domains',action:'delete',before:{name:'명',domain:'V10'},warnings:[]}]});
      if(url.endsWith('/review/impact')) return json({terms,domains:[],choices:{'명 V10':['명 V20','명 V50']},version:'v2'});
      return json({});
    });
    vi.stubGlobal('fetch',fetcher);
    render(<StandardsShell/>);
    await user.click(await screen.findByLabelText('명 선택'));
    await user.click(screen.getByRole('button',{name:'선택 1건 처리'}));
    const dialog = within(screen.getByRole('dialog'));
    await user.type(dialog.getByLabelText('관리자 이름'),'관리자');
    await user.type(dialog.getByLabelText('관리자 키'),'test');
    const submit = dialog.getByRole('button',{name:'승인하고 반영'}) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await user.selectOptions(dialog.getByRole('combobox',{name:/일괄 지정/}),'명 V20');
    await user.selectOptions(dialog.getAllByRole('combobox')[2],'명 V50');
    await user.click(submit);
    const review = fetcher.mock.calls.find(([url]) => url.endsWith('/review'))!;
    expect(JSON.parse(String(review[1]?.body))).toMatchObject({impact:'v2',replacements:{3:'명 V20',6:'명 V50'}});
    window.history.replaceState(null,'','/');
  });
});

it('같은 이름의 용어를 원천별로 펼치고 구성 단어와 정의를 읽는다', async () => {
  const user = userEvent.setup();
  const terms = {...words,kind:'terms' as const,count:2,issues:[],issue_counts:{}};
  const entries = ['SHOP','BILL'].map((system,i) => ({line:i+2,name:'고객 명',abbr:'CU_NM',description:system+' 정의',
    parts:[{name:'명',classifier:'Y',abbr:'NM',description:'대상의 이름'}],sources:[{system,table:'T',column:'NM'}]}));
  vi.stubGlobal('fetch',vi.fn(async (url:string) => url.includes('/entries?') ? json({total:2,matched:url.includes('system=BILL') ? 1 : 2,systems:{SHOP:1,BILL:1},
    entries:url.includes('system=BILL') ? entries.slice(1) : entries}) : json(state({terms}))));
  render(<><StandardsDictionary active onNavigate={()=>{}}/><ToastLayer/></>);
  await screen.findByRole('button',{name:'BILL.T.NM 관계 보기'});
  await user.click(screen.getAllByRole('button',{name:'고객 명'})[1]);
  const details=within(screen.getByText('대상의 이름').closest('.gov-term-detail') as HTMLElement);
  expect(details.getByText('BILL 정의')).toBeTruthy();
  expect(screen.getByLabelText('2행 용어 설명').textContent).toBe('SHOP 정의');
  expect(screen.getByText('대상의 이름')).toBeTruthy();
  expect(details.queryByText('SHOP 정의')).toBeNull();
  await user.click(screen.getByRole('button',{name:'같은 이름으로 새 용어 신청'}));
  const copy = within(screen.getByRole('dialog'));
  expect(copy.getByLabelText('용어명 *')).toHaveProperty('value','고객 명');
  expect(copy.getByLabelText('영문 약어')).toHaveProperty('value','CU_NM');
  expect(copy.getByLabelText('시스템 1')).toHaveProperty('value','');
  expect(copy.getByLabelText('용어 설명')).toHaveProperty('value','');
  await user.click(copy.getByRole('button',{name:'취소'}));
  await user.click(screen.getByRole('button',{name:'이 용어에 원천 추가'}));
  const edit = within(screen.getByRole('dialog'));
  expect(edit.getByLabelText('시스템 1')).toHaveProperty('value','BILL');
  expect(edit.getByLabelText('시스템 2')).toHaveProperty('value','');
  await user.click(edit.getByRole('button',{name:'취소'}));
  await user.selectOptions(screen.getByRole('combobox',{name:'원천 시스템 필터'}),'BILL');
  await screen.findByRole('button',{name:'BILL.T.NM 관계 보기'});
  expect(screen.queryByText('SHOP.T.NM')).toBeNull();
});

it('단어 가져오기에서 DEL_YN 보관 규칙을 알리고 선택한 검토 문구만 뺀다',async () => {
  const user = userEvent.setup();
  memoryStorage().set('docops.standards.user','담당자');
  const cleanup = {line:3,prefix:'(검토 요청)',before:'(검토 요청) 명칭',after:'명칭'};
  const preview = {...words,headers:['삭제여부','단어','정의'],has_header:true,columns:{name:1,description:2},fields:fields.words,
    sample:[],deleted:1,cleanups:[cleanup]};
  const fetcher = vi.fn(async (url:string,_init?:RequestInit) => {
    if (url.endsWith('/preview')) return json(preview);
    if (url.endsWith('/ai/status')) return json({configured:true});
    if (url.endsWith('/proposals')) return json({batch:1,count:1});
    if (url.includes('/entries?')) return json({entries:[],matched:0,total:0});
    return json(state());
  });
  vi.stubGlobal('fetch',fetcher);
  render(<><StandardsDictionary active onNavigate={()=>{}}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button',{name:'단어'}));
  await user.click(screen.getByRole('button',{name:'Excel 일괄 요청'}));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(/DEL_YN\(삭제여부\)이 Y인 행은 삭제 상태로 보관/)).toBeTruthy();
  await user.click(dialog.getByRole('button',{name:'Excel에서 복사해 붙여 넣기'}));
  await user.click(dialog.getByLabelText('표준 단어 사전 표'));
  await user.paste('삭제여부\t단어\t정의\nY\t고객\t제외\nN\t명\t(검토 요청) 명칭');
  await dialog.findByText('DEL_YN Y · 1행은 삭제 상태로 보관');
  await user.click(dialog.getByRole('checkbox',{name:/3행.*규칙/}));
  await user.click(dialog.getByRole('button',{name:'검토 요청'}));
  const payload = fetcher.mock.calls.find(([url])=>url.endsWith('/proposals'))![1];
  expect(JSON.parse(String(payload?.body)).prefixes).toEqual({'3':'(검토 요청)'});
  expect(fetcher.mock.calls.some(([url])=>url.includes('/inspect?'))).toBe(false);
});

it('승인 대기를 용어·단어·도메인 탭으로 나눠 보고 탭마다 신청을 검토한다',async () => {
  window.history.replaceState(null,'','/?view=candidates');
  const user = userEvent.setup();
  const batches = [{id:3,author:'정비팀',count:1,kind:'terms',label:'접수 등록'},{id:4,author:'표준팀',count:1,kind:'domains',label:'규격 정리'}];
  const items = [
    {id:10,batch:3,kind:'terms',author:'정비팀',name:'설비 번호',action:'add',warnings:[],label:'신규 설비를 구별',
      after:{name:'설비 번호',abbr:'EQ_NO',description:'장비에 부여한 일련번호',sources:[{system:'SHOP',table:'ASSETS',column:'EQ_NO'}]}},
    {id:11,batch:4,kind:'domains',author:'표준팀',name:'번호',action:'delete',linked_terms:3,warnings:[],before:{name:'번호',domain:'V10'}},
  ];
  const api = vi.fn(async (url:string) => {
    if (url.endsWith('/batches')) return json(batches);
    if (url.includes('/changes?')) {
      const kind = new URL(url,'http://x').searchParams.get('kind');
      const shown = items.filter(item => !kind || item.kind === kind);
      return json({total:shown.length,items:shown});
    }
    if (url.endsWith('/review/impact')) return json({terms:[],domains:[],choices:{},version:'v'});
    return json({configured:false});
  });
  vi.stubGlobal('fetch',api);
  render(<StandardsShell/>);
  const origin = await screen.findByRole('button',{name:/EQ_NO SHOP.ASSETS/});
  expect(origin.closest('table')?.classList.contains('mapping-grid')).toBe(true);
  const menu = within(screen.getByRole('navigation',{name:'데이터 표준 메뉴'}));
  expect(menu.getByRole('link',{name:/승인 관리/}).querySelector('.std-nav-count')?.getAttribute('aria-label')).toBe('승인 대기 2건');
  expect(screen.getByRole('button',{name:/용어 신청/}).getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('button',{name:/단어 신청/}).textContent).toContain('0');
  expect(screen.queryByText('번호')).toBeNull();
  const headers = screen.getAllByRole('columnheader').map(th => th.textContent?.replace(/필터.*$/, '').trim());
  expect(headers.slice(1,15)).toEqual(['행','원천 컬럼','상태','용어','변경 내용','용어 설명','영문 컬럼명 / 약어','도메인','원천 시스템','원천 테이블','단어 조합','추천 근거','자료형','스키마']);
  expect(headers.slice(15)).toEqual(['기존 한글명','영문명','비교','확인 사항','요청자','처리']);
  expect(origin.closest('tr')?.cells[7].textContent).toBe('EQ_NO');
  expect(origin.closest('tr')?.cells[9].textContent).toBe('SHOP');
  expect(origin.closest('tr')?.cells[10].textContent).toBe('ASSETS');
  expect(screen.getByText('장비에 부여한 일련번호').className).toBe('std-clamp');
  expect(screen.getByText('사전·직접 입력')).toBeTruthy();
  expect(screen.getByText('겹치는 승인 용어 없음')).toBeTruthy();
  await user.click(origin);
  expect(screen.getByText('원천 1개')).toBeTruthy();
  await user.click(origin);
  expect(screen.getByRole('button',{name:/AI 검토/})).toHaveProperty('disabled',true);
  expect(screen.getByRole('button',{name:/AI 검토/}).dataset.tip).toContain('생성 모델 미설정');
  expect(screen.getByRole('link',{name:/AI 꺼짐 · 생성 모델 미설정/}).getAttribute('href')).toContain('view=models&tab=chat');
  expect(screen.queryAllByText(/생성 모델 미설정/)).toHaveLength(0);
  await user.click(screen.getByRole('button',{name:/도메인 신청/}));
  expect(await screen.findByText('연결 용어 3건')).toBeTruthy();
  expect(screen.queryByText('SHOP.ASSETS')).toBeNull();
  expect(new URL(api.mock.calls.map(([url]) => url).filter(url => url.includes('/changes?')).at(-1)!,'http://x').searchParams.get('kind')).toBe('domains');
  await user.click(screen.getByRole('button',{name:'번호 검토'}));
  expect(await screen.findByRole('dialog',{name:/번호 · 삭제 검토/})).toBeTruthy();
  window.history.replaceState(null,'','/');
});

it('관계 탐색에서 동명 항목을 구분하고 적용 규격에서 이전 용어로 돌아온다', async () => {
  const {default: Explorer} = await import('../standards/RelationExplorer');
  const user = userEvent.setup();
  const term = {kind:'terms',line:2,label:'고장 코드',version:'t1',meta:'MNT',entry:{name:'고장 코드',id:'F001',line:2}};
  const domain = {kind:'domains',line:9,label:'코드 V8',version:'d1',via:'적용 도메인',meta:''};
  vi.stubGlobal('fetch',vi.fn(async (url:string) => {
    if (url.endsWith('/sources')) return json({sources:[],connected:false});
    if (url.includes('kind=domains')) {
      expect(url).toContain('version=d1');
      return json({focus:domain,nodes:[{...term,via:'사용 용어'}],hits:[]});
    }
    return json({focus:term,nodes:[domain,{...term,line:4,meta:'LAB',via:'동명 용어',description:'시험 중단 사유'}],hits:[]});
  }));
  render(<Explorer start={{kind:'terms',line:2}} close={vi.fn()}/>);
  expect(await screen.findByText(/시험 중단 사유/)).toBeTruthy();
  await user.click(screen.getByRole('button',{name:'적용 도메인 코드 V8'}));
  expect(await screen.findByText('변경 영향 범위')).toBeTruthy();
  await user.click(screen.getByRole('button',{name:'이전 관계'}));
  await user.click(await screen.findByRole('button',{name:'수정 요청'}));
  const id = await screen.findByRole('textbox',{name:/용어 ID/});
  expect(id).toHaveProperty('readOnly',true);
  expect(screen.getByLabelText('용어명 *')).toHaveProperty('required',true);
  await user.click(screen.getByRole('button',{name:'ID 수정 허용'}));
  await user.type(id,'3');
  await user.click(screen.getByRole('button',{name:'취소'}));
  await user.click(screen.getByRole('button',{name:'계속 작성'}));
  expect(screen.getByRole('textbox',{name:/용어 ID/})).toHaveProperty('value','F0013');
});

it('나란히 보기에서 MD의 원천 경로에 맞는 엑셀 행과 열을 강조하고 다른 일치 위치로 옮긴다', async () => {
  const {default: Reader} = await import('../standards/DocumentReader');
  const user = userEvent.setup();
  const md = {id:10,title:'인터뷰.md',format:'md',domain:'정비',folder:'현장',created:'',pages:0};
  const sheet = {...md,id:11,title:'정의서.xlsx',format:'xlsx'};
  const quote = '설비의 **MNT.REPAIR.FAULT_CD**를 확인';
  const rows = [['시스템','테이블','컬럼'],['MNT','INSPECTION','FAULT_CD'],['MNT','REPAIR','FAULT_CD']];
  vi.stubGlobal('fetch',vi.fn(async (url:string) => {
    if (url.endsWith('/10/reader')) return json({item:md,focus:null,sheets:[{name:'본문',rows:[['# 정비'],[quote],['MNT.INSPECTION.FAULT_CD 점검 결과']]}]});
    if (url.includes('/10/links?')) return json([{...sheet,matches:[{token:'FAULT_CD',passage:4,location:'원천 · 1~3행',origin_location:'1~2줄'}]}]);
    if (url.endsWith('/11/reader?passage=4')) return json({item:sheet,focus:{location:'원천 · 1~3행',body:''},sheets:[{name:'원천',rows}]});
    if (url.includes('/11/sheet?')) return json({kind:'sheet',sheets:['원천'],sheet:'원천',columns:['A','B','C'],rows,first_row:1,
      cell:new URLSearchParams(url.split('?')[1]).get('cell')});
    throw Error(url);
  }));
  render(<Reader target={{source:10}} close={vi.fn()}/>);
  const search = await screen.findByLabelText('비교할 문서 검색');
  await user.type(search,'정의서');
  const fold = screen.getByRole('button',{name:'비교할 문서 접기'});
  await user.click(fold);
  expect(fold.getAttribute('aria-expanded')).toBe('false');
  expect(screen.queryByRole('complementary',{name:'비교할 문서'})).toBeNull();
  await user.click(screen.getByRole('button',{name:'비교할 문서 열기'}));
  expect(screen.getByLabelText('비교할 문서 검색')).toHaveProperty('value','정의서');
  const list = screen.getByRole('separator',{name:'비교할 문서 너비'});
  fireEvent.keyDown(list,{key:'ArrowLeft'});
  expect(list.getAttribute('aria-valuenow')).toBe('339');
  await user.click(fold);
  expect(screen.queryByRole('separator',{name:'비교할 문서 너비'})).toBeNull();
  await user.click(screen.getByRole('button',{name:'비교할 문서 열기'}));
  await user.click(await screen.findByRole('button',{name:'정의서.xlsx 나란히 보기'}));
  const between = screen.getByRole('separator',{name:'두 문서 너비'});
  between.setPointerCapture = vi.fn();between.hasPointerCapture = () => true;
  between.parentElement!.getBoundingClientRect = () => ({left:0,right:1000,width:1000}) as DOMRect;
  fireEvent.pointerMove(between,{clientX:300});
  expect(between.getAttribute('aria-valuenow')).toBe('30');
  fireEvent.pointerMove(between,{clientX:5});
  expect(between.getAttribute('aria-valuenow')).toBe('20');
  fireEvent.doubleClick(between);
  expect(between.getAttribute('aria-valuenow')).toBe('50');
  const cell = await screen.findByLabelText('원본 셀 주소');
  expect(cell).toHaveProperty('value','C3');
  expect(screen.getByLabelText('기준').querySelector('.is-cited mark')?.textContent).toBe('FAULT_CD');
  expect(screen.getByLabelText('비교').querySelectorAll('td[data-spotlight]')).toHaveLength(3);
  expect(screen.getByLabelText('기준').textContent).toContain('2줄');
  await user.click(screen.getByRole('button',{name:'기준 다음 위치'}));
  await waitFor(()=>expect(screen.getByLabelText('원본 셀 주소')).toHaveProperty('value','C2'));
  await user.click(screen.getByRole('button',{name:'기준 이전 위치'}));
  await waitFor(()=>expect(screen.getByLabelText('원본 셀 주소')).toHaveProperty('value','C3'));
  await user.click(screen.getByRole('button',{name:'비교 다음 위치'}));
  await waitFor(()=>expect(screen.getByLabelText('원본 셀 주소')).toHaveProperty('value','C2'));
  await user.click(screen.getByRole('button',{name:'비교 닫기'}));
  await user.click(screen.getByRole('button',{name:'Markdown 원문'}));
  expect(screen.getByText(quote)).toBeTruthy();
});

it('폴더가 다른 미연결 문서를 먼저 비교하고 화면에서 선택한 쌍만 연결하거나 해제한다', async () => {
  window.history.replaceState(null,'','/?view=evidence');
  const user = userEvent.setup();
  const memo = {id:1,title:'인수인계.txt',format:'txt',domain:'설비',folder:'',created:'',size:50,pages:0};
  const note = {...memo,id:2,title:'점검.md',format:'md',folder:'현장'};
  const extra = {...memo,id:3,title:'제외.txt'};
  const files = [memo,note,extra];
  const writes:unknown[] = [];
  let saved = false;
  vi.stubGlobal('fetch',vi.fn(async (url:string,options?:RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:files,connected:false});
    if (url.endsWith('/1/links') && options?.method === 'POST') {
      const body = JSON.parse(String(options.body));
      writes.push(body);
      if (writes.length === 1) return json({detail:'다시 저장해 주세요.'},409);
      saved = body.enabled;
      return json({saved});
    }
    if (url.includes('/1/links?')) return json([{...note,saved,matches:[]},{...extra,saved:false,matches:[]}]);
    const item = files.find(i => url.endsWith('/'+i.id+'/reader'));
    if (item) return json({item,focus:null,sheets:[{name:'본문',rows:[[item.title+'의 내용']]}]});
    throw Error(url);
  }));
  render(<StandardsShell/>);
  const click = async (name:string) => user.click(await screen.findByRole('button',{name}));
  await user.click(await screen.findByLabelText('인수인계.txt 선택'));
  expect(screen.getByRole('button',{name:'나란히 보기'})).toHaveProperty('disabled',true);
  await click('폴더 모두 펼치기');
  await user.click(screen.getByLabelText('트리에서 점검.md 선택'));
  expect(screen.getByLabelText('제외.txt 선택')).toHaveProperty('disabled',false);
  await click('나란히 보기');
  expect((await screen.findByLabelText('비교')).textContent).toContain('점검.md의 내용');
  const left = within(screen.getByLabelText('기준'));
  await user.type(left.getByLabelText('문서 안에서 찾기'),'인수');
  await click('비교 자료 변경');
  await user.keyboard('{Escape}');
  expect(screen.getByLabelText('비교').textContent).toContain('점검.md의 내용');
  await click('비교 자료 변경');
  await click('제외.txt 나란히 보기');
  expect(screen.getByLabelText('제외.txt 선택')).toHaveProperty('checked',true);
  expect(screen.getByLabelText('트리에서 점검.md 선택')).toHaveProperty('checked',false);
  expect((await screen.findByLabelText('비교')).textContent).toContain('제외.txt의 내용');
  expect(within(screen.getByLabelText('기준')).getByLabelText('문서 안에서 찾기')).toHaveProperty('value','인수');
  await click('비교 닫기');
  await user.click(screen.getByRole('button',{name:/미연결 2/}));
  await user.type(screen.getByLabelText('비교할 문서 검색'),'현장');
  expect(screen.queryByRole('button',{name:'제외.txt 나란히 보기'})).toBeNull();
  await click('점검.md 나란히 보기');
  expect(writes).toEqual([]);
  await click('두 문서 연결');
  await screen.findByRole('alert');
  await click('두 문서 연결');
  await screen.findByText('연결됨');
  await click('비교 닫기');
  await click('점검.md 나란히 보기');
  await click('연결 해제');
  await screen.findByRole('button',{name:'두 문서 연결'});
  expect(writes).toEqual([{target:2,enabled:true},{target:2,enabled:true},{target:2,enabled:false}]);
  await user.keyboard('{Escape}');
  await click('선택 해제');
  expect(screen.getByLabelText('인수인계.txt 선택')).toHaveProperty('checked',false);
  window.history.replaceState(null,'','/');
});

it('업무 영역이 다른 원본은 나란히 읽되 연결 저장을 제안하지 않는다', async () => {
  const {default: Reader} = await import('../standards/DocumentReader');
  const first = {id:1,title:'인수.txt',format:'txt',domain:'운영',folder:'',created:'',pages:0};
  const second = {...first,id:2,title:'기록.txt',domain:'인사'};
  vi.stubGlobal('fetch',vi.fn(async (url:string) => {
    if (url.includes('/1/links?')) return json([]);
    const item = url.endsWith('/1/reader') ? first : second;
    return json({item,focus:null,sheets:[{name:'본문',rows:[[item.domain]]}]});
  }));
  render(<Reader target={{source:1}} compareWith={{source:2}} close={vi.fn()}/>);
  expect((await screen.findByLabelText('비교')).textContent).toContain('인사');
  expect(screen.getByText(/다른 최상위 폴더의 문서와는 비교만/)).toBeTruthy();
  expect(screen.queryByRole('button',{name:'두 문서 연결'})).toBeNull();
});

it('사전 검색은 입력 즉시 요청하고 기존 표를 유지하면서 최신 응답만 표시한다',async()=>{
  const terms={...words,kind:'terms' as const,issues:[],issue_counts:{}};
  const page=(name:string)=>json({total:4300,matched:1,entries:[{line:2,name,abbr:'AB'}]});
  let resolve!:(value:Response)=>void;
  let signal:AbortSignal|undefined;
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.includes('/entries?')) {
      const value=new URL(url,'http://localhost').searchParams.get('q');
      if(value==='구') {
        signal=init?.signal ?? undefined;
        return new Promise<Response>(done=>{resolve=done;});
      }
      return page(value || '이전 결과');
    }
    if(url.endsWith('/batches')) return json([]);
    return json(state({terms}));
  }));
  window.history.replaceState(null,'','/?view=dictionary');
  render(<StandardsShell/>);
  expect(await screen.findByText('이전 결과')).toBeTruthy();
  expect(screen.getByRole('link',{name:'통합사전 Excel 내려받기'}).getAttribute('href')).toBe('/api/standards/dictionary/xlsx');
  expect(screen.queryByText(new RegExp(terms.fingerprint))).toBeNull();
  expect(screen.getByText(/합성 판 · 2026-12-14$/)).toBeTruthy();
  const search=screen.getByLabelText('표준 용어 사전 검색');
  fireEvent.change(search,{target:{value:'구'}});
  expect(signal?.aborted).toBe(false);
  expect(screen.getByText('이전 결과').closest('[inert]')).toBeTruthy();
  fireEvent.change(search,{target:{value:'구매'}});
  expect(signal?.aborted).toBe(true);
  expect(await screen.findByText('구매')).toBeTruthy();
  await act(async()=>resolve(page('늦은 결과')));
  expect(screen.queryByText('늦은 결과')).toBeNull();
  expect(screen.getByText('구매').closest('[inert]')).toBeNull();
});

it('사전에서 셀을 편집한 뒤 사전을 전환해도 수정분이 남고, 명시적으로 신청한 변경분만 보낸다',async()=>{
  const u=userEvent.setup();
  const terms={...words,kind:'terms' as const,count:2,issues:[],issue_counts:{}};
  const entries=[{line:2,name:'고객명',abbr:'CUST_NM',description:'이름'},{line:3,name:'금액',abbr:'AMT'}];
  const sent:unknown[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.includes('/entries?')) return json({total:2,matched:2,entries});
    if(url.endsWith('/batches')) return json([]);
    if(url.endsWith('/proposals')) {sent.push(JSON.parse(String(init?.body)));return json({batch:5,count:2});}
    return json(state({terms}));
  }));
  render(<><StandardsDictionary active onNavigate={vi.fn()}/><ToastLayer/></>);
  await u.dblClick(await screen.findByLabelText('2행 용어 설명'));
  expect(screen.queryByRole('dialog')).toBeNull();
  await u.keyboard('입력 취소');
  fireEvent.keyDown(screen.getByLabelText('2행 용어 설명 편집'),{key:'Escape',isComposing:true});
  expect(document.activeElement).toBe(screen.getByLabelText('2행 용어 설명'));
  expect(screen.queryByText('수정 신청 올리기')).toBeNull();
  await u.dblClick(screen.getByLabelText('2행 용어 설명'));
  await u.keyboard('구매자 이름{Enter}');
  screen.getByLabelText('3행 영문 약어').focus();
  await u.keyboard('{F2}total_amt{Tab}');
  expect(screen.getByLabelText('3행 영문 약어').textContent).toBe('TOTAL_AMT');
  await u.click(screen.getByRole('button',{name:'단어'}));
  await u.click(screen.getByRole('button',{name:'용어'}));
  expect((await screen.findByLabelText('2행 용어 설명')).textContent).toBe('구매자 이름');
  expect(sent).toEqual([]);
  await u.click(screen.getByRole('button',{name:'수정 신청 올리기'}));
  const dialog=within(screen.getByRole('dialog'));
  expect(dialog.getByText('이름')).toBeTruthy();
  await u.clear(dialog.getByLabelText('요청자'));
  await u.type(dialog.getByLabelText('요청자'),'설계자');
  await u.click(dialog.getByRole('button',{name:'2건 수정 신청'}));
  expect(sent).toEqual([{base:terms.fingerprint,mode:'cells',label:'',saved_by:'설계자',edits:[
    {line:2,values:{description:'구매자 이름'}},{line:3,values:{abbr:'TOTAL_AMT'}},
  ]}]);
  expect(screen.queryByText('수정 신청 올리기')).toBeNull();
  expect(screen.getByLabelText('2행 용어 설명').textContent).toBe('이름');
});
