import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import StandardsDictionary from '../standards/StandardsDictionary';
import StandardsReview from '../standards/StandardsReview';
import DesignGrid from '../standards/DesignGrid';
import type { Row } from '../standards/designs';
import type { DictionarySummary } from '../standards/api';

const json = (value: unknown) => new Response(JSON.stringify(value));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const terms: DictionarySummary = {
  kind: 'terms', label: '합성 판', saved_at: '2026-12-14T06:00:00+00:00', count: 2, fingerprint: 'a1b2c3d4e5f6', headers: [], columns: {},
  issue_counts: {}, issue_labels: {}, issues: [],
};
const entry = (line: number, name: string, domain: string) => ({ line, name, domain, note: domain, abbr: 'X', words: name.replace(' ', '+'), english: '', description: '', sources: [] });
const rules = (url: string) => JSON.parse(new URL(url, 'http://x').searchParams.get('column_filter') ?? 'null');

it('사전 표 머리글에서 값을 골라 거르고, 글자 포함으로 바꾸고, 적용 중인 필터를 해제한다', async () => {
  const user = userEvent.setup();
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.includes('/entries')) {
      calls.push(url);
      if (url.includes('facet=note')) return json({ values: ['', '번호 V10', '명 V50'], partial: false });
      const filter = rules(url);
      const all = [entry(1, '고객 번호', '번호 V10'), entry(2, '고객 명', '명 V50'), entry(3, '번호', '')];
      return json({ total: 3, matched: 3, entries: all.filter(row => !filter?.note || filter.note.values.includes(row.note)), systems: {}, incomplete: 0 });
    }
    return json({ words: null, domains: null, terms, fields: { terms: [], words: [], domains: [] }, labels: {}, issue_labels: {} });
  }));
  render(<StandardsDictionary active onNavigate={() => {}} />);
  await screen.findByText('고객 번호');
  expect(screen.queryByRole('group', { name: '적용 중인 열 필터' })).toBeNull();

  await user.click(screen.getByRole('button', { name: '비고 필터' }));
  const panel = within(await screen.findByRole('dialog', { name: '비고 필터' }));
  expect(await panel.findByRole('checkbox', { name: '(빈 값)' })).toBeTruthy();
  expect(panel.queryByPlaceholderText('값 목록에서 찾기')).toBeNull();
  expect(panel.getAllByRole('searchbox')).toHaveLength(1);
  expect(new URL(calls.find(url => url.includes('facet=note'))!, 'http://x').searchParams.get('column_filter')).toBeNull();
  await user.click(panel.getByRole('checkbox', { name: '번호 V10' }));
  await waitFor(() => expect(rules(calls.at(-1)!)).toEqual({ note: { mode: 'values', values: ['번호 V10'] } }));
  await user.click(panel.getByRole('button', { name: '닫기' }));
  const summary = within(await screen.findByRole('group', { name: '적용 중인 열 필터' }));
  expect(summary.getByText(/번호 V10/)).toBeTruthy();
  expect(screen.getByRole('button', { name: '비고 필터 적용 중' })).toBeTruthy();

  await user.click(screen.getByRole('button', { name: '용어 필터' }));
  await user.type(await screen.findByLabelText('용어 포함 글자'), '고객{Enter}');
  await waitFor(() => expect(rules(calls.at(-1)!)).toEqual({
    note: { mode: 'values', values: ['번호 V10'] }, name: { mode: 'contains', text: '고객' } }));
  expect(rules(calls.find(url => url.includes('facet=name'))!)).toEqual({ note: { mode: 'values', values: ['번호 V10'] } });

  await user.click(screen.getByRole('button', { name: '열 필터 모두 해제' }));
  await waitFor(() => expect(calls.at(-1)).not.toContain('column_filter'));
  expect(screen.queryByRole('group', { name: '적용 중인 열 필터' })).toBeNull();
});

it('작업표 상태 열은 값 선택만 주고 화면에 보이는 이름으로 고르며 선택은 코드로 보낸다', async () => {
  const user = userEvent.setup();
  const change = vi.fn();
  const choices = vi.fn(async () => ({ values: ['ready', 'missing'], partial: false }));
  const row = { column: 'A', line: 2, version: 1, system: 'SHOP', schema: '', table: 'ORD', name: '고객번호', abbr: 'CUST_NO', datatype: '', sample: '', state: 'ready',
    domain: '', words: '', candidates: [], korean: '', basis: '단어 조합' } as Row;
  render(<DesignGrid rows={[row]} selected={[]} disabled={false} save={vi.fn()} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={vi.fn()}
    filters={{ rules: {}, change, choices }} />);
  await user.click(screen.getByRole('button', { name: '상태 필터' }));
  const panel = within(await screen.findByRole('dialog', { name: '상태 필터' }));
  expect(panel.queryByLabelText('상태 포함 글자')).toBeNull();
  await user.click(await panel.findByRole('checkbox', { name: '입력 필요' }));
  expect(change).toHaveBeenCalledWith({ state: { mode: 'values', values: ['missing'] } });
  await user.click(panel.getByRole('checkbox', {name:'사전으로 채움'}));
  expect(change).toHaveBeenLastCalledWith({state:{mode:'values',values:['missing','ready']}});
  await user.click(panel.getByRole('button', {name:'선택 해제'}));
  expect(change).toHaveBeenLastCalledWith({});
  expect(choices).toHaveBeenCalledWith('state', '');
});

it('열 필터 없이 그린 작업표에는 필터 단추가 없다', () => {
  const row = { column: 'A', line: 2, version: 1, system: '', schema: '', table: '', name: '', abbr: '', datatype: '', sample: '', state: 'missing',
    domain: '', words: '', candidates: [], korean: '', basis: '' } as Row;
  render(<DesignGrid rows={[row]} selected={[]} disabled={false} save={vi.fn()} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={vi.fn()} />);
  expect(screen.queryByRole('button', { name: /필터/ })).toBeNull();
});

it('승인 관리 요청자 필터는 현재 검색·묶음 조건과 함께 선택지를 묻고 고른 값으로 목록을 다시 읽는다', async () => {
  const user = userEvent.setup();
  const calls: string[] = [];
  const items = [{ id: 1, batch: 5, kind: 'words', action: 'add', name: '고객', after: { name: '고객' }, warnings: [], author: '가', submitted: '2026-12-14T06:00:00+00:00' }];
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.endsWith('/ai/status')) return json({ configured: false });
    if (url.endsWith('/batches')) return json([{ id: 5, kind: 'words', author: '가', count: 1, additions: 1, edits: 0, deletions: 0 }]);
    if (url.includes('/changes?')) {
      calls.push(url);
      return json(url.includes('facet=') ? { values: ['가', '나'], partial: true } : { total: 1, items });
    }
    return json({});
  }));
  render(<StandardsReview onNavigate={() => {}} />);
  await screen.findByText('고객');
  await user.click(screen.getByRole('button', { name: '요청자 필터' }));
  const panel = within(await screen.findByRole('dialog', { name: '요청자 필터' }));
  expect(await panel.findByText(/일부만 보입니다/)).toBeTruthy();
  expect(panel.getByRole('button', { name: '목록 전체 선택' })).toHaveProperty('disabled', true);
  const facet = new URL(calls.find(url => url.includes('facet=author'))!, 'http://x').searchParams;
  expect(facet.get('status')).toBe('pending');
  await user.click(panel.getByRole('checkbox', { name: '가' }));
  await waitFor(() => expect(rules(calls.at(-1)!)).toEqual({ author: { mode: 'values', values: ['가'] } }));
  expect(new URL(calls.at(-1)!, 'http://x').searchParams.get('offset')).toBe('0');
  expect(screen.queryByRole('button', { name: /요청 #5 전체/ })).toBeNull();
});
