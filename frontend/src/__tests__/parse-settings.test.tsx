import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ParseSettings from '../ParseSettings';
import { ParseOptionsForm, QcPanel } from '../compare/QcGate';
import type { LiveDoc } from '../api/live';
import type { ParsePolicy } from '../api/live';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
const policies: ParsePolicy[] = [
  { key: 'xlsx_hidden', label: '숨긴 행·열', group: 'Excel', formats: ['XLSM', 'XLSX'], default: 'exclude', value: 'exclude', origin: 'default',
    reason: 'Excel 화면에 보이는 칸이 사람이 확인한 값이다.', checked_by_source: true,
    choices: [{ value: 'exclude', label: '빼기 — Excel 화면에 보이는 칸만' }, { value: 'include', label: '넣기 — 숨긴 칸도 결과에' }] },
  { key: 'pptx_notes', label: '발표자 메모', group: 'PowerPoint', formats: ['PPTX'], default: 'include', value: 'exclude', origin: 'saved',
    reason: '메모에 검토 의견·근거 수치가 자주 있다.', checked_by_source: true,
    choices: [{ value: 'include', label: '넣기 — 슬라이드 내용 끝에' }, { value: 'exclude', label: '빼기 — 슬라이드 화면의 글만' }] },
  { key: 'image_description', label: '그림 설명(모델 생성)', group: '그림', formats: ['PDF', 'PPTX', 'XLSX'], default: 'diagram', value: 'diagram', origin: 'default',
    reason: '모델이 만든 설명은 원본 글자가 아니다.', checked_by_source: false,
    choices: [{ value: 'diagram', label: '도식의 연결만' }, { value: 'off', label: '넣지 않음 — 그림 속 글자만' }, { value: 'on', label: '모두 넣기 — 모델이 만든 설명을' }] },
];

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('파싱 설정 화면', () => {
  it('항목마다 한 줄에 이유·선택지·지금 값의 출처를 두고, 추천과 다른 값을 위에 센다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ policies })));
    render(<ParseSettings onNavigate={() => {}} />);
    const notes = await screen.findByRole('radiogroup', { name: '발표자 메모' });
    const guide = screen.getByRole('note', { name: '파싱 설정 적용 안내' });
    expect(guide.textContent).toContain('문서 상세의 ‘파싱 옵션’');
    expect(guide.textContent).toContain('기존 결과는 다시 파싱해야 바뀝니다.');
    expect(within(notes).getByRole('radio', { name: /빼기/ })).toHaveProperty('checked', true);
    expect(within(notes).getByText('추천').closest('label')?.textContent).toContain('넣기');
    const row = notes.closest('section')!;
    expect(row.className).toContain('is-off');
    expect(within(row).getByText('이 화면에서 저장')).toBeTruthy();
    expect(within(row).getByText('추천과 다름')).toBeTruthy();
    expect(within(row).getByText(/메모에 검토 의견/)).toBeTruthy();
    expect(screen.getAllByRole('heading', { level: 2 }).map(h => h.textContent)).toEqual(['Excel', 'PowerPoint', '그림']);
    expect(screen.getByText(/추천과 다름/, { selector: '.ps-summary span' }).textContent).toBe('추천과 다름 1');
    const hidden = screen.getByRole('radiogroup', { name: '숨긴 행·열' }).closest('section')!;
    expect(within(hidden).queryByRole('button', { name: '저장값 지우기' })).toBeNull();
    expect(within(hidden).getByText('추천 기본값')).toBeTruthy();
    expect(within(screen.getByRole('radiogroup', { name: '그림 설명(모델 생성)' }).closest('section')!).getByText(/원본 글자는 이 값을 따르지 않습니다/)).toBeTruthy();
    await userEvent.setup().click(screen.getByRole('checkbox', { name: '추천과 다른 항목만' }));
    expect(screen.getAllByRole('radiogroup').map(group => group.getAttribute('aria-labelledby') && document.getElementById(group.getAttribute('aria-labelledby')!)?.textContent)).toEqual(['발표자 메모']);
  });

  it('값을 고르면 바로 저장하고 그 줄에 알리며, 저장값 지우기는 null을 보낸다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method !== 'PUT') return json({ policies });
      const values = JSON.parse(String(init.body)).values as Record<string, string | null>;
      return json({ policies: policies.map(p => p.key in values ? { ...p, value: values[p.key] ?? p.default, origin: values[p.key] === null ? 'default' : 'saved' } : p) });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<ParseSettings onNavigate={() => {}} />);
    await user.click(within(await screen.findByRole('radiogroup', { name: '숨긴 행·열' })).getByRole('radio', { name: /넣기/ }));
    expect(fetchMock).toHaveBeenLastCalledWith('/api/live/parse-settings', expect.objectContaining({ method: 'PUT', body: JSON.stringify({ values: { xlsx_hidden: 'include' } }) }));
    const hidden = screen.getByRole('radiogroup', { name: '숨긴 행·열' }).closest('section')!;
    expect(within(hidden).getByRole('status').textContent).toBe('저장함 · 새 파싱부터');
    await user.click(within(screen.getByRole('radiogroup', { name: '발표자 메모' }).closest('section')!).getByRole('button', { name: '저장값 지우기' }));
    expect(fetchMock).toHaveBeenLastCalledWith('/api/live/parse-settings', expect.objectContaining({ body: JSON.stringify({ values: { pptx_notes: null } }) }));
    expect(within(screen.getByRole('radiogroup', { name: '발표자 메모' }).closest('section')!).getByText('추천 기본값')).toBeTruthy();
  });

  it('짚은 항목을 강조하고, 항목마다 왜 갈리는지 적은 엣지 케이스로 간다', async () => {
    const paired = policies.map(p => ({ ...p, edge_cases: [{ id: `case-${p.key.replace(/_/g, '-')}`, title: `${p.label} 함정` }] }));
    vi.stubGlobal('fetch', vi.fn(async () => json({ policies: paired })));
    const navigate = vi.fn();
    render(<ParseSettings focus="pptx_notes" onNavigate={navigate} />);
    const row = (await screen.findByRole('radiogroup', { name: '발표자 메모' })).closest('section')!;
    expect(row.className).toContain('is-target');
    const link = within(row).getByRole('link', { name: /엣지 케이스 · 발표자 메모 함정/ });
    expect(link.getAttribute('href')).toBe('/?view=edgecases&edge=case-pptx-notes');
    await userEvent.setup().click(link);
    expect(navigate).toHaveBeenCalledWith({ page: 'edgecases', edge: 'case-pptx-notes' });
  });

  it('그룹과 검색어를 함께 적용하고 접힌 설명에서 찾은 항목만 펼친다', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async () => json({ policies }));
    vi.stubGlobal('fetch', fetchMock);
    render(<ParseSettings onNavigate={() => {}} />);
    const search = await screen.findByRole('searchbox', { name: '파싱 설정 검색' });
    const group = screen.getByRole('navigation', { name: '파싱 설정 그룹' });
    await user.click(within(group).getByRole('button', { name: /PowerPoint/ }));
    expect(screen.getAllByRole('radiogroup')).toHaveLength(1);
    const notes = screen.getByRole('button', { name: '발표자 메모' });
    expect(notes.getAttribute('aria-expanded')).toBe('false');
    await user.type(search, 'pptx 근거');
    expect(notes.getAttribute('aria-expanded')).toBe('true');
    await user.click(screen.getByRole('button', { name: '설명 접기' }));
    expect(notes.getAttribute('aria-expanded')).toBe('false');
    await user.type(search, ' 없는값');
    await user.click(screen.getByRole('button', { name: '필터 초기화' }));
    expect(document.activeElement).toBe(search);
    expect(screen.getAllByRole('radiogroup')).toHaveLength(policies.length);
    await user.click(screen.getByRole('button', { name: '설명 펼치기' }));
    expect(screen.getByRole('button', { name: '숨긴 행·열' }).getAttribute('aria-expanded')).toBe('true');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('항목 주소로 다시 들어오면 필터를 풀고 해당 항목을 펼치며 저장할 때 필터를 유지한다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(async () => json({ policies })));
    const view = render(<ParseSettings onNavigate={() => {}} />);
    const search = await screen.findByRole('searchbox');
    await user.type(search, '숨긴 행');
    view.rerender(<ParseSettings focus="pptx_notes" onNavigate={() => {}} />);
    expect(search).toHaveProperty('value', '');
    expect(screen.getByRole('button', { name: '발표자 메모' }).getAttribute('aria-expanded')).toBe('true');
    const onlyOff = screen.getByRole('checkbox', { name: '추천과 다른 항목만' });
    await user.click(onlyOff);
    await user.click(screen.getByRole('button', { name: '저장값 지우기' }));
    await screen.findByText('저장함 · 새 파싱부터');
    expect(onlyOff).toHaveProperty('checked', true);
  });

  it('읽기 실패 시 다시 시도할 수 있고 저장이 실패하면 기존 선택과 키보드 초점을 유지한다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json({ detail: '설정 조회 실패' }, 500))
      .mockResolvedValueOnce(json({ policies })).mockResolvedValueOnce(json({ detail: '저장 권한 없음' }, 403)));
    render(<ParseSettings onNavigate={() => {}} />);
    await user.click(await screen.findByRole('button', { name: '다시 시도' }));
    const choices = within(await screen.findByRole('radiogroup', { name: '숨긴 행·열' }));
    const include = choices.getByRole('radio', { name: /넣기/ });
    await user.click(include);
    expect((await screen.findByRole('alert')).textContent).toContain('저장 권한 없음');
    expect(document.activeElement).toBe(include);
    expect(choices.getByRole('radio', { name: /빼기/ })).toHaveProperty('checked', true);
    expect(include).toHaveProperty('checked', false);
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

  it('문서 상세에서는 접어 두고, 파서가 고른 구분자가 확실하지 않을 때만 펼쳐 둔다', async () => {
    const panel = async (reasons: object[]) => {
      vi.stubGlobal('fetch', vi.fn(async (url: string) => json(String(url).includes('/verify')
        ? { spots_total: 0, spots: [], summary: { high: 0 }, checks: [], rule_version: 'v', gate: { state: 'undetermined', label: '판정 불가', unresolved: 0, reasons } }
        : { policies })));
      const doc = { id: 'd', name: '원천.csv', format: 'CSV', status: 'completed', updated_at: '2026-12-22T00:00:00Z' } as LiveDoc;
      const { container, unmount } = render(<QcPanel doc={doc} busy={false} onCompare={vi.fn()} onProcess={vi.fn()} />);
      expect(await screen.findByText('판정하지 못한 이유')).toBeTruthy();
      const options = container.querySelector<HTMLDetailsElement>('.qc-options')!;
      expect(options.querySelector('summary')!.textContent).toBe('파싱 옵션');
      const { open } = options;
      unmount();
      return open;
    };
    expect(await panel([{ code: 'scan_pages', blocking: true, message: '스캔 쪽 3개' }])).toBe(false);
    expect(await panel([{ code: 'delimiter_ambiguous', blocking: true, message: '구분자 후보가 둘입니다.', delimiter: ',', alternatives: [';'] }])).toBe(true);
  });
});
