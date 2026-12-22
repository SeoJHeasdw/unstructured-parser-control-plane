import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SourceLedger from '../SourceLedger';

function json(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

const counts = { added: 2, modified: 1, moved: 1, unchanged: 40, missing: 9, unreadable: 0, duplicates: 1, missing_alert: true,
  needs: { new: 4, new_contents: 3, new_bytes: 3 * 1024 * 1024, unparsed: 0, parsed: 41, failed: 0, processing: 0 } };
const scan = { id: 's2', source_id: 'a', seq: 2, root: 'C:\\dump', folder: 'SYS_A', base_scan_id: 's1', state: 'ready', created_at: '2026-12-21T06:00:00Z',
  finished_at: '2026-12-21T06:01:00Z', applied_at: null, files: 44, bytes: 50 * 1024 * 1024, seconds: 12, previous_present: 50, counts,
  options: null, outcome: null, error: null };
const applied = { ...scan, id: 's1', seq: 1, base_scan_id: null, state: 'applied', applied_at: '2026-12-14T06:00:00Z',
  counts: { ...counts, added: 50, modified: 0, moved: 0, unchanged: 0, missing: 0, missing_alert: false }, options: { record_missing: true, parse: false },
  outcome: { imported: 50, linked: 50, skipped: 0, queued: 0, not_queued: 0 } };
const source = { id: 'a', name: 'SYS_A', root: 'C:\\dump', folder: 'SYS_A', created_at: '', updated_at: '', last_scan_id: 's1', present: 50, deleted: 0,
  last_scan: applied, latest_scan: scan };
const item = (key: string, verdict: string, extra = {}) => ({ key, path: key, size: 2048, mtime: null, sha256: 'x', verdict, prev_sha256: null, moved_from: null,
  duplicate_of: null, document_id: null, note: null, doc_id: null, doc_seq: null, doc_name: null, doc_status: null, doc_format: null, ...extra });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe('원천 장부', () => {
  it('원천이 없으면 무엇을 하는 화면인지와 추가 버튼을 보인다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ sources: [], job: null })));
    render(<SourceLedger active onNavigate={() => {}}/>);
    expect(await screen.findByRole('heading', { name: '아직 원천이 없습니다' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '원천 추가' })).toBeTruthy();
  });

  it('판정과 문서함 상태를 보이고, 사라짐이 많으면 삭제 기록을 끈 채 확인을 받아 반영한다', async () => {
    const posted: unknown[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === '/api/live/sources') return json({ sources: [source], job: null });
      if (path === '/api/live/sources/a') return json({ ...source, scans: [scan, applied] });
      if (path.startsWith('/api/live/sources/a/scans/s2/items')) {
        const verdict = new URL(path, 'http://x').searchParams.get('verdict');
        const rows = [item('새 계약.pdf', 'added'), item('계약/A.docx', 'modified', { doc_id: 'd1', doc_seq: 7, doc_status: 'completed', doc_name: 'A.docx' }),
          item('B(이동).pdf', 'moved', { moved_from: '계약/B.pdf' }), item('목록.csv', 'missing', { size: null })];
        const shown = verdict ? rows.filter(row => row.verdict === verdict) : rows;
        return json({ total: shown.length, items: shown });
      }
      if (path === '/api/live/sources/a/scans/s2/apply' && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return json({ ...scan, state: 'applying', progress: null }, 202);
      }
      throw new Error(`예상하지 못한 호출 ${path}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    render(<SourceLedger active onNavigate={() => {}}/>);

    expect(await screen.findByRole('heading', { name: 'SYS_A' })).toBeTruthy();
    expect(await screen.findByText('새 계약.pdf')).toBeTruthy();
    const filters = screen.getByRole('group', { name: '판정으로 거르기' });
    expect(within(filters).getByRole('button', { name: /추가 2/ })).toBeTruthy();
    expect(within(filters).getByRole('button', { name: /사라짐 9/ })).toBeTruthy();
    expect(within(filters).queryByRole('button', { name: /읽기 실패/ })).toBeNull();   // 0건은 칩을 그리지 않는다
    expect(screen.getByText('계약/B.pdf')).toBeTruthy();   // 이동은 이전 경로를 보인다
    expect(screen.getByText(/덤프를 덜 받았는지 확인하세요/)).toBeTruthy();
    const record = screen.getByRole('checkbox', { name: '사라진 9건을 삭제로 기록' }) as HTMLInputElement;
    expect(record.checked).toBe(false);

    await user.click(within(filters).getByRole('button', { name: /이동 1/ }));
    await waitFor(() => expect(screen.queryByText('새 계약.pdf')).toBeNull());
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('verdict=moved'))).toBe(true);

    await user.click(screen.getByRole('checkbox', { name: /파싱 접수/ }));
    await user.click(screen.getByRole('button', { name: '장부에 반영' }));
    const dialog = await screen.findByRole('dialog', { name: '장부에 반영' });
    expect(within(dialog).getByText(/새로 복사: 파일 3개.*같은 내용 1개는 한 번만/)).toBeTruthy();
    expect(within(dialog).getByText(/사라진 9건은 삭제로 기록하지 않음/)).toBeTruthy();
    expect(posted).toEqual([]);   // 확인 전에는 보내지 않는다
    await user.click(within(dialog).getByRole('button', { name: '장부에 반영' }));
    await waitFor(() => expect(posted).toEqual([{ record_missing: false, parse: true }]));
  });

  it('같은 내용과 제외 사유를 함께 보이고 경로 수와 접수 건수를 구분한다', async () => {
    const next = { ...scan, counts: { ...counts, parse_candidates: 4, needs: { ...counts.needs, unparsed: 6, left_out: 1 } } };
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      calls.push(path);
      if (path === '/api/live/sources') return json({ sources: [source], job: null });
      if (path === '/api/live/sources/a') return json({ ...source, scans: [next, applied] });
      if (path.startsWith('/api/live/sources/a/scans/s2/items')) return json({ total: 1, items: [
        item('사본.bin', 'moved', { moved_from: '이전.bin', duplicate_of: '정본.txt', note: '처리 경로 없음' }),
      ] });
      if (path.startsWith('/api/live/sources/a/items')) return json({ total: 0, items: [] });
      throw new Error(path);
    }));
    const user = userEvent.setup();
    render(<SourceLedger active onNavigate={() => {}}/>);
    expect(await screen.findByText('정본.txt')).toBeTruthy();
    expect(screen.getByText('이전.bin')).toBeTruthy();
    expect(screen.getByText('처리 경로 없음')).toBeTruthy();
    expect(screen.getByRole('checkbox', { name: /파싱 접수.*약 4건/ })).toBeTruthy();
    await user.click(screen.getByRole('button', { name: /가져오지 않음 1/ }));
    await waitFor(() => expect(calls.some(path => path.includes('need=left_out'))).toBe(true));
    await user.click(screen.getByRole('tab', { name: /^장부/ }));
    const download = await screen.findByRole('link', { name: /현재 문서 전체 JSONL/ });
    expect(download.getAttribute('href')).toBe('/api/live/sources/a/document-set.jsonl');
    expect(calls.some(path => path.includes('document-set'))).toBe(false);
  });

  it('반영된 OpenCode 비교에서도 가져오지 않은 경로를 다시 확인한다', async () => {
    const done = { ...applied, options: { ...applied.options, via: 'agent' }, outcome: { ...applied.outcome, left_out: 1 } };
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === '/api/live/sources') return json({ sources: [{ ...source, latest_scan: done }], job: null });
      if (path === '/api/live/sources/a') return json({ ...source, scans: [done] });
      if (path.startsWith('/api/live/sources/a/scans/s1/items')) {
        const skipped = item('폴더/제외.bin', 'added', { note: '처리 경로가 없는 형식이라 문서함에 넣지 않음' });
        return path.includes('need=left_out') ? json({ total: 1, items: [skipped] })
          : json({ total: 2, items: [item('처리.txt', 'added'), skipped] });
      }
      throw new Error(path);
    }));
    const user = userEvent.setup();
    render(<SourceLedger active onNavigate={() => {}}/>);
    expect(await screen.findByText('처리.txt')).toBeTruthy();
    const toggle = screen.getByRole('button', { name: /가져오지 않음 1/ });
    await user.click(toggle);
    await waitFor(() => expect(screen.queryByText('처리.txt')).toBeNull());
    expect(screen.getByText('폴더/제외.bin')).toBeTruthy();
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    await user.click(toggle);
    expect(await screen.findByText('처리.txt')).toBeTruthy();
  });

  it('OpenCode가 반영한 비교를 표시하고, 원천은 확인을 받아 장부만 지운다', async () => {
    const byAgent = { ...applied, options: { record_missing: true, parse: false, via: 'agent' } };
    const removed: string[] = [];
    let gone = false;
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === '/api/live/sources') return json({ sources: gone ? [] : [{ ...source, latest_scan: byAgent, last_scan: byAgent }], job: null });
      if (path === '/api/live/sources/a' && init?.method === 'DELETE') { removed.push(path); gone = true; return json(null, 204); }
      if (path === '/api/live/sources/a') return json({ ...source, scans: [byAgent] });
      if (path.startsWith('/api/live/sources/a/scans/s1/items')) return json({ total: 0, items: [] });
      if (path === '/api/live/import/roots') return json({ roots: [{ index: 0, path: 'C:\\dump', name: 'dump' }], notes: [], default: false, setting: '' });
      if (path.startsWith('/api/live/import/entries')) return json({ parent: null, folders: [], files: [], truncated: false });
      throw new Error(`예상하지 못한 호출 ${path}`);
    }));
    const user = userEvent.setup();
    render(<SourceLedger active onNavigate={() => {}}/>);

    expect(await screen.findByRole('tab', { name: /비교 #1/ })).toBeTruthy();
    expect(await screen.findByText(/OpenCode에서 반영/)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '이름·폴더 고치기' }));
    const editor = await screen.findByRole('dialog', { name: '원천 고치기' });
    expect((within(editor).getByRole('textbox') as HTMLInputElement).disabled).toBe(false);   // 이름은 반영한 뒤에도 고친다
    await user.click(within(editor).getByRole('button', { name: '원천 지우기' }));
    const confirm = await screen.findByRole('dialog', { name: '원천 지우기' });
    expect(within(confirm).getByText(/문서함의 문서와 원래 폴더의 파일은 그대로입니다/)).toBeTruthy();
    expect(removed).toEqual([]);
    await user.click(within(confirm).getByRole('button', { name: '지우기' }));
    await waitFor(() => expect(removed).toEqual(['/api/live/sources/a']));
    expect(await screen.findByRole('heading', { name: '아직 원천이 없습니다' })).toBeTruthy();
  });
});
