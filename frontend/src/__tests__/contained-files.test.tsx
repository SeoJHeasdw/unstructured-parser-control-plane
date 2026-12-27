import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ContainedFiles, InsideOf, useContained } from '../ContainedFiles';
import type { Contained, LiveDoc } from '../api/live';
import type { WorkspaceRoute } from '../navigation';

/* 합성 문서만 쓴다. */
const doc = { id: 'm1', name: '송부.eml', format: 'EML', size_bytes: 10, status: 'completed', created_at: '2026-12-27T00:00:00Z', updated_at: '2026-12-27T00:00:00Z', parser: 'python-eml', error: null } as LiveDoc;
const child = (id: string, seq: number, status: 'completed' | 'processing' | 'failed', error_code: string | null = null) => ({ id, seq, name: id, format: 'TXT', status, error_code });
const file = { address: '1.2', size_bytes: 1024, note: null, unread: false, unread_inside: 0, reason: null };
const mail: Contained = { unread: 2, working: 0, inside: [], files: [
  { ...file, name: '성적서.txt', document: child('t1', 8, 'completed') },
  { ...file, name: '보고서.hwp', note: 'unsupported', unread: true, reason: '처리 경로가 없는 형식', document: null },
  { ...file, name: '자료.zip', unread_inside: 1, document: child('z1', 9, 'completed') },
  { ...file, name: '빈.txt', size_bytes: 0, note: 'empty', reason: '0바이트 파일', document: null },
] };

function Panel({ onNavigate, onSettled = () => { } }: { onNavigate: (route: WorkspaceRoute) => void; onSettled?: () => void }) {
  const data = useContained(doc, onSettled);
  return <><InsideOf data={data} onNavigate={onNavigate}/><ContainedFiles doc={doc} data={data} onNavigate={onNavigate}/></>;
}
const serve = (...answers: Contained[]) => {
  const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => answers.length > 1 ? answers.shift() : answers[0] }) as Response);
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
};
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('읽은 첨부는 문서로 열고, 읽지 않은 첨부는 이유와 함께 판정을 막는다고 알린다', async () => {
  serve(mail);
  const go = vi.fn();
  render(<Panel onNavigate={go}/>);
  const list = await screen.findByRole('region', { name: '메일 첨부' });
  expect(within(list).getByRole('status').textContent).toContain('읽지 않은 파일이 2개');
  const rows = within(list).getAllByRole('listitem');
  expect(rows[1].textContent).toContain('처리 경로가 없는 형식');
  expect(within(rows[1]).queryByRole('link')).toBeNull();
  expect(rows[2].textContent).toContain('안쪽 1개 읽지 않음');
  expect(rows[3].textContent).toContain('읽을 것 없음');
  await userEvent.click(within(rows[0]).getByRole('link', { name: /성적서/ }));
  expect(go).toHaveBeenCalledWith({ page: 'live', doc: 't1' });
});

it('첨부를 파싱하는 동안 다시 묻고, 끝나면 이 문서의 판정을 새로 읽게 한다', async () => {
  const going = { ...mail, unread: 1, working: 1, files: [{ ...file, name: '성적서.txt', unread: true, reason: '파싱하는 중', document: child('t1', 8, 'processing') }] };
  const done = { ...mail, unread: 0, files: [{ ...file, name: '성적서.txt', document: child('t1', 8, 'completed') }] };
  const fetchMock = serve(going, done);
  const settled = vi.fn();
  render(<Panel onNavigate={() => { }} onSettled={settled}/>);
  expect((await screen.findByRole('status')).textContent).toContain('1개를 파싱하고 있습니다');
  await waitFor(() => expect(settled).toHaveBeenCalledTimes(1), { timeout: 4000 });
  expect(screen.queryByRole('status')).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

it('첨부 문서에는 어느 메일에 붙어 있었는지 보인다', async () => {
  const parent = (id: string, seq: number) => ({ id, seq, name: `${id}.eml`, format: 'EML' });
  serve({ files: [], unread: 0, working: 0, inside: [parent('p1', 3), parent('p2', 5)] });
  const go = vi.fn();
  render(<Panel onNavigate={go}/>);
  await userEvent.click(await screen.findByRole('link', { name: 'D3 p1.eml' }));
  expect(go).toHaveBeenCalledWith({ page: 'live', doc: 'p1' });
  expect(screen.getByText('같은 파일이 든 문서 1개 더')).toBeTruthy();
});

it('예전 서버처럼 이 목록이 없으면 아무것도 그리지 않는다', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 404, json: async () => ({ detail: 'Not Found' }) }) as Response));
  const { container } = render(<Panel onNavigate={() => { }}/>);
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  expect(container.textContent).toBe('');
});
