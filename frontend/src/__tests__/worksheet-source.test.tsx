import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { WorksheetSource } from '../compare/SourceViewer';
import type { Worksheet } from '../compare/SourceViewer';

afterEach(cleanup);

const long = '냉동고 온도 기록계가 허용 범위를 벗어났다. '.repeat(40) + '끝 문장.';
const sheet = (over: Partial<Worksheet> = {}): Worksheet => ({
  kind: 'sheet', sheets: ['점검 기록'], sheet: '점검 기록', first_row: 1, cell: 'B2', columns: ['A', 'B', 'C', 'D'],
  rows: [['', '점검 내용', '판정', ''], ['', long, '재평가', '숨긴 값'], ['', '첫째 줄\n둘째 줄', '적합', '']],
  widths: [19, 420, 98, 0], hidden: [false, false, false, true], cut: [], ...over,
});

describe('원문 대조의 XLSX 원본 칸', () => {
  it('원본 열 너비로 그리고, 긴 값과 칸 속 줄바꿈을 자르지 않고 칸 안에서 줄을 바꾼다', () => {
    render(<WorksheetSource data={sheet()} onLocation={vi.fn()} />);
    const table = within(screen.getByRole('region', { name: '시트 원본 셀 값' })).getByRole('table');
    expect(table.className).toBe('is-sized');
    expect([...table.querySelectorAll('col')].map(col => col.style.width)).toEqual(['46px', '28px', '420px', '98px', '64px']);
    expect(table.style.width).toBe(`${46 + 28 + 420 + 98 + 64}px`);
    const cells = [...table.querySelectorAll('tbody tr')].map(row => [...row.querySelectorAll('td')]);
    expect(cells[1][1].textContent).toBe(long);
    expect(cells[1][1].className).toBe('is-cell');
    expect(cells[2][1].textContent).toBe('첫째 줄\n둘째 줄');
    expect(within(table).getByRole('columnheader', { name: 'D숨김' })).toBeTruthy();
  });

  it('Excel 한 칸 한도를 넘어 앞부분만 받은 칸은 잘렸다고 밝힌다', () => {
    render(<WorksheetSource data={sheet({ cut: [[1, 1, 40000]] })} onLocation={vi.fn()} />);
    expect(screen.getByText(/원본 칸 40,000자 중 앞 1,005자만 보입니다/)).toBeTruthy();
  });

  it('열 너비를 모르는 예전 응답은 내용에 맞춰 그리되 줄은 바꾼다', () => {
    render(<WorksheetSource data={sheet({ widths: undefined, hidden: undefined, cut: undefined })} onLocation={vi.fn()} />);
    const table = within(screen.getByRole('region', { name: '시트 원본 셀 값' })).getByRole('table');
    expect(table.className).toBe('');
    expect(table.querySelector('colgroup')).toBeNull();
    expect(table.querySelectorAll('tbody tr')[1].querySelectorAll('td')[1].textContent).toBe(long);
  });
});
