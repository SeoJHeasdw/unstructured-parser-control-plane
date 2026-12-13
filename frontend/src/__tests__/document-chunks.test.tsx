import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SourceLink } from '../SourceLink';
import { DocumentChunks } from '../DocumentChunks';
import type { DocChunks, LiveDoc, StoredChunk } from '../api/live';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const doc: LiveDoc = { id: 'd'.repeat(32), name: '보관 조건.pdf', format: 'PDF', size_bytes: 10, status: 'completed', created_at: '2026-12-11', updated_at: '2026-12-11', parser: 'pdf-text', error: null };
const run = 'a'.repeat(32);
const chunk = (index: number, extra: Partial<StoredChunk> = {}): StoredChunk => ({ index, text: `${index + 1}번째 청크 글`, start: index * 10, end: index * 10 + 8,
  line: index * 3 + 1, line_end: index * 3 + 2, kind: 'text', chars: 8, est_tokens: 6, flags: [], regions: [{ page: index + 1 }], heading_path: ['보관 조건'], ...extra });
const body = (extra: Partial<DocChunks>): DocChunks => ({ state: 'ready', strategy: { kind: 'element', name: '요소 단위', params: {} }, strategy_label: '요소 단위(표·그림 구분) · 400토큰',
  run_id: run, is_stale: false, chunks: [], error: null, created_at: '2026-12-11', qc: null, ...extra });
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });

describe('문서 상세의 청크 탭', () => {
  it('저장 청크를 보이고, 검수 지점이 걸린 청크만 거르고, 원문 대조를 그 실행·쪽·줄로 연다', async () => {
    const wrong = chunk(1, { flags: ['confirmed-wrong'], qc: [{ key: 'S1', id: 'Fa1b2c3d4e5f6', message: '-70이 -7로 바뀜', review: { id: 3, status: 'wrong' } }], qc_total: 1, qc_counts: { wrong: 1, unclear: 0, open: 0 } });
    vi.stubGlobal('fetch', vi.fn(async () => json(body({ chunks: [chunk(0), wrong, chunk(2)] }))));
    const navigate = vi.fn();
    const user = userEvent.setup();
    render(<DocumentChunks doc={doc} onNavigate={navigate} />);
    expect(await screen.findByText('요소 단위(표·그림 구분) · 400토큰', { exact: false })).toBeTruthy();
    expect(screen.getAllByRole('listitem').filter(item => item.classList.contains('dc-chunk'))).toHaveLength(3);
    expect(screen.getByText('-70이 -7로 바뀜')).toBeTruthy();
    await user.click(screen.getByRole('checkbox', { name: /검수 지점이 걸린 청크만/ }));
    const rows = screen.getAllByRole('listitem').filter(item => item.classList.contains('dc-chunk'));
    expect(rows).toHaveLength(1);
    const link = within(rows[0]).getByRole('link', { name: /원문 보기/ });
    expect(link.getAttribute('href')).toBe(`/?view=live&doc=${doc.id}&review=source&page=2&line=4&run=${run}`);
    await user.click(link);
    expect(navigate).toHaveBeenCalledWith({ page: 'live', doc: doc.id, review: 'source', focus: { line: 4, page: 2, sheet: undefined, run } });
  });

  it('편집 전 슬라이드와 실제 시트명을 구분하고 위치가 없는 실행에는 줄 번호를 만들지 않는다', () => {
    const props = {doc:doc.id, seq:12, onNavigate:vi.fn()};
    const {rerender} = render(<SourceLink {...props} format="PPTX" edited focus={{page:2, line:18, run}}/>);
    expect(screen.getByRole('link', {name:/편집 전 위치.*D12.*슬라이드 2.*결과 18줄.*원문 보기/})).toBeTruthy();
    rerender(<SourceLink {...props} format="XLSX" focus={{sheet:'교정 이력', run}}/>);
    const sheet = screen.getByRole('link', {name:/교정 이력.*원문 보기/});
    expect(new URL(sheet.getAttribute('href')!, location.href).searchParams.get('sheet')).toBe('교정 이력');
    rerender(<SourceLink {...props} format="TXT" focus={{run}}/>);
    expect(screen.getByRole('link', {name:'D12 문서 열기'}).getAttribute('href')).toBe(`/?view=live&doc=${doc.id}&review=source&run=${run}`);
    rerender(<SourceLink {...props} seq={null} format="TXT" focus={{}}/>);
    expect(screen.getByRole('link', {name:'문서 열기'}).getAttribute('href')).toBe(`/?view=live&doc=${doc.id}`);
  });

  it('청킹 실패는 파싱 결과와 따로 알리고, 다시 나누기는 파싱 없이 청크만 다시 만든다', async () => {
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${String(input)}`);
      return init?.method === 'POST' ? json(body({ chunks: [chunk(0)] })) : json(body({ state: 'failed', error: '원문이 400,000자를 넘어 나눌 수 없습니다.' }));
    }));
    const user = userEvent.setup();
    render(<DocumentChunks doc={doc} />);
    expect(await screen.findByText('청킹하지 못했습니다. 파싱 결과는 그대로입니다.')).toBeTruthy();
    expect(screen.getByText(/400,000자/)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '다시 나누기' }));
    await waitFor(() => expect(screen.getByText('1번째 청크 글')).toBeTruthy());
    expect(calls).toEqual([`GET /api/live/documents/${doc.id}/chunks`, `POST /api/live/documents/${doc.id}/chunks`]);
  });

  it('나누는 중이면 기다렸다 다시 읽고, 성공한 파싱이 없으면 안내만 한다', async () => {
    let reads = 0;
    vi.stubGlobal('fetch', vi.fn(async () => json(++reads === 1 ? body({ state: 'pending' }) : body({ chunks: [chunk(0)] }))));
    render(<DocumentChunks doc={doc} />);
    expect(await screen.findByText(/최신 결과를 나누는 중입니다/)).toBeTruthy();
    expect(await screen.findByText('1번째 청크 글', {}, { timeout: 3000 })).toBeTruthy();
    cleanup();
    vi.stubGlobal('fetch', vi.fn(async () => json(body({ state: 'none', run_id: null }))));
    render(<DocumentChunks doc={{ ...doc, status: 'uploaded' }} />);
    expect(await screen.findByText('파싱이 성공하면 이 문서의 청크를 저장합니다.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /나누기/ })).toBeNull();
  });
});
