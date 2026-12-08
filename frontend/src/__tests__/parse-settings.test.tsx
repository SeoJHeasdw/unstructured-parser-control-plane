import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ParseSettings from '../ParseSettings';
import { ParseOptionsForm } from '../compare/QcGate';
import type { ParsePolicy } from '../api/live';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
const policies: ParsePolicy[] = [
  { key: 'xlsx_hidden', label: '숨긴 행·열', group: 'Excel', formats: ['XLSM', 'XLSX'], default: 'exclude', value: 'exclude', origin: 'default',
    reason: 'Excel 화면에 보이는 칸이 사람이 확인한 값이다.', checked_by_source: true,
    choices: [{ value: 'exclude', label: '빼기 — Excel 화면에 보이는 칸만' }, { value: 'include', label: '넣기 — 숨긴 칸도 결과에' }] },
  { key: 'pptx_notes', label: '발표자 메모', group: 'PowerPoint', formats: ['PPTX'], default: 'include', value: 'exclude', origin: 'saved',
    reason: '메모에 검토 의견·근거 수치가 자주 있다.', checked_by_source: true,
    choices: [{ value: 'include', label: '넣기 — 슬라이드 내용 끝에' }, { value: 'exclude', label: '빼기 — 슬라이드 화면의 글만' }] },
  { key: 'image_description', label: '그림 설명(모델 생성)', group: '그림', formats: ['PDF', 'PPTX', 'XLSX'], default: 'off', value: 'off', origin: 'default',
    reason: '모델이 만든 설명은 원본 글자가 아니다.', checked_by_source: false,
    choices: [{ value: 'off', label: '넣지 않음 — 그림 속 글자만' }, { value: 'on', label: '넣기 — 모델이 만든 설명을' }] },
];

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('파싱 설정 화면', () => {
  it('서버 목록을 묶음별로 그리고 추천값·지금 값의 출처를 보인다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ policies })));
    render(<ParseSettings />);
    const notes = await screen.findByRole('group', { name: /발표자 메모/ });
    expect(within(notes).getByRole('radio', { name: /빼기/ })).toHaveProperty('checked', true);
    expect(within(notes).getByText('추천').closest('label')?.textContent).toContain('넣기');
    expect(within(notes).getByText('지금 값: 이 화면에서 저장한 값')).toBeTruthy();
    expect(within(notes).getByText(/추천 이유 · 메모에/)).toBeTruthy();
    expect(screen.getAllByRole('heading', { level: 2 }).map(h => h.textContent)).toEqual(['Excel', 'PowerPoint', '그림']);
    expect(within(screen.getByRole('group', { name: /숨긴 행·열/ })).queryByRole('button', { name: '저장값 지우기' })).toBeNull();
  });

  it('값을 고르면 바로 저장하고, 저장값 지우기는 null을 보낸다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method !== 'PUT') return json({ policies });
      const values = JSON.parse(String(init.body)).values as Record<string, string | null>;
      return json({ policies: policies.map(p => p.key in values ? { ...p, value: values[p.key] ?? p.default, origin: values[p.key] === null ? 'default' : 'saved' } : p) });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<ParseSettings />);
    const hidden = await screen.findByRole('group', { name: /숨긴 행·열/ });
    await user.click(within(hidden).getByRole('radio', { name: /넣기/ }));
    expect(fetchMock).toHaveBeenLastCalledWith('/api/live/parse-settings', expect.objectContaining({ method: 'PUT', body: JSON.stringify({ values: { xlsx_hidden: 'include' } }) }));
    expect(await screen.findByRole('status')).toHaveProperty('textContent', '숨긴 행·열: 저장했습니다. 새로 파싱하는 문서부터 적용됩니다.');
    await user.click(within(screen.getByRole('group', { name: /발표자 메모/ })).getByRole('button', { name: '저장값 지우기' }));
    expect(fetchMock).toHaveBeenLastCalledWith('/api/live/parse-settings', expect.objectContaining({ body: JSON.stringify({ values: { pptx_notes: null } }) }));
    expect(within(await screen.findByRole('group', { name: /발표자 메모/ })).getByText('지금 값: 추천 기본값')).toBeTruthy();
  });
});

describe('문서별 파싱 옵션', () => {
  it('그 형식에 맞는 항목만 같은 목록으로 그리고 고른 값만 보낸다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(async () => json({ policies })));
    const onProcess = vi.fn();
    render(<ParseOptionsForm format="pptx" busy={false} onProcess={onProcess} />);
    const form = await screen.findByRole('form', { name: '파싱 옵션' });
    expect(within(form).getAllByRole('combobox').map(select => select.closest('label')?.firstChild?.textContent)).toEqual(['발표자 메모', '그림 설명(모델 생성)']);
    expect(within(form).getByRole('option', { name: '파싱 설정대로(빼기)' })).toBeTruthy();
    expect(within(form).getByRole('button', { name: '옵션으로 다시 파싱' })).toHaveProperty('disabled', true);
    await user.selectOptions(within(form).getByRole('combobox', { name: /발표자 메모/ }), 'include');
    await user.click(within(form).getByRole('button', { name: '옵션으로 다시 파싱' }));
    expect(onProcess).toHaveBeenCalledWith({ pptx_notes: 'include' });
  });
});
