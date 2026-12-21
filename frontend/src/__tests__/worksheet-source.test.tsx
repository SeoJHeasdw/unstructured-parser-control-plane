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

  it('숨긴 열·행은 Excel처럼 접어 두고, 버튼으로 펼치면 값을 보인다', async () => {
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

describe('XLSX 원본 보기의 Excel 화면 재현', () => {
  const excel = (over: Partial<Worksheet> = {}): Worksheet => ({
    kind: 'sheet', sheets: ['점검표'], sheet: '점검표', first_row: 1, cell: 'B2', columns: ['A', 'B', 'C', 'D'],
    rows: [['설비 점검', '', '', ''], ['', '보관 온도', '넘치는 긴 글', ''], ['', '필수 *확인', '[그림]', '']],
    widths: [64, 120, 80, 64], hidden: [false, false, false, false], hidden_rows: [false, false, false], heights: [40, 20, 20],
    font: { name: '맑은 고딕', size: 11 }, gridlines: true, merges: [[0, 0, 1, 2, 'A1:B1']], cut: [],
    styles: [
      { bold: true, size: 18, color: '#1F3864', border: { right: [3, 'solid', '#FF0000'] } },
      { fill: '#DDEBF7', border: { bottom: [1, 'dashed', '#808080'] } },
      { border: { left: [2, 'solid', '#000000'] } },
    ],
    cell_styles: [[0, 0, 0], [1, 1, 1], [1, 2, 2]],
    rich: [[2, 1, [{ text: '필수 ' }, { text: '*확인', bold: true, color: '#FF0000' }]]],
    pictures: [[2, 2, 'xl/media/cell1.png', true]],
    notes: [[1, 1, '검토자: 기준 재확인']],
    drawings: [
      { kind: 'shape', name: 'TextBox 2', alt: '', geom: 'rect', fill: '#FFF2CC', line: { color: '#C00000', width: 2, dash: 'dashed' }, at: 'B2',
        from: [1, 1, 4, 10], to: [2, 3, 0, 0],
        text: { anchor: 'middle', inset: [9.6, 4.8, 9.6, 4.8], wrap: true, vertical: null,
          paragraphs: [{ align: 'center', size: 11, runs: [{ text: '주의: 기준 변경', bold: true, size: 12, color: '#C00000' }] }] } },
      { kind: 'picture', name: '로고', alt: '회사 로고', src: 'xl/media/image1.png', format: 'PNG', drawable: true, line: null, at: 'A1',
        from: [0, 0, 0, 0], ext: [120, 40], crop: [0.1, 0, 0.1, 0] },
      { kind: 'picture', name: '도면', src: 'xl/media/image2.emf', format: 'EMF', drawable: false, line: null, at: 'D1', from: [0, 3, 0, 0], ext: [60, 30] },
      { kind: 'frame', name: 'Chart 1', label: '막대 차트', title: '결과 추이', at: 'D2', from: [1, 3, 0, 0], ext: [200, 100] },
      { kind: 'line', name: '선', geom: 'straightConnector1', line: { color: '#2F5597', width: 3, dash: 'solid', tail: 'triangle' }, at: 'A3', from: [2, 0, 0, 0], to: [2, 3, 10, 0] },
      { kind: 'control', control: 'checkbox', state: 'checked', text: '☑ 확인', at: 'B2', from: [1, 1, 2, 4], to: [1, 1, 18, 60] },
    ],
    ...over,
  });
  const media = (part: string) => `/media?part=${encodeURIComponent(part)}`;
  const cells = () => [...document.querySelectorAll('tbody tr')].map(row => [...row.querySelectorAll('td')]);

  it('원본 글꼴·행 높이·채우기·테두리·서식 조각·메모·칸 안 그림을 칸마다 그린다', () => {
    render(<WorksheetSource data={excel()} onLocation={vi.fn()} media={media} />);
    const table = screen.getByRole('table');
    expect(table.style.fontFamily).toContain('맑은 고딕');
    expect(table.style.fontSize).toBe('14.67px');
    expect(document.querySelector('.compare-sheet-preview')?.className).toContain('is-excel');
    expect([...document.querySelectorAll<HTMLElement>('tbody tr')].map(row => row.style.height)).toEqual(['40px', '20px', '20px']);
    const [first, second, third] = cells();
    expect(first[0].style.fontWeight).toBe('700');
    expect(first[0].style.color).toBe('rgb(31, 56, 100)');
    expect(first[0].style.borderRight).toBe('3px solid rgb(255, 0, 0)');
    expect(second[1].style.backgroundColor).toBe('rgb(221, 235, 247)');
    // 오른쪽 이웃 칸의 왼쪽 테두리는 이 칸의 오른쪽 선으로 한 번만 그린다(두 겹이 되지 않게)
    expect(second[1].style.borderRight).toBe('2px solid rgb(0, 0, 0)');
    expect(second[2].style.borderLeft).toBe('');
    expect(second[1].style.borderBottom).toBe('1px dashed rgb(128, 128, 128)');
    // 채운 칸은 눈금선을 가리고, 빈 칸은 눈금선
    expect(second[0].style.borderRight).toBe('1px solid transparent');
    expect(third[3].style.borderRight).toContain('var(--xl-grid');
    expect(second[1].className).toContain('has-note');
    expect(second[1].getAttribute('data-tip')).toContain('메모: 검토자: 기준 재확인');
    const runs = [...third[1].querySelectorAll('span')];
    expect(runs.map(run => run.textContent)).toEqual(['필수 ', '*확인']);
    expect(runs[1].style.fontWeight).toBe('700');
    expect(within(third[2]).getByRole('img', { name: '칸 안 그림' }).getAttribute('src')).toBe('/media?part=xl%2Fmedia%2Fcell1.png');
  });

  it('줄 바꿈 없는 긴 글은 빈 이웃 칸 위로 넘쳐 그리고, 이웃이 차 있거나 병합이면 칸 안에서 자른다', () => {
    render(<WorksheetSource data={excel()} onLocation={vi.fn()} media={media} />);
    const [first, second] = cells();
    expect(second[2].className).toContain('is-spill');
    expect(second[2].querySelector<HTMLElement>('.xl-spill')?.style.maxWidth).toBe(`${80 + 64 - 4}px`);
    expect(second[1].className).not.toContain('is-spill'); // 오른쪽 칸에 값이 있다
    expect(first[0].className).not.toContain('is-spill'); // 병합 칸
  });

  it('셀 위 글상자·그림·차트 자리·선·양식 컨트롤을 그리고, 고른 칸에 놓인 개체를 표시하며, 버튼으로 감춘다', async () => {
    const user = userEvent.setup();
    render(<WorksheetSource data={excel()} onLocation={vi.fn()} media={media} />);
    const box = screen.getByRole('img', { name: '도형 · TextBox 2' });
    expect(box.className).toContain('is-linked');
    expect(within(box).getByText('주의: 기준 변경').style.color).toBe('rgb(192, 0, 0)');
    const logo = screen.getByRole('img', { name: '그림 · 로고 · 설명: 회사 로고' });
    const image = within(logo).getByRole('img', { name: '회사 로고' });
    expect(image.getAttribute('src')).toBe('/media?part=xl%2Fmedia%2Fimage1.png');
    expect(image.style.width).toBe('125%');
    expect(image.style.left).toBe('-12.5%');
    expect(within(screen.getByRole('img', { name: '그림 · 도면' })).getByText(/EMF.*그리지 못하는 형식/)).toBeTruthy();
    expect(within(screen.getByRole('img', { name: '개체 · 막대 차트' })).getByText('막대 차트 · 결과 추이')).toBeTruthy();
    expect(screen.getByRole('img', { name: '선 · 선' }).querySelector('path[marker-end]')).toBeTruthy();
    expect(within(screen.getByRole('img', { name: '양식 컨트롤' })).getByText('☑ 확인')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '셀 위 개체 감추기' }));
    expect(screen.queryByRole('img', { name: '도형 · TextBox 2' })).toBeNull();
    expect(screen.getByRole('button', { name: '셀 위 개체 6개 보이기' }).getAttribute('aria-pressed')).toBe('false');
  });

  it('눈금선을 끈 시트는 빈 칸에 선을 긋지 않는다', () => {
    render(<WorksheetSource data={excel({ gridlines: false })} onLocation={vi.fn()} media={media} />);
    expect(cells()[2][3].style.borderRight).toBe('1px solid transparent');
  });
});

describe('XLSX 원본 보기: 표시 형식·조건부 서식·표·차트', () => {
  const sheet = (over: Partial<Worksheet> = {}): Worksheet => ({
    kind: 'sheet', sheets: ['값', '차트 시트'], chart_sheets: ['차트 시트'], sheet: '값', first_row: 1, first_col: 1, cell: 'A1',
    columns: ['A', 'B', 'C', 'D'], rows: [['성명', '12345', '-5', ''], ['가운데', '', '', ''], ['', '', '', '']],
    widths: [120, 90, 64, 64], hidden: [false, false, false, false], hidden_rows: [false, false, false], heights: [20, 20, 20],
    font: { name: '맑은 고딕', size: 11 }, gridlines: true, merges: [], cut: [], styles: [], cell_styles: [], extent: [3, 4],
    align: [[0, 0, 'distributed', null], [1, 0, 'centerContinuous', null], [1, 1, 'centerContinuous', null], [0, 1, 'right', null], [0, 2, 'right', null]],
    kinds: [' nn'], fills: [[0, 1, ' ₩', ' ', '12,345 ']], ...over,
  });
  const cells = () => [...document.querySelectorAll('tbody tr')].map(row => [...row.querySelectorAll('td')]);

  it('균등 분할은 글자를 고르게 벌리고, 선택 영역의 가운데는 같은 맞춤인 빈 이웃 칸까지 펴서 가운데에 둔다', () => {
    render(<WorksheetSource data={sheet()} onLocation={vi.fn()} />);
    const spread = cells()[0][0].querySelector('.xl-dist')!;
    expect([...spread.children].map(item => item.textContent)).toEqual(['성', '명']);
    const across = cells()[1][0].querySelector<HTMLElement>('.xl-spill.is-across')!;
    expect(across.style.width).toBe('210px');
    expect(across.textContent).toBe('가운데');
  });

  it('회계 서식은 통화 기호를 왼쪽, 숫자를 오른쪽에 두고, 숫자는 빈 이웃 칸으로 넘치지 않는다', () => {
    render(<WorksheetSource data={sheet()} onLocation={vi.fn()} />);
    const fill = cells()[0][1].querySelector('.xl-fill')!;
    expect([...fill.children].map(item => item.textContent)).toEqual([' ₩', '', '12,345 ']);
    expect(cells()[0][2].querySelector('.xl-spill')).toBeNull();
    expect(cells()[0][2].textContent).toBe('-5');
  });

  it('조건부 서식의 데이터 막대·아이콘과 자동 필터 단추를 칸 안에 그린다', () => {
    render(<WorksheetSource data={sheet({
      bars: [[0, 2, { start: 0, end: 0.5, color: '#638EC6', gradient: true, border: null, rtl: false }]],
      icons: [[0, 1, '3Arrows', 2]], buttons: [[0, 0]],
    })} onLocation={vi.fn()} />);
    const bar = cells()[0][2].querySelector<HTMLElement>('.xl-bar')!;
    expect(bar.style.width).toContain('50%');
    expect(bar.style.background).toContain('linear-gradient');
    expect(cells()[0][1].className).toContain('has-icon');
    expect(cells()[0][1].querySelector('svg.xl-icon path')!.getAttribute('fill')).toBe('#00A651'); // 가장 높은 값: 초록 위 화살표
    expect(cells()[0][0].querySelector('.xl-filter')).not.toBeNull();
  });

  it('그라데이션 채우기와 대각선 테두리를 칸 배경으로 그린다', () => {
    render(<WorksheetSource data={sheet({
      styles: [{ fill: '#FFFFFF', gradient: { type: 'linear', degree: 90, stops: [[0, '#FFFFFF'], [1, '#4472C4']] }, diagonal: [1, 'solid', '#FF0000', false, true] }],
      cell_styles: [[2, 1, 0]],
    })} onLocation={vi.fn()} />);
    const image = cells()[2][1].style.backgroundImage;
    expect(image).toContain(encodeURIComponent("x1='0' y1='0' x2='100' y2='100'")); // 왼쪽 위 → 오른쪽 아래
    expect(image).toContain('linear-gradient(180deg');
  });

  it('큰 시트를 나눠 그렸으면 그린 범위와 내용이 끝나는 곳을 밝히고 다음 행으로 옮긴다', async () => {
    const user = userEvent.setup();
    const onLocation = vi.fn();
    render(<WorksheetSource data={sheet({ first_row: 101, extent: [5000, 4] })} onLocation={onLocation} />);
    expect(screen.getByRole('note').textContent).toContain('101~103행');
    await user.click(screen.getByRole('button', { name: '아래 행 보기' }));
    expect(onLocation).toHaveBeenCalledWith({ page: null, sheet: '값', cell: 'A105' });
    await user.click(screen.getByRole('button', { name: '위 행 보기' }));
    expect(onLocation).toHaveBeenLastCalledWith({ page: null, sheet: '값', cell: 'A99' });
  });

  const chart = {
    title: { text: '월별', size: null, bold: null, color: null, overlay: false }, legend: { position: 'r', overlay: false, size: null, deleted: [] },
    groups: [{ type: 'bar', series: [
      { name: '실측', order: 0, categories: ['1월', '2월'], values: [12, 15], format: 'General', fill: null, line: null, no_fill: false, smooth: false, labels: null, invert: false, auto: '#4F81BD' },
      { name: '기준', order: 1, categories: ['1월', '2월'], values: [10, 12], format: 'General', fill: '#C0504D', line: null, no_fill: false, smooth: false, labels: null, invert: false, auto: '#C0504D' },
    ], axes: ['1', '2'], direction: 'col', grouping: 'clustered', gap: 150, overlap: 0, vary: false, hole: 50, first_angle: 0, scatter_style: null, radar_style: null, markers: true, labels: null }],
    axes: [
      { id: '1', kind: 'category', position: 'b', deleted: false, reverse: false, min: null, max: null, major: null, format: null, linked: true, gridlines: false, grid_color: null, title: null, labels: 'nextTo', line: null, between: null },
      { id: '2', kind: 'value', position: 'l', deleted: false, reverse: false, min: null, max: null, major: null, format: 'General', linked: true, gridlines: true, grid_color: null, title: null, labels: 'nextTo', line: null, between: 'between' },
    ],
    rounded: true, fill: '#FFFFFF', border: '#868686', plot_fill: null, size: null, accents: ['#4F81BD', '#C0504D', '#9BBB59', '#8064A2', '#4BACC6', '#F79646'], modern: false,
  } as const;

  it('높이를 고정한 행과 병합 칸은 Excel처럼 칸 높이에서 자르고, 줄 바꿈 글은 Excel의 줄 간격으로 쌓는다', () => {
    render(<WorksheetSource data={sheet({
      rows: [['첫줄 둘째줄 셋째줄', '', '', ''], ['큰 글자', '', '', ''], ['보통 행', '', '', '']],
      fixed_rows: [0, 1], line: 1.545, merges: [[2, 1, 1, 2, 'B3:C3']],
      styles: [{ wrap: true }], cell_styles: [[0, 0, 0]], align: [[1, 0, null, 'top']], kinds: [],
    })} onLocation={vi.fn()} />);
    const wrapped = cells()[0][0].querySelector<HTMLElement>('.xl-clip')!;
    expect(wrapped.style.height).toBe('19px');
    expect(wrapped.className).toContain('is-wrap'); // 넘치면 첫 줄부터(safe 맞춤)
    expect(cells()[1][0].querySelector<HTMLElement>('.xl-spill.is-boxed.is-top')!.style.height).toBe('19px'); // 빈 이웃 칸으로 넘치는 글도 행 높이에서 자른다
    expect(cells()[2][0].querySelector('.xl-clip')).toBeNull(); // 고정하지 않은 행: 내용에 맞춰 늘어난다
    expect(cells()[2][1].querySelector('.xl-clip')).not.toBeNull(); // 병합 칸은 행 높이를 늘리지 않는다
    expect(document.querySelector('table')!.style.getPropertyValue('--xl-line')).toBe('1.545');
  });

  it('차트 시트는 시트 목록에 차트 시트로 보이고, 저장된 값으로 막대·범례·축을 그린다', () => {
    render(<WorksheetSource data={sheet({ sheet: '차트 시트', rows: [], columns: [], chartsheet: { chart: chart as never, width: 600, height: 400 } })} onLocation={vi.fn()} />);
    expect(screen.getByRole('option', { name: '차트 시트 (차트 시트)' })).toBeTruthy();
    const svg = screen.getByRole('img', { name: '차트 시트 차트' });
    const bars = [...svg.querySelectorAll('rect[fill="#4F81BD"], rect[fill="#C0504D"]')].filter(node => Number(node.getAttribute('height')) > 20);
    expect(bars).toHaveLength(4);
    expect([...svg.querySelectorAll('text')].map(node => node.textContent)).toEqual(expect.arrayContaining(['월별', '실측', '기준', '1월', '2월', '0', '16']));
  });
});

it('연속으로 숨긴 10열과 10행은 각각 한 자리로 접고 선택한 범위만 펼친다', async () => {
  const user = userEvent.setup();
  const columns = [...'ABCDEFGHIJKL'];
  const hidden = columns.map((_, i) => i > 0 && i < 11);
  const rows = columns.map((_, index) => columns.map(col => col+(index+1)));
  render(<WorksheetSource data={sheet({columns, rows, widths:columns.map(()=>80), hidden, hidden_rows:hidden, styles:[], cell:'L12'})} onLocation={vi.fn()}/>);
  const table = screen.getByRole('table');
  expect(parseInt(table.style.width)).toBeLessThan(46+160+42);
  expect(screen.queryByText('B1')).toBeNull();
  expect(screen.queryByText('L2')).toBeNull();
  expect(screen.getByText('L12').closest('td')?.classList.contains('is-cell')).toBe(true);
  await user.click(screen.getByRole('button',{name:'B~K열 10개 펼치기'}));
  expect(screen.getByText('B1')).toBeTruthy();
  expect(screen.queryByText('L2')).toBeNull();
  await user.click(screen.getByRole('button',{name:'펼친 구간 접기'}));
  expect(screen.queryByText('B1')).toBeNull();
  await user.click(screen.getByRole('button',{name:'B~K열 10개 펼치기'}));
  await user.click(screen.getByRole('button',{name:'2~11행 10개 펼치기'}));
  expect(screen.getByText('L2')).toBeTruthy();
  await user.click(screen.getByRole('button',{name:'숨긴 열·행 접기'}));
  expect(screen.queryByText('B1')).toBeNull();
  expect(screen.queryByText('L2')).toBeNull();
});
