import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { QcGateChip } from '../compare/QcGate';
import type { QcCheck, QcGate } from '../api/live';
import { sourcePathText } from '../standards/api';
import { qualifiedPath } from '../standards/DocumentReader';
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

it('스캔 표를 확인 못 한 이유와 빈칸 검사 범위를 판정 배지에서 읽는다', async () => {
  const checks: QcCheck[] = [{ id: 'scan_cells', label: '스캔 표의 빈칸 위치', state: 'unverified', source_layer: 'rendered_pixels',
    target: 12, agreed: 0, conflict: 0, unverified: 12, excluded: 0, detail: '12칸 중 일치 0 · 확인 못 함 12(병합한 칸이 있는 표 12)' }];
  render(<QcGateChip gate={gate} checks={checks}/>);
  await userEvent.click(screen.getByRole('button', { name: /검수 필요/ }));
  expect(screen.getByText(/칸 안의 값은 원본 그림과 비교하세요/)).toBeTruthy();
  await userEvent.click(screen.getByText('확인 못 한 이유'));
  expect(screen.getByText(/병합한 칸이 있는 표/).closest('details')?.open).toBe(true);
});

it('원천 경로는 컬럼명의 점을 그대로 잇고, 시스템이 비면 앞의 점을 남겨 구별한다', () => {
  expect(sourcePathText({ system: 'SHOP', table: 'ORD', column: 'ID' })).toBe('SHOP.ORD.ID');
  expect(sourcePathText({ system: 'VLT', table: 'COPY', column: 'kind__r.name__x' })).toBe('VLT.COPY.kind__r.name__x');
  expect(sourcePathText({ system: '', table: 'COPY', column: 'kind__r.name__x' })).toBe('.COPY.kind__r.name__x');
  expect(qualifiedPath('유형은 VLT.COPY.kind__r.name__x에서', 'kind__r.name__x')).toBe('VLT.COPY.KIND__R.NAME__X');
  expect(sourcePathText({ system: '', table: 'ORD', column: 'ID' })).toBe('ORD.ID');
});

it('원천은 시스템·테이블·컬럼 세 칸으로 고친다', async () => {
  const change = vi.fn();
  render(<OriginFields rows={[{ system: 'VLT', table: 'COPY', column: 'kind__r.name__' }]} change={change}/>);
  expect(screen.getAllByRole('textbox')).toHaveLength(3);
  await userEvent.type(screen.getByLabelText('컬럼 1'), 'x');
  expect(change).toHaveBeenLastCalledWith([{ system: 'VLT', table: 'COPY', column: 'kind__r.name__x' }]);
});

it('읽지 못한 업무 자료 폴더와 동기화가 더하거나 더하지 않은 원천을 알린다', () => {
  render(<SourceProgress catalog={{ loaded: true, sync: undefined, error: '', sources: [], last: { running: false, stage: '', done: 0, total: 0, unread: ['설비', ''], unread_count: 2 } }}/>);
  expect(screen.getByRole('status').textContent).toContain('읽지 못한 폴더 2곳(설비, 기준 폴더)');
  const counts = { linked: 0, unlinked: 0, filled: 0, changed: 0 };
  const told = (master: object) => syncResult({ synced: 'x', by: '', stale: false, master: { ...counts, ...master } });
  expect(told({})).toContain('원천 마스터는 바뀐 행이 없습니다.');
  expect(told({ added: 3 })).toContain('원천 마스터 용어 사전의 새 원천 3행 추가.');
  expect(told({ added: 3, changed: 2, linked: 2, deleted: 1, no_system: 4 })).toContain(
    '새 원천 3행 추가 · 2행 갱신(새로 연결 2행). 원천 마스터에서 삭제한 원천 1개는 되살리지 않았습니다. 관리자가 복원합니다. 시스템이 없는 원천 4개는 더하지 않았습니다.');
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
