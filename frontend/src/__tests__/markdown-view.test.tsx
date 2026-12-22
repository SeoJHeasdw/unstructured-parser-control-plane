import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { displayWidth, isNumeric, lineKinds, parseInline, parseMarkdown, rawParts, splitRow, tableLines } from '../markdown';
import { ReviewDesk } from '../compare/ReviewDesk';
import type { ResultLocation } from '../api/live';
import { MarkdownView, RawMarkdown } from '../MarkdownView';
import { ResultBody } from '../LiveDocumentView';

/* Docling 2.150.0이 합성 DOCX에서 실제로 낸 결과(번호 목록 바로 뒤에 표가 빈 줄 없이 붙는다). */
const DOCLING_DOCX = `# 설비 점검 보고서

## 1. 개요

본 보고서는 냉각수 설비 점검 결과를 정리한다. 보관 온도는 ≤ −70℃를 유지해야 한다.

### 1.1 점검 항목

- 펌프 상태
    - 진동 측정값
    - 소음 기준 초과 여부
- 배관 누수

1. 첫째 절차: 전원 차단
2. 둘째 절차: 압력 해제
| 구분            | 기준            | 결과            |
|---------------|---------------|---------------|
| 온도            | ≤ −70℃        | −72℃ 적합       |
| 압력            | 2.0 ± 0.1 bar | 2.05 bar 적합   |
| 재점검 불필요(병합 셀) | 재점검 불필요(병합 셀) | 재점검 불필요(병합 셀) |

<!-- image -->

결론: 모든 항목이 기준을 만족한다.

<!-- docops:supplement -->
## 보충 추출: 파서 결과에 없던 원본 글자

- [글상자 · 시험 조건!B3:D5 도형] 표 위 글상자: 단위 확인 필요`;

afterEach(() => { cleanup(); localStorage.clear(); });

describe('Markdown 블록 해석', () => {
  it('제목·중첩 목록·번호 목록·붙은 표·그림 자리·보충 구획을 나눈다', () => {
    const blocks = parseMarkdown(DOCLING_DOCX);
    expect(blocks.map(block => block.kind)).toEqual(['heading', 'heading', 'paragraph', 'heading', 'list', 'list', 'table', 'figure', 'paragraph', 'supplement', 'heading', 'list']);
    const bullets = blocks[4];
    expect(bullets.kind === 'list' && bullets.items.map(item => [item.depth, item.text])).toEqual([[0, '펌프 상태'], [1, '진동 측정값'], [1, '소음 기준 초과 여부'], [0, '배관 누수']]);
    const table = blocks[6];
    expect(table.kind === 'table' && table.header).toEqual(['구분', '기준', '결과']);
    expect(table.kind === 'table' && table.rows[1]).toEqual(['압력', '2.0 ± 0.1 bar', '2.05 bar 적합']);
    expect(table.line).toBe(16);
  });

  it('글머리표 뒤의 원본 번호는 표지로 옮기고, 글 가운데의 숫자·낱말은 글로 둔다', () => {
    const lines = ['- 가. 세부', '- ㄱ. 자음', '- 스물하나. 고유어', '- 一、 한자', '- １． 전각', '- →1. 화살표', '- ① 원', '- 가.1. 섞음',
      '- 결과 값', '- 1.5 이상', '- (주) 회사', '3. 번호'];
    const [list] = parseMarkdown(lines.join('\n'));
    expect(list.kind === 'list' && list.items.map(item => [item.original, item.marker, item.text])).toEqual([
      [true, '가.', '세부'], [true, 'ㄱ.', '자음'], [true, '스물하나.', '고유어'], [true, '一、', '한자'], [true, '１．', '전각'],
      [true, '→1.', '화살표'], [true, '①', '원'], [true, '가.1.', '섞음'],
      [false, '-', '결과 값'], [false, '-', '1.5 이상'], [false, '-', '(주) 회사'], [false, '3.', '번호']]);
  });

  it('줄을 버리지 않는다: 해석하지 못한 줄과 주석도 남긴다', () => {
    const blocks = parseMarkdown('| 머리글만 있는 줄 |\n그냥 문장\n<!-- 다른 주석 -->\n![로고](image1.png)');
    expect(blocks).toEqual([
      { kind: 'paragraph', text: '| 머리글만 있는 줄 |\n그냥 문장', line: 1 },
      { kind: 'comment', text: '다른 주석', line: 3 },
      { kind: 'figure', text: '로고', line: 4 },
    ]);
  });

  it('표 칸의 \\| 와 모자란 칸을 처리한다', () => {
    expect(splitRow('| a \\| b | c |')).toEqual(['a | b', 'c']);
    const [table] = parseMarkdown('| a | b | c |\n|---|:-:|--:|\n| 1 |');
    expect(table.kind === 'table' && [table.rows[0], table.align]).toEqual([['1', '', ''], [null, 'center', 'right']]);
  });

  it('글자 꾸밈과 이스케이프', () => {
    expect(parseInline('**굵게** *기울임* `a_b` \\_밑줄\\_ [링크](http://x/y)')).toEqual([
      { text: '굵게', bold: true }, { text: ' ' }, { text: '기울임', italic: true }, { text: ' ' }, { text: 'a_b', code: true },
      { text: ' _밑줄_ ' }, { text: '링크', href: 'http://x/y' },
    ]);
    expect(['12.5', '−72℃', '2,048', '25 m²', '±0.5'].every(isNumeric)).toBe(true);
    expect(['−72℃ 적합', '적합', 'A-1'].some(isNumeric)).toBe(false);
  });
});

describe('읽기 보기', () => {
  it('표는 표로, 목록은 단계대로 그리고 링크는 열 수 없게 둔다', () => {
    render(<MarkdownView markdown={DOCLING_DOCX + '\n\n[위험](javascript:alert)'} />);
    const table = screen.getByRole('region', { name: '표 · 3행 3열' });
    expect(within(table).getAllByRole('columnheader').map(cell => cell.textContent)).toEqual(['구분', '기준', '결과']);
    expect(within(table).getByRole('cell', { name: '2.05 bar 적합' })).toBeTruthy();
    const nested = screen.getByText('진동 측정값').closest('ul');
    expect(nested?.parentElement?.closest('li')?.firstChild?.textContent).toBe('펌프 상태');
    expect(screen.getByRole('heading', { name: '1.1 점검 항목' }).tagName).toBe('H4');
    expect(screen.getByText('그림 자리')).toBeTruthy();
    expect(screen.getByText(/콘솔이 원본에서 보충한 글자/)).toBeTruthy();
    expect(document.querySelector('a')).toBeNull();
    expect(screen.getByText('위험').closest('[data-tip]')?.getAttribute('data-tip')).toBe('javascript:alert');
  });

  it('같은 깊이에서 번호와 글머리표가 섞이면 원래 표지를 보이고, 번호만 있으면 번호 목록으로 그린다', () => {
    const { unmount } = render(<MarkdownView markdown={'- 가 항목\n3. 나 항목\n- 다 항목'} />);
    const mixed = screen.getByText('나 항목').closest('li');
    expect(mixed?.parentElement?.tagName).toBe('UL');
    expect(mixed?.getAttribute('data-marker')).toBe('3.');
    expect(screen.getByText('가 항목').closest('li')?.hasAttribute('data-marker')).toBe(false);
    unmount();
    render(<MarkdownView markdown={'3. 나 항목\n4. 다 항목'} />);
    const list = screen.getByText('나 항목').closest('ol');
    expect(list?.getAttribute('start')).toBe('3');
    expect(list?.querySelector('[data-marker]')).toBeNull();
  });

  it('글머리표 뒤의 원본 번호(가.·1)·(가)·제1조)는 글머리표 대신 글자로 보인다', () => {
    render(<MarkdownView markdown={'1. 공문\n    - 가. 세부\n        - 1) 항목\n            - (가) 하위\n- 제1조 목적\n- 결과 값\n- 1.5 이상'} />);
    const item = screen.getByText('세부').closest('li');
    expect(item?.getAttribute('data-marker')).toBe('가.');
    expect(item?.firstChild?.textContent).toBe('가. ');
    expect(['항목', '하위', '목적'].map(text => screen.getByText(text).closest('li')?.getAttribute('data-marker'))).toEqual(['1)', '(가)', '제1조']);
    expect(['결과 값', '1.5 이상'].map(text => screen.getByText(text).closest('li')?.hasAttribute('data-marker'))).toEqual([false, false]);
    expect(screen.getByText('공문').closest('li')?.getAttribute('data-marker')).toBe('1.');
  });

  it('숫자만 든 열은 오른쪽 정렬한다', () => {
    render(<MarkdownView markdown={'| 항목 | 값 |\n|---|---|\n| 온도 | 12.5 |\n| 면적 | 25 m² |'} />);
    expect((screen.getByRole('cell', { name: '12.5' }) as HTMLElement).style.textAlign).toBe('right');
    expect((screen.getByRole('cell', { name: '온도' }) as HTMLElement).style.textAlign).toBe('');
  });

  it('블록이 많으면 나눠 그린다', async () => {
    render(<MarkdownView markdown={Array.from({ length: 450 }, (_, i) => `문단 ${i + 1}`).join('\n\n')} />);
    expect(screen.queryByText('문단 401')).toBeNull();
    await userEvent.setup().click(screen.getByRole('button', { name: /다음 50개 블록 더 보기/ }));
    expect(screen.getByText('문단 450')).toBeTruthy();
  });

  it('보기 방식을 기억하고, 원문은 저장된 글자 그대로다', async () => {
    const user = userEvent.setup();
    const { unmount } = render(<ResultBody markdown={DOCLING_DOCX} />);
    expect(document.querySelector('.md-view')).not.toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Markdown 원문' }));
    expect(document.querySelector('.live-result-content.is-raw')?.textContent).toBe(DOCLING_DOCX);
    unmount();
    render(<ResultBody markdown={DOCLING_DOCX} />);
    expect(screen.getByRole('radio', { name: 'Markdown 원문' }).getAttribute('aria-checked')).toBe('true');
  });
});

describe('원문 대조의 추출 결과', () => {
  it('표 줄은 같은 칸 너비(한글 2칸 폭)로, 줄 번호는 그대로 둔다', async () => {
    expect([displayWidth('구분'), displayWidth('2.0 ± 0.1 bar'), displayWidth('−72℃ 적합')]).toEqual([4, 13, 9]);
    const map = tableLines(DOCLING_DOCX);
    expect([map.get(16)?.role, map.get(17)?.role, map.get(18)?.cells, map.get(20)?.role, map.has(21)]).toEqual(['head', 'rule', ['온도', '≤ −70℃', '−72℃ 적합'], 'row', false]);
    expect(new Set([16, 17, 18, 19, 20].map(line => map.get(line)?.columns)).size).toBe(1);
    const user = userEvent.setup();
    render(<ReviewDesk mode="source" onMode={() => {}} canCompare={false} original={<p>원본</p>} summary={null}
      sourcePane={{ text: DOCLING_DOCX, locations: [], meta: null }} onLocation={() => {}} />);
    const lines = document.querySelectorAll('.source-line');
    expect(lines.length).toBe(DOCLING_DOCX.split('\n').length);
    expect(Array.from(lines[17].querySelectorAll('.source-cells > span')).map(cell => cell.textContent)).toEqual(['온도', '≤ −70℃', '−72℃ 적합']);
    expect(lines[17].querySelector('small')?.textContent).toBe('18');
    await user.click(screen.getByRole('radio', { name: 'Markdown 원문' }));
    expect(document.querySelectorAll('.source-line')[17].textContent).toBe('18| 온도            | ≤ −70℃        | −72℃ 적합       |');
  });
});

describe('원문 대조 추출 결과의 읽기 보기', () => {
  const TEXT = '고객사 **Northwind Bio** 보고\n\n- 시료 보관\n    - 냉동 **-70℃**\n1. 절차 확인\n\n> 발표자 메모: 확인\n\n| 항목 | 값 |\n|---|---|\n| **굵은 칸** | 1 |\n\n```\n**코드는 그대로**\n```';
  const lineAt = (n: number) => document.querySelectorAll('.source-line')[n - 1];

  it('굵게·목록·인용 표시를 그리고 줄 번호는 그대로 둔다. Markdown 원문은 저장된 글자 그대로다', async () => {
    const user = userEvent.setup();
    render(<ReviewDesk mode="source" onMode={() => {}} canCompare={false} original={<p>원본</p>} summary={null}
      sourcePane={{ text: TEXT, locations: [], meta: null }} onLocation={() => {}} />);
    expect(document.querySelectorAll('.source-line').length).toBe(TEXT.split('\n').length);
    expect(lineAt(1).textContent).toBe('1고객사 Northwind Bio 보고');
    expect(lineAt(1).querySelector('strong')?.textContent).toBe('Northwind Bio');
    expect([lineAt(3), lineAt(4), lineAt(5)].map(line => line.querySelector('.source-item')?.textContent)).toEqual(['•시료 보관', '◦냉동 -70℃', '1.절차 확인']);
    expect(lineAt(7).querySelector('.source-quote')?.textContent).toBe('발표자 메모: 확인');
    expect(lineAt(11).querySelector('.source-cells strong')?.textContent).toBe('굵은 칸');
    expect(lineAt(14).textContent).toBe('14**코드는 그대로**');
    await user.click(screen.getByRole('radio', { name: 'Markdown 원문' }));
    expect([lineAt(1).textContent, lineAt(3).textContent, lineAt(7).textContent]).toEqual(['1고객사 **Northwind Bio** 보고', '3- 시료 보관', '7> 발표자 메모: 확인']);
  });

  it('글머리표 뒤의 원본 번호는 글머리표 대신 번호 칸에 보인다', () => {
    render(<ReviewDesk mode="source" onMode={() => {}} canCompare={false} original={<p>원본</p>} summary={null}
      sourcePane={{ text: '- 가. 세부\n    - (1) 하위\n- 결과 값', locations: [], meta: null }} onLocation={() => {}} />);
    expect([lineAt(1), lineAt(2), lineAt(3)].map(line => line.querySelector('.source-item')?.textContent)).toEqual(['가.세부', '(1)하위', '•결과 값']);
    expect(lineAt(1).querySelector('.source-marker')?.hasAttribute('aria-hidden')).toBe(false);
    expect(lineAt(3).querySelector('.source-marker')?.getAttribute('aria-hidden')).toBe('true');
  });

  it('읽기 보기에서는 화면에 보이는 글로 찾는다(굵게 표시가 낀 글도 찾는다)', async () => {
    const user = userEvent.setup();
    render(<ReviewDesk mode="source" onMode={() => {}} canCompare={false} original={<p>원본</p>} summary={null}
      sourcePane={{ text: '고객사 **Northwind** Bio 보고', locations: [], meta: null }} onLocation={() => {}} />);
    await user.click(screen.getByRole('button', { name: /텍스트 찾기/ }));
    await user.type(screen.getByRole('textbox', { name: '찾을 글자' }), 'Northwind Bio{Enter}');
    await waitFor(() => expect(within(screen.getByRole('group', { name: '추출 결과에서 찾은 줄' })).getByText(/1 \/ 1줄/)).toBeTruthy());
    expect(document.querySelector('.source-line strong mark.find-hit')?.textContent).toBe('Northwind');
  });
});

describe('원문 대조 근거 버튼', () => {
  it('같은 위치가 여러 줄에 걸치면 첫 줄에만 달고, PPTX는 슬라이드로 부른다', () => {
    const text = '# 측정 결과\n\n| 구분 | 결과 |\n|---|---|\n| 온도 | −72℃ |\n\n다음 슬라이드';
    const locations = [{ start_line: 1, end_line: 5, page: 3 }, { start_line: 7, end_line: 7, page: 4 }] as ResultLocation[];
    render(<ReviewDesk mode="source" onMode={() => {}} canCompare={false} original={<p>원본</p>} summary={null}
      sourcePane={{ text, locations, meta: null, pageUnit: 'slide' }} onLocation={() => {}} />);
    expect(screen.getAllByRole('button', { name: '슬라이드 3' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: '슬라이드 4' })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: /원문 3쪽/ })).toBeNull();
  });

  it('쪽·슬라이드는 묶음 위 머리줄에 달고(줄 글 뒤가 아니다), 셀 주소는 그 줄에 단다', async () => {
    const user = userEvent.setup();
    const seen: unknown[] = [];
    const text = '설비 점검 계획\n\n본문\n\n| 항목 | 값 |\n|---|---|\n| 온도 | 1 |\n\n> 발표자 메모(슬라이드 1): 확인\n\n다음 슬라이드';
    const locations = [{ start_line: 1, end_line: 3, page: 1 }, { start_line: 7, end_line: 7, page: null, sheet: 'Sheet1', row: 2, column: 2 },
      { start_line: 9, end_line: 9, page: 1 }, { start_line: 11, end_line: 11, page: 2 }] as ResultLocation[];
    render(<ReviewDesk mode="source" onMode={() => {}} canCompare={false} original={<p>원본</p>} summary={null}
      sourcePane={{ text, locations, meta: null, pageUnit: 'slide' }} onLocation={location => seen.push(location)} />);
    // 위치 없는 줄을 지나 같은 슬라이드가 이어지면(발표자 메모) 머리줄을 다시 달지 않는다
    expect(Array.from(document.querySelectorAll('.source-place')).map(row => row.textContent)).toEqual(['슬라이드 1', '슬라이드 2']);
    const place = document.querySelector('.source-place')!;
    expect(place.nextElementSibling?.querySelector('small')?.textContent).toBe('1');
    expect(within(place as HTMLElement).getByRole('button', { name: '슬라이드 1' })).toBeTruthy();
    expect(document.querySelector('.source-line')?.querySelector('.evidence-link')).toBeNull();
    expect(document.querySelectorAll('.source-line').length).toBe(text.split('\n').length); // 머리줄은 결과 줄이 아니다
    expect(document.querySelectorAll('.source-line')[6].querySelector('.evidence-link')?.getAttribute('aria-label')).toBe('Sheet1!B2');
    await user.click(screen.getByRole('button', { name: '슬라이드 1' }));
    expect(seen).toEqual([{ page: 1, sheet: null }]);
  });
});

describe('읽기 보기의 문자 참조', () => {
  it('&gt;·&lt;·&amp;·숫자 참조를 글자로 보이고, 코드와 Markdown 원문은 저장된 글자 그대로다', async () => {
    expect(parseInline('점검 계획  &gt;  3.1 설비 &amp;gt; &#x2265;5 &#169; &#0; &copy;').map(span => span.text).join(''))
      .toBe('점검 계획  >  3.1 설비 &gt; ≥5 © &#0; &copy;');
    expect(parseInline('`a &lt; b`')[0]).toEqual({ text: 'a &lt; b', code: true });
    const user = userEvent.setup();
    const text = '계획 &gt; 설비 &lt;초안&gt;\n\n| 구분 | R&amp;D |\n|---|---|\n| 값 | &lt;5 |';
    render(<ReviewDesk mode="source" onMode={() => {}} canCompare={false} original={<p>원본</p>} summary={null}
      sourcePane={{ text, locations: [], meta: null }} onLocation={() => {}} />);
    const lineAt = (n: number) => document.querySelectorAll('.source-line')[n - 1];
    expect(lineAt(1).textContent).toBe('1계획 > 설비 <초안>');
    expect(Array.from(lineAt(3).querySelectorAll('.source-cells > span')).map(cell => cell.textContent)).toEqual(['구분', 'R&D']);
    expect(Array.from(lineAt(5).querySelectorAll('.source-cells > span')).map(cell => cell.textContent)).toEqual(['값', '<5']);
    expect(document.querySelector('script, b, img')).toBeNull(); // 글자로만 바꾼다
    await user.click(screen.getByRole('radio', { name: 'Markdown 원문' }));
    expect(lineAt(1).textContent).toBe('1계획 &gt; 설비 &lt;초안&gt;');
  });
});

describe('Markdown 원문의 표시 기호', () => {
  it('조각을 이으면 원래 줄이고, 표시 기호·주석·문자 참조만 따로 칠한다', () => {
    const cases: [string, [string, string?][]][] = [
      ['## 제목', [['## ', 'syntax'], ['제목']]],
      ['   - 하위 &gt; 값', [['   - ', 'syntax'], ['하위 '], ['&gt;', 'entity'], [' 값']]],
      ['| a | b\\|c |', [['|', 'syntax'], [' a '], ['|', 'syntax'], [' b'], ['\\', 'syntax'], ['|c '], ['|', 'syntax']]],  // 이스케이프한 세로선은 칸 글자
      ['|---|:---:|', [['|---|:---:|', 'syntax']]],
      ['<!-- image -->', [['<!-- image -->', 'comment']]],
      ['> 메모 **굵게**', [['> ', 'syntax'], ['메모 '], ['**', 'syntax'], ['굵게'], ['**', 'syntax']]],
      ['-70℃ 이하', [['-70℃ 이하']]],          // 음수는 목록 표지가 아니다
      ['3.1.3 설비', [['3.1.3 설비']]],
      ['A | B 글', [['A | B 글']]],             // 표 줄이 아니면 세로선도 글자
    ];
    for (const [line, expected] of cases) {
      const parts = rawParts(line);
      expect(parts.map(part => part.text).join('')).toBe(line);
      expect(parts.map(part => part.mark ? [part.text, part.mark] : [part.text])).toEqual(expected);
    }
    expect(rawParts('')).toEqual([]);
  });

  it('원문 대조의 Markdown 원문은 고정폭으로 기호를 흐리게 칠하고, 찾은 글자는 조각을 넘어 칠한다', async () => {
    const user = userEvent.setup();
    render(<ReviewDesk mode="source" onMode={() => {}} canCompare={false} original={<p>원본</p>} summary={null}
      sourcePane={{ text: '계획 &gt; 설비\n\n<!-- image -->', locations: [], meta: null }} onLocation={() => {}} />);
    await user.click(screen.getByRole('radio', { name: 'Markdown 원문' }));
    expect(document.querySelector('.source-lines')?.classList.contains('is-raw')).toBe(true);
    const lines = document.querySelectorAll('.source-line');
    expect([lines[0].textContent, lines[2].textContent]).toEqual(['1계획 &gt; 설비', '3<!-- image -->']);
    expect(lines[0].querySelector('.raw-entity')?.textContent).toBe('&gt;');
    expect(lines[2].querySelector('.raw-comment')?.textContent).toBe('<!-- image -->');
    await user.click(screen.getByRole('button', { name: /텍스트 찾기/ }));
    await user.type(screen.getByRole('textbox', { name: '찾을 글자' }), '획 &gt{Enter}');
    await waitFor(() => expect(Array.from(lines[0].querySelectorAll('mark.find-hit')).map(hit => hit.textContent).join('')).toBe('획 &gt'));
  });

  it('문서 상세의 원문은 저장된 글자 그대로이고, 빈 줄은 낮게 그린다. 아주 긴 결과는 칠하지 않는다', () => {
    const text = '# 제목\n\n- 항목 &amp; 값\n\n\n<!-- image -->\r\n끝';
    const { container, rerender } = render(<RawMarkdown markdown={text} />);
    const pre = container.querySelector('pre')!;
    expect(pre.textContent).toBe(text);
    expect(pre.classList.contains('is-lines')).toBe(true);
    expect(pre.querySelectorAll('.raw-line')).toHaveLength(4);  // 빈 줄은 줄 높이를 가진 span이 없다
    expect(pre.querySelector('.raw-comment')?.textContent).toBe('<!-- image -->'); // CRLF의 \r은 줄 끝 글자로 남는다
    const long = Array.from({ length: 20_001 }, (_, i) => `- 줄 ${i}`).join('\n');
    rerender(<RawMarkdown markdown={long} />);
    expect(container.querySelector('pre')!.textContent).toBe(long);
    expect(container.querySelector('pre')!.classList.contains('is-lines')).toBe(false);
    expect(container.querySelector('pre span')).toBeNull();
  });

  it('읽기 보기는 글 없는 그림 자리가 잇따르면 한 줄로 묶는다(설명이 있는 그림은 따로)', () => {
    render(<MarkdownView markdown={'앞 글\n\n<!-- image -->\n\n<!-- image -->\n\n<!-- image -->\n\n가운데\n\n<!-- image -->\n\n끝'} />);
    expect(Array.from(document.querySelectorAll('.md-figure')).map(figure => figure.textContent)).toEqual([
      '그림 자리 3곳그림 안 글자는 이 자리에 없습니다', '그림 자리그림 안 글자는 이 자리에 없습니다']);
  });
});

describe('원문 대조의 표 칸 너비', () => {
  const layout = (markdown: string) => {
    const kind = lineKinds(markdown).get(1)!;
    if (kind.role !== 'head') throw new Error('표가 아니다');
    return { least: Array.from(kind.columns.matchAll(/calc\(([\d.]+)em|(\d+px)(?=\s|$)/g), match => match[1] ? Number(match[1]) : match[2]), ...kind };
  };
  it('관리번호·날짜·숫자가 중간에서 꺾이지 않을 만큼 넓고, 열이 많으면 표를 줄이지 않고 옆으로 넘긴다', () => {
    const { least, key } = layout('| 번호 | 관리번호 | 점검일 |\n| --- | --- | --- |\n| 1 | EQ-HVAC-042 | 2026-12-23 |');
    expect(least[1]).toBeGreaterThan(6);      // 'EQ-HVAC-042'가 한 줄에 든다
    expect(least[2]).toBeGreaterThan(5);
    expect(key).toBe(0);
    const wide = layout(`|${' 측정값 |'.repeat(28)}\n|${' --- |'.repeat(28)}\n|${' 10.25 |'.repeat(28)}`);
    expect(Number(/([\d.]+)em/.exec(wide.minWidth)![1])).toBeGreaterThan(28 * 2.8);
  });
  it('값이 하나도 없는 열(가로 병합이 남긴 자리)은 가늘게 그린다', () => {
    expect(layout('| 성명 |  | 김민수 |\n| --- | --- | --- |\n| 소속 |  | 설비관리 2팀 |').least[1]).toBe('10px');
  });
});
