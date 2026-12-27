import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { QcGateChip } from '../compare/QcGate';
import type { QcCheck, QcGate } from '../api/live';
import { sourcePathText } from '../standards/api';
import { OriginFields } from '../standards/TermControls';
import { SpotReread } from '../compare/SpotReread';
import { SourceProgress } from '../standards/SourceProgress';
import { syncResult } from '../standards/SyncControl';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const gate: QcGate = { state: 'needs_review', label: '검수 필요', unresolved: 1, unresolved_high: 1, open_reviews: 0, wrong_reviews: 0, reasons: [] };

it('다른 근거로 다시 본 항목은 대상·일치·어긋남·확인 못 함을 나눠 보인다', async () => {
  const checks: QcCheck[] = [
    { id: 'preserved', label: '본문 글자 보존', state: 'done', derived_from: 'same_layer', units: 3, checked: 3 },
    { id: 'table_grid', label: '표의 행·열', state: 'conflict', source_layer: 'rendered_pixels', shares: 'pdf_text_layer', target: 1200, agreed: 1100, conflict: 2, unverified: 98, excluded: 0 }];
  render(<QcGateChip gate={gate} checks={checks} ruleVersion="r1"/>);
  await userEvent.click(screen.getByRole('button', { name: /검수 필요/ }));
  const row = within(screen.getByRole('row', { name: /표의 행·열/ }));
  expect(row.getAllByRole('cell').map(cell => cell.textContent)).toEqual(['화면 그림 · 글자는 PDF 글자 층', '1,200', '1,100', '2', '98', '0']);
  expect(screen.getByText('본문 글자 보존')).toBeTruthy();
});

it('원천 경로는 스키마가 있으면 네 칸이고 시스템이 비면 앞의 점을 남긴다', () => {
  expect(sourcePathText({ system: 'SHOP', table: 'ORD', column: 'ID' })).toBe('SHOP.ORD.ID');
  expect(sourcePathText({ system: 'SHOP', schema: 'A', table: 'ORD', column: 'ID' })).toBe('SHOP.A.ORD.ID');
  expect(sourcePathText({ system: '', schema: 'A', table: 'ORD', column: 'ID' })).toBe('.A.ORD.ID');
  expect(sourcePathText({ system: '', table: 'ORD', column: 'ID' })).toBe('ORD.ID');
});

it('스키마를 지우면 스키마 없이 승인한 원천과 같은 모양이 된다', async () => {
  const change = vi.fn();
  render(<OriginFields rows={[{ system: 'SHOP', schema: 'A', table: 'ORD', column: 'ID' }]} change={change}/>);
  await userEvent.clear(screen.getByLabelText('스키마 1'));
  expect(change).toHaveBeenLastCalledWith([{ system: 'SHOP', table: 'ORD', column: 'ID' }]);
});

it('읽지 못한 업무 자료 폴더와 스키마 확인이 필요한 행을 알린다', () => {
  render(<SourceProgress catalog={{ loaded: true, sync: undefined, error: '', sources: [], last: { running: false, stage: '', done: 0, total: 0, unread: ['설비', ''], unread_count: 2 } }}/>);
  expect(screen.getByRole('status').textContent).toContain('읽지 못한 폴더 2곳(설비, 기준 폴더)');
  expect(syncResult({ synced: 'x', by: '', stale: false, master: { linked: 0, unlinked: 0, filled: 0, changed: 0, schema_check: 3 } })).toContain('3행은 스키마를 확인해야');
});

it('의심점 자리는 누를 때만 모델로 읽고, 답을 참고로만 보인다', async () => {
  const fetch = vi.fn(async () => new Response(JSON.stringify({ text: 'BB_02 -20 23.80', model: 'ocr', same_model: false, created_at: '', source_absent: [], result_absent: ['-21'], source_values: 3, result_values: 3 }), { status: 201 }));
  vi.stubGlobal('fetch', fetch);
  render(<SpotReread docId="d1" runId="r1" spot={{ key: 'S1', id: 'F1', severity: 'high', kind: 'grid_conflict', message: '', unit: 'p1', label: '', page: 1, sheet: null, cell: null, ref: '', line: 1, line_end: 1, source: '', source_hit: '', result: '', result_hit: '', bbox: [0, 0, 1, 1] }}/>);
  expect(fetch).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: '이 자리를 모델로 읽어 보기' }));
  expect(fetch).toHaveBeenCalledWith('/api/live/documents/d1/verify/spots/F1/reading?run=r1', { method: 'POST' });
  expect((await screen.findByText('-21')).closest('dd')?.textContent).toContain('결과에만 있는 값');
  expect(screen.getByText(/모델도 틀릴 수 있으니/)).toBeTruthy();
});
