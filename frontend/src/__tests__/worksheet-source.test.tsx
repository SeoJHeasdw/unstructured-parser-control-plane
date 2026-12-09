import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { WorksheetSource } from '../compare/SourceViewer';
import type { Worksheet } from '../compare/SourceViewer';
import { clampColumnWidth, fitColumnWidth } from '../compare/worksheet';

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
    expect([...table.querySelectorAll('col')].map(col => col.style.width)).toEqual(['46px', '28px', '420px', '98px', '14px']);
    expect(table.style.width).toBe(`${46 + 28 + 420 + 98 + 14}px`);
    const cells = [...table.querySelectorAll('tbody tr')].map(row => [...row.querySelectorAll('td')]);
    expect(cells[1][1].textContent).toBe(long);
    expect(cells[1][1].className).toBe('is-cell');
    expect(cells[2][1].textContent).toBe('첫째 줄\n둘째 줄');
    expect(within(table).getByRole('columnheader', { name: 'D숨김' })).toBeTruthy();
  });

  it('원본 칸의 가로·세로 맞춤(가운데 정렬, 숫자 오른쪽 등)을 그대로 그린다', () => {
    render(<WorksheetSource data={sheet({ align: [[0, 1, 'center', 'middle'], [2, 2, 'right', null]] })} onLocation={vi.fn()} />);
    const table = within(screen.getByRole('region', { name: '시트 원본 셀 값' })).getByRole('table');
    const cells = [...table.querySelectorAll('tbody tr')].map(row => [...row.querySelectorAll('td')]);
    expect([cells[0][1].style.textAlign, cells[0][1].style.verticalAlign]).toEqual(['center', 'middle']);
    expect([cells[2][2].style.textAlign, cells[2][2].style.verticalAlign]).toEqual(['right', '']);
    expect(cells[1][1].getAttribute('style')).toBeNull(); // 맞춤을 정하지 않은 칸은 기본(왼쪽)
  });

  it('숨긴 열·행은 Excel처럼 접어 두고, 버튼으로 펼치면 빗금 위에 값을 보인다', async () => {
    const user = userEvent.setup();
    render(<WorksheetSource data={sheet({ hidden_rows: [false, false, true] })} onLocation={vi.fn()} />);
    const table = within(screen.getByRole('region', { name: '시트 원본 셀 값' })).getByRole('table');
    const cells = () => [...table.querySelectorAll('tbody tr')].map(row => [...row.querySelectorAll('td')]);
    expect(cells()[1][3].textContent).toBe('');
    expect(cells()[2][1].textContent).toBe('');
    expect(table.querySelectorAll('tbody tr')[2].className).toBe('is-hidden-row is-folded');
    await user.click(screen.getByRole('button', { name: '숨긴 열·행 2개 펼치기' }));
    expect(cells()[1][3].textContent).toBe('숨긴 값');
    expect(cells()[1][3].className).toContain('is-hidden-cell');
    expect(cells()[2][1].textContent).toBe('첫째 줄\n둘째 줄');
    expect([...table.querySelectorAll('col')].map(col => col.style.width).at(-1)).toBe('64px');
    expect(screen.getByRole('button', { name: '숨긴 열·행 접기' }).getAttribute('aria-pressed')).toBe('true');
  });

  it('병합 범위는 첫 칸 하나로 합쳐 그린다', () => {
    render(<WorksheetSource data={sheet({ merges: [[0, 1, 1, 2], [1, 0, 2, 1]] })} onLocation={vi.fn()} />);
    const rows = [...screen.getByRole('table').querySelectorAll('tbody tr')].map(row => [...row.querySelectorAll('td')]);
    expect(rows[0].length).toBe(3);
    expect(rows[0][1].colSpan).toBe(2);
    expect(rows[0][1].textContent).toBe('점검 내용');
    expect(rows[1][0].rowSpan).toBe(2);
    expect(rows[2].length).toBe(3);
  });

  it('병합 안의 셀로 옮기면 그 병합 칸을 고른 칸으로 강조하고 원래 범위를 알린다', () => {
    render(<WorksheetSource data={sheet({ columns: ['F', 'G', 'H', 'I'], cell: 'H1', rows: [['RELEASE LIMIT 17', '', '', ''], ['', '', '', '']],
      widths: undefined, hidden: undefined, merges: [[0, 0, 1, 4, 'A1:M1']] })} onLocation={vi.fn()} />);
    const cells = [...screen.getByRole('table').querySelectorAll('tbody tr')][0].querySelectorAll('td');
    expect(cells.length).toBe(1);
    expect(cells[0].textContent).toBe('RELEASE LIMIT 17');
    expect(cells[0].className).toContain('is-cell');
    expect(cells[0].getAttribute('data-tip')).toBe('병합 A1:M1');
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

  const colWidths = () => [...screen.getByRole('table').querySelectorAll('col')].map(col => col.style.width);
  const narrow = () => sheet({ rows: [['', '시험성적서 판정 적합', '', ''], ['', '냉동고 온도', '', '']], widths: [19, 20, 98, 64], hidden: [false, false, false, false], cell: 'B1' });

  it('좁게 저장된 열은 헤더 손잡이를 방향키로 넓히고, 내용에 맞추거나 원본 너비로 되돌릴 수 있다', async () => {
    const user = userEvent.setup();
    render(<WorksheetSource data={narrow()} scope="doc-keys" onLocation={vi.fn()} />);
    expect(colWidths().slice(0, 3)).toEqual(['46px', '28px', '28px']);
    expect(screen.queryByRole('button', { name: '원본 너비로' })).toBeNull();
    const grip = screen.getByRole('separator', { name: 'B열 너비 조절' });
    expect(grip.getAttribute('aria-valuenow')).toBe('28');
    grip.focus();
    await user.keyboard('{ArrowRight}');
    expect(colWidths()[2]).toBe('40px');
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}');
    expect(colWidths()[2]).toBe('88px');
    await user.keyboard('{Enter}');
    expect(colWidths()[2]).toBe(`${fitColumnWidth(['시험성적서 판정 적합', '냉동고 온도'], 'B')}px`);
    expect(screen.getByRole('columnheader', { name: 'B' })).toBeTruthy();
    await user.keyboard('{Escape}');
    expect(colWidths()[2]).toBe('28px');
    await user.click(screen.getByRole('button', { name: '내용에 맞춤' }));
    expect(Number.parseInt(colWidths()[2])).toBeGreaterThan(100);
    await user.click(screen.getByRole('button', { name: '원본 너비로' }));
    expect(colWidths().slice(0, 3)).toEqual(['46px', '28px', '28px']);
  });

  it('끌어서 조절하고, 셀을 옮겨 표가 새로 그려져도 같은 문서·시트·열의 너비를 기억하며 다른 문서에는 번지지 않는다', () => {
    const first = render(<WorksheetSource data={narrow()} scope="doc-drag" onLocation={vi.fn()} />);
    const grip = screen.getByRole('separator', { name: 'B열 너비 조절' });
    fireEvent.pointerDown(grip, { clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(grip, { clientX: 190, pointerId: 1 });
    fireEvent.pointerUp(grip, { pointerId: 1 });
    expect(colWidths()[2]).toBe('118px');
    fireEvent.pointerMove(grip, { clientX: 400, pointerId: 1 });
    expect(colWidths()[2]).toBe('118px');
    first.unmount();
    render(<WorksheetSource data={narrow()} scope="doc-drag" onLocation={vi.fn()} />);
    expect(colWidths()[2]).toBe('118px');
    cleanup();
    render(<WorksheetSource data={narrow()} scope="doc-other" onLocation={vi.fn()} />);
    expect(colWidths()[2]).toBe('28px');
  });

  it('열 너비를 모르는 응답도 손잡이를 쓰면 내용 길이를 바탕으로 고정 너비로 바뀐다', async () => {
    const user = userEvent.setup();
    render(<WorksheetSource data={sheet({ widths: undefined, hidden: undefined, cut: undefined })} scope="doc-nowidths" onLocation={vi.fn()} />);
    expect(screen.getByRole('table').className).toBe('');
    screen.getByRole('separator', { name: 'C열 너비 조절' }).focus();
    await user.keyboard('{ArrowLeft}');
    expect(screen.getByRole('table').className).toBe('is-sized');
    expect(colWidths()).toHaveLength(5);
  });

  it('너비 계산은 한글을 넓게 보고 최소·최대 범위를 지킨다', () => {
    expect(fitColumnWidth(['abc'])).toBeLessThan(fitColumnWidth(['가나다']));
    expect(fitColumnWidth([''], '')).toBe(40);
    expect(fitColumnWidth(['가'.repeat(500)])).toBe(480);
    expect(fitColumnWidth(['짧음\n' + '가'.repeat(10)])).toBe(10 * 13 + 20);
    expect(clampColumnWidth(5)).toBe(28);
    expect(clampColumnWidth(5000)).toBe(960);
  });
});
