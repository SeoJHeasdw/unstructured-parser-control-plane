import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import StandardsDictionary, { rowChecks } from '../standards/StandardsDictionary';
import type { DictionarySummary, Kind } from '../standards/api';
import { ToastLayer } from '../ui';

const json = (value: unknown) => new Response(JSON.stringify(value));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const summary = (kind: Kind, count: number, deleted = 0): DictionarySummary => ({
  kind, label: '', saved_at: null, count, deleted, fingerprint: kind + '-fp', headers: [], columns: {}, issue_counts: {}, issue_labels: {}, issues: [],
});
const words = [
  { line: 1, name: '접수', id: 'W0001', abbr: 'RCPT', english: 'Receipt', classifier: 'N', synonyms: ['수령'], similar: ['등록'], similar_pending: ['인수'], note: '', systems: 'ERP, MES', usage: 5, usage_terms: ['접수 번호', '접수 일자', '접수 코드'] },
  { line: 2, name: '등록', abbr: 'REG', english: 'Registration', classifier: 'N', similar: ['접수'], systems: 'MES', usage: 1 },
];
const gone = [{ line: 3, name: '수량', abbr: 'QTY', deleted: 'Y' }];

function server(calls: [string, RequestInit | undefined][], state = { synced: '2026-12-18T05:00:00+00:00', by: '모델링', stale: true }, deletedOnly = false) {
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push([url, init]);
    if (url.includes('/dictionary/sync')) {
      if (init?.method === 'POST') { state = { ...state, stale: false }; return json({ ...state, master: { linked: 2, unlinked: 1, filled: 0, changed: 3 } }); }
      return json(state);
    }
    if (url.includes('/proposals')) return json({ batch: 7, count: 1, counts: { delete: 1 } });
    if (url.includes('/restore')) return json({ count: 1, fingerprint: 'next' });
    if (url.includes('/words/entries')) {
      const only = new URL(url, 'http://x').searchParams.get('deleted') === 'only';
      return json({ total: 2, matched: only ? 1 : 2, deleted: 1, entries: only ? gone : deletedOnly ? [] : words });
    }
    if (url.includes('/entries')) return json({ total: 0, matched: 0, entries: [], deleted: 0 });
    if (url.endsWith('/batches')) return json([]);
    return json({ words: summary('words', deletedOnly ? 0 : 2, 1), terms: summary('terms', 0), domains: null, fields: { terms: [], words: [], domains: [] }, labels: {}, issue_labels: {} });
  }));
}

it('단어 사전은 고정한 열을 보이고 계산 열은 편집하지 않으며 동기화로 다시 센다', async () => {
  const user = userEvent.setup();
  const calls: [string, RequestInit | undefined][] = [];
  server(calls);
  render(<><StandardsDictionary active onNavigate={() => {}}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button', { name: '단어' }));
  const table = within((await screen.findByText('Receipt')).closest('table')!);
  expect(table.getAllByRole('columnheader').map(th => th.textContent?.replace(/필터.*$/, '').trim())).toEqual(
    ['ID', '단어명', '분류어 여부', '단어 정의', '영문', '영문 약어', '동의어', '유의어', '금칙어', '비고', '관련 시스템', '용어 연결 현황', '탐색 · 변경 요청']);
  for (const value of ['접수 번호, 접수 일자, 접수 코드', 'ERP, MES', 'W0001']) {
    const cell = table.getByText(value).closest('td')!;
    expect(cell.classList.contains('dict-derived')).toBe(true);
    expect(cell.dataset.tip).toContain(value === 'W0001' ? '순서대로 다시 매깁니다' : '동기화');
    if (!cell.querySelector('button')) await user.dblClick(cell);
    expect(within(cell).queryByRole('textbox')).toBeNull();
  }
  expect(table.getAllByRole('img', { name: /읽기 전용.*동기화/ })).toHaveLength(2);
  expect(table.getByRole('button', { name: '접수 W0001로 만든 용어 5개 보기' }).textContent).toContain('외 2개');
  expect(table.getByText('승인 대기 · 인수').closest('td')!.textContent).toContain('등록');
  expect(table.getByText('ERP, MES').closest('td')!.classList.contains('dict-writable')).toBe(false);
  expect(table.getByText('Receipt').closest('td')!.classList.contains('dict-writable')).toBe(true);
  expect(screen.getByText(/사전 변경 후 미반영/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'AI 유의어 추천' })).toHaveProperty('disabled', true);
  expect(screen.getByRole('button', { name: 'AI 유의어 추천' }).dataset.tip).toContain('생성 모델 미설정');
  expect(screen.queryByRole('link', { name: '모델 연결' })).toBeNull();
  expect(screen.getByRole('button', { name: '동기화' }).closest('.dict-sync')!.className).toContain('is-stale');
  expect(document.querySelectorAll('.button-primary')).toHaveLength(1);
  expect(screen.queryByRole('link', { name: 'AI 용어 추천' })).toBeNull();
  await user.click(screen.getByRole('button', { name: '동기화' }));
  await waitFor(() => expect(calls.some(([url, init]) => url.includes('/dictionary/sync') && init?.method === 'POST')).toBe(true));
  await waitFor(() => expect(screen.queryByText(/사전 변경 후 미반영/)).toBeNull());
  expect(screen.getByRole('button', { name: '동기화' }).closest('.dict-sync')!.className).not.toContain('is-stale');
  expect(await screen.findByText(/원천 마스터 3행 갱신\(새로 연결 2행, 연결 해제 1행\)/)).toBeTruthy();
});

it('삭제한 항목은 따로 골라 보고 관리자 키로 복원한다', async () => {
  const user = userEvent.setup();
  const calls: [string, RequestInit | undefined][] = [];
  server(calls);
  render(<><StandardsDictionary active onNavigate={() => {}}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button', { name: '단어' }));
  await screen.findByText('Receipt');
  expect(screen.queryByText('수량')).toBeNull();
  await user.selectOptions(screen.getByRole('combobox', { name: '삭제 항목 보기' }), 'only');
  const row = (await screen.findByText('수량')).closest('tr')!;
  expect(row.classList.contains('is-deleted')).toBe(true);
  expect(within(row).queryByRole('button', { name: /수정/ })).toBeNull();
  await user.click(within(row).getByRole('button', { name: /복원/ }));
  const dialog = within(screen.getByRole('dialog'));
  const submit = dialog.getByRole('button', { name: '복원' }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  await user.type(dialog.getByLabelText('관리자 키'), 'secret');
  await user.type(dialog.getByLabelText('관리자 이름'), '관리자');
  await user.click(submit);
  const [, init] = calls.find(([url]) => url.includes('/words/restore'))!;
  expect(JSON.parse(String(init?.body)).lines).toEqual([3]);
  expect((init?.headers as Record<string, string>)['X-Standards-Key']).toBe('secret');
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('AI 유의어 추천은 찾은 관계를 모두 양쪽 단어의 승인 대기로 올리고 이유를 함께 보낸다', async () => {
  const user = userEvent.setup();
  const { default: SimilarWords } = await import('../standards/SimilarWords');
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/ai/similar')) return json({ fingerprint: 'w1', skipped: ['번호'], pairs: [
      { line: 1, word: '접수', similar: [], other_line: 2, other: '등록', other_similar: ['기록'], reason: '서류를 받아 올림' },
      { line: 3, word: '상차', similar: [], other_line: 4, other: '출고', other_similar: [], reason: '차에 실음' }] });
    bodies.push(JSON.parse(String(init?.body)));
    return json({ batch: 4, count: 2, counts: { edit: 2 } });
  }));
  const done = vi.fn();
  const entries = [1, 2, 3].map(line => ({ line, name: 'W' + line, abbr: 'W' + line }));
  render(<SimilarWords words={entries} base="w1" close={() => {}} done={done}/>);
  await user.clear(screen.getByLabelText('요청자'));
  await user.type(screen.getByLabelText('요청자'), '표준팀');
  await user.click(screen.getByRole('button', { name: '단어 3개에서 추천받기' }));
  await waitFor(() => expect(done).toHaveBeenCalled());
  expect(screen.getByText(/묻지 않은 단어 1개: 번호/)).toBeTruthy();
  expect(bodies).toHaveLength(1);
  expect(bodies[0]).toMatchObject({ mode: 'cells', base: 'w1', saved_by: '표준팀', label: 'AI 유의어 추천',
    edits: [{ line: 1, values: { similar: '등록' } }, { line: 2, values: { similar: '기록, 접수' } },
      { line: 3, values: { similar: '출고' } }, { line: 4, values: { similar: '상차' } }],
    reasons: { 1: 'AI 유의어 추천 · 접수 ↔ 등록 · 서류를 받아 올림', 2: 'AI 유의어 추천 · 접수 ↔ 등록 · 서류를 받아 올림' } });
});

it('용어 확인 표시는 행에 이미 보이는 원천 미연결을 빼고, 목록 전체에 같은 확인은 한 번만 적는다', () => {
  const term = (line: number, checks: string[], deleted = '') => ({ line, name: '용어' + line, abbr: '', checks, deleted });
  const checks = rowChecks([term(1, ['원천 미연결', '도메인 미지정']), term(2, ['도메인 미지정', '구성 단어 확인 필요']), term(3, ['원천 미연결'], 'Y')]);
  expect(checks.shared).toEqual(['도메인 미지정']);
  expect(checks.of(term(1, ['원천 미연결', '도메인 미지정']))).toEqual([]);
  expect(checks.of(term(2, ['도메인 미지정', '구성 단어 확인 필요']))).toEqual(['구성 단어 확인 필요']);
  expect(rowChecks([term(1, ['도메인 미지정'])]).shared).toEqual([]);
});


it('단어 행의 삭제 요청은 이름과 줄, 판을 보내고 승인 전에는 행을 유지한다', async () => {
  const user = userEvent.setup();
  const calls: [string, RequestInit | undefined][] = [];
  server(calls);
  render(<StandardsDictionary active onNavigate={() => {}}/>);
  await user.click(await screen.findByRole('button', { name: '단어' }));
  const row = (await screen.findByText('Receipt')).closest('tr')!;
  const remove = within(row).getByRole('button', { name: '접수 W0001 삭제 요청' });
  const edit = within(row).getByRole('button', { name: '접수 W0001 수정' });
  const usage = within(row).getByRole('button', { name: '접수 W0001 사용 용어' });
  expect(usage.dataset.tip).toBe('사용 용어');
  for (const button of [usage, edit, remove]) {
    expect(button.textContent).toBe('');
    expect(button.querySelector('svg')).toBeTruthy();
  }
  expect(edit.dataset.tip).toBe('수정');
  expect(remove.dataset.tip).toBe('삭제 요청');
  await user.click(remove);
  const dialog = within(screen.getByRole('dialog', { name: '단어 삭제 요청' }));
  expect(calls.some(([url]) => url.includes('/proposals'))).toBe(false);
  const author = dialog.getByLabelText(/요청자/);
  await user.clear(author);
  await user.type(author, '표준팀');
  await user.click(dialog.getByRole('button', { name: '삭제 요청' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  const [, init] = calls.find(([url]) => url.includes('/words/proposals'))!;
  expect(JSON.parse(String(init?.body))).toMatchObject({ mode: 'delete', original: '접수', original_line: 1, base: 'words-fp', saved_by: '표준팀' });
  expect(screen.getByText('Receipt')).toBeTruthy();
});

it('마지막 항목까지 삭제한 사전에서도 삭제만 보기로 복원할 수 있다', async () => {
  const user = userEvent.setup();
  server([], undefined, true);
  render(<StandardsDictionary active onNavigate={() => {}}/>);
  await user.click(await screen.findByRole('button', { name: '단어' }));
  await user.selectOptions(screen.getByRole('combobox', { name: '삭제 항목 보기' }), 'only');
  expect(await screen.findByRole('button', {name:'수량 복원'})).toBeTruthy();
});
