import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import EdgeCases from '../EdgeCases';
import type { EdgeCaseCatalog } from '../api/live';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
const catalog: EdgeCaseCatalog = {
  groups: ['Excel', 'Word', '그림'],
  kinds: { rule: '늘 같은 처리', setting: '파싱 설정으로 고름', person: '사람 확인으로 보냄' },
  cases: [
    { id: 'xlsx-number-format', group: 'Excel', title: '표시 형식', trap: '저장값은 47인데 화면에는 00047', failure: '저장값 47이 나온다',
      handling: 'Excel이 그리는 표시 형식대로 쓴다', kind: 'rule', check: '저장값과 화면 표기를 같은 값으로 본다',
      tests: ['test_visible_content.py::test_number_formats_show_what_excel_shows'], samples: ['samples/a.xlsx'], policy: null },
    { id: 'docx-comments', group: 'Word', title: '메모(댓글)', trap: '검토자가 메모를 단 문서', failure: '메모가 빠진다',
      handling: '본문 뒤에 넣는다', kind: 'setting', check: '', tests: ['test_parse_policy.py::test_word'], samples: [],
      policy: { key: 'docx_comments', label: 'Word 메모(댓글)', default: 'include', value: 'exclude',
        choices: [{ value: 'include', label: '넣기 — 본문 뒤에' }, { value: 'exclude', label: '빼기 — 본문만' }] } },
    { id: 'image-human', group: '그림', title: '사진·스캔 이미지', trap: '명판 사진', failure: 'OCR을 믿는다',
      handling: '사람이 대조한다', kind: 'person', check: '', tests: ['test_verify.py::test_image'], samples: [], policy: null },
  ],
};

afterEach(() => { cleanup(); vi.unstubAllGlobals(); history.replaceState(null, '', '/'); });

const rowOf = (title: string) => screen.getByRole('button', { name: title }).closest('tr')!;
const titles = () => screen.queryAllByRole('button').filter(button => button.classList.contains('ec-title')).map(button => button.textContent);

describe('엣지 케이스 화면', () => {
  it('형식별 표 한 줄에 함정·흔한 결과·콘솔의 처리·방식·근거 수를 두고, 펼치면 자동 대조·시험·표본·설정 값이 나온다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(async () => json(catalog)));
    const navigate = vi.fn();
    render(<EdgeCases onNavigate={navigate}/>);
    const table = await screen.findByRole('table');
    expect(within(table).getAllByRole('columnheader').map(cell => cell.textContent)).toEqual(['문서의 함정', '흔한 파서 결과', '콘솔의 처리', '처리 방식', '근거']);
    expect(within(table).getAllByRole('rowgroup').slice(1).map(group => group.getAttribute('aria-label'))).toEqual(['Excel', 'Word', '그림']);
    const format = rowOf('표시 형식');
    expect(within(format).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['저장값 47이 나온다', 'Excel이 그리는 표시 형식대로 쓴다', '늘 같은 처리', '시험 1표본 1']);
    expect(screen.queryByText('tests/test_visible_content.py::test_number_formats_show_what_excel_shows')).toBeNull();
    await user.click(screen.getByRole('button', { name: '표시 형식' }));
    expect(screen.getByRole('button', { name: '표시 형식' }).getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByText('tests/test_visible_content.py::test_number_formats_show_what_excel_shows')).toBeTruthy();
    expect(screen.getByText('samples/a.xlsx')).toBeTruthy();
    expect(screen.getByText('저장값과 화면 표기를 같은 값으로 본다')).toBeTruthy();
    expect(screen.getByRole('link', { name: /이 항목 주소/ }).getAttribute('href')).toBe('/?view=edgecases&edge=xlsx-number-format');
    const comments = rowOf('메모(댓글)');
    expect(within(comments).getByText('추천과 다름')).toBeTruthy();
    expect(comments.textContent).toContain('지금 빼기');
    await user.click(within(comments).getByText('메모가 빠진다'));
    const settings = screen.getByRole('link', { name: /파싱 설정에서 바꾸기/ });
    expect(settings.getAttribute('href')).toBe('/?view=parsing&policy=docx_comments');
    await user.click(settings);
    expect(navigate).toHaveBeenCalledWith({ page: 'parsing', policy: 'docx_comments' });
    await user.click(screen.getByRole('button', { name: '모두 펼치기' }));
    expect(screen.getAllByRole('button').filter(button => button.classList.contains('ec-title')).every(button => button.getAttribute('aria-expanded') === 'true')).toBe(true);
    await user.click(screen.getByRole('button', { name: '모두 접기' }));
    expect(screen.queryByText('samples/a.xlsx')).toBeNull();
  });

  it('처리 방식·형식·찾기(시험 이름까지)로 좁히고, 개수는 다른 조건을 따른다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(async () => json(catalog)));
    render(<EdgeCases onNavigate={() => {}}/>);
    const kinds = await screen.findByRole('group', { name: '처리 방식' });
    await user.click(within(kinds).getByRole('button', { name: /사람 확인으로 보냄/ }));
    expect(titles()).toEqual(['사진·스캔 이미지']);
    expect(within(screen.getByRole('group', { name: '형식' })).getByRole('button', { name: 'Word 0' })).toHaveProperty('disabled', true);
    await user.click(within(kinds).getByRole('button', { name: /전체/ }));
    await user.click(within(screen.getByRole('group', { name: '형식' })).getByRole('button', { name: 'Word 1' }));
    expect(titles()).toEqual(['메모(댓글)']);
    await user.click(screen.getByRole('button', { name: '조건 지우기' }));
    await user.type(screen.getByRole('searchbox', { name: '엣지 케이스 찾기' }), 'test_image');
    expect(titles()).toEqual(['사진·스캔 이미지']);
    expect(within(kinds).getByRole('button', { name: /늘 같은 처리/ }).textContent).toContain('0');
    await user.clear(screen.getByRole('searchbox', { name: '엣지 케이스 찾기' }));
    await user.type(screen.getByRole('searchbox', { name: '엣지 케이스 찾기' }), '00047');
    expect(titles()).toEqual(['표시 형식']);
    expect(screen.getByRole('table').querySelector('mark')?.textContent).toBe('00047');
    await user.clear(screen.getByRole('searchbox', { name: '엣지 케이스 찾기' }));
    await user.type(screen.getByRole('searchbox', { name: '엣지 케이스 찾기' }), '없는말');
    expect(screen.getByText('조건에 맞는 엣지 케이스가 없습니다.')).toBeTruthy();
  });

  it('주소로 받은 항목은 조건을 지우고 펼친다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(catalog)));
    render(<EdgeCases focus="image-human" onNavigate={() => {}}/>);
    expect(await screen.findByText('tests/test_verify.py::test_image')).toBeTruthy();
    expect(screen.getByRole('button', { name: '사진·스캔 이미지' }).getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByRole('button', { name: '표시 형식' }).getAttribute('aria-expanded')).toBe('false');
  });
});
