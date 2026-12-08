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

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('엣지 케이스 화면', () => {
  it('항목마다 함정·흔한 결과·콘솔의 처리와 근거 시험을 보이고, 설정 항목은 지금 값과 설정으로 가는 단추를 둔다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(async () => json(catalog)));
    const onOpenSettings = vi.fn();
    render(<EdgeCases onOpenSettings={onOpenSettings}/>);
    const card = await screen.findByRole('article', { name: '표시 형식' });
    expect(within(card).getByText('흔한 파서 결과').nextSibling?.textContent).toBe('저장값 47이 나온다');
    expect(within(card).getByText('근거 시험 1개 · 합성 표본 1개')).toBeTruthy();
    expect(within(card).getByText('test_visible_content.py::test_number_formats_show_what_excel_shows')).toBeTruthy();
    const comments = screen.getByRole('article', { name: '메모(댓글)' });
    expect(comments.textContent).toContain('지금 빼기 (추천 넣기)');
    await user.click(within(comments).getByRole('button', { name: /설정에서 바꾸기/ }));
    expect(onOpenSettings).toHaveBeenCalled();
  });

  it('처리 방식·형식·찾기로 좁힌다', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(async () => json(catalog)));
    render(<EdgeCases onOpenSettings={() => {}}/>);
    const kinds = await screen.findByRole('group', { name: '처리 방식' });
    await user.click(within(kinds).getByRole('button', { name: /사람 확인으로 보냄/ }));
    expect(screen.getAllByRole('article').map(card => card.getAttribute('aria-labelledby'))).toEqual(['ec-image-human']);
    await user.click(within(kinds).getByRole('button', { name: /사람 확인으로 보냄/ }));
    await user.click(within(screen.getByRole('group', { name: '형식' })).getByRole('button', { name: 'Word 1' }));
    expect(screen.getAllByRole('article')).toHaveLength(1);
    await user.click(within(screen.getByRole('group', { name: '형식' })).getByRole('button', { name: '전체 3' }));
    await user.type(screen.getByRole('searchbox', { name: '엣지 케이스 찾기' }), '00047');
    expect(screen.getAllByRole('article').map(card => card.getAttribute('aria-labelledby'))).toEqual(['ec-xlsx-number-format']);
    await user.clear(screen.getByRole('searchbox', { name: '엣지 케이스 찾기' }));
    await user.type(screen.getByRole('searchbox', { name: '엣지 케이스 찾기' }), '없는말');
    expect(screen.getByText('조건에 맞는 엣지 케이스가 없습니다.')).toBeTruthy();
  });
});
