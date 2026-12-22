/**
 * 파싱 결과 Markdown(Docling 출력 + 콘솔 보충 구획)을 읽기 보기용 블록으로 나눈다.
 * HTML로 바꿔 주입하지 않는다. 블록과 글자 조각만 만들고 React가 그린다(문서 안의 스크립트·링크가 실행되지 않는다).
 * 원문의 어떤 줄도 버리지 않는다: 해석하지 못한 줄은 문단으로, 주석은 작은 표시로 남긴다.
 */

export type Align = 'left' | 'center' | 'right' | null;
/** ordered: Markdown 번호 목록(1. 2.). original: 글머리표 항목의 글 머리에 있던 원본 번호(가.·1)·제1조·①)를 marker로 옮긴 항목. */
export type ListItem = { depth: number; ordered: boolean; original: boolean; marker: string; text: string; line: number };
export type Block =
  | { kind: 'heading'; level: number; text: string; line: number }
  | { kind: 'paragraph'; text: string; line: number }
  | { kind: 'list'; items: ListItem[]; line: number }
  | { kind: 'table'; header: string[]; rows: string[][]; align: Align[]; line: number }
  | { kind: 'code'; lang: string; text: string; line: number }
  | { kind: 'figure'; text: string; line: number }
  | { kind: 'supplement'; line: number }
  | { kind: 'comment'; text: string; line: number }
  | { kind: 'rule'; line: number }
  | { kind: 'quote'; text: string; line: number };

/** CommonMark ATX 제목: 0~3칸 들여쓰기, # 1~6개, 그 뒤 공백·탭(또는 줄 끝). '#LOT-7'·'    # 코드'는 제목이 아니다. */
const HEADING = /^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$/;
/** 닫는 # 묶음: 앞에 공백·탭이 있을 때만(또는 내용 전체가 #일 때). '# C#'의 #은 글자다. '\###'은 이스케이프라 글자다. */
const CLOSING = /(?:^|[ \t]+)#+[ \t]*$/;

/** 한 줄이 ATX 제목이면 단계와 글(닫는 #을 뺀 것). 표·코드 안의 줄인지는 parseMarkdown이 가른다. */
export function headingOf(line: string): { level: number; text: string } | null {
  const match = HEADING.exec(line);
  if (!match) return null;
  let text = match[2] ?? '';
  const closing = CLOSING.exec(text);
  if (closing) text = text.slice(0, closing.index);
  return { level: match[1].length, text: text.trim() };
}
const LIST = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
/** Word 번호 매기기 형식이 만드는 번호 한 자리(서버 textnorm.LIST_NUMERAL과 같은 글). */
export const LIST_NUMERAL = String.raw`\d{1,3}|[０-９]{1,3}|[IVXLCDMivxlcdm]{1,6}|[A-Za-z]|[가나다라마바사아자차카타파하ㄱㄴㄷㄹㅁㅂㅅㅇㅈㅊㅋㅌㅍㅎ]`
  + String.raw`|(?:열|스물|서른|마흔|쉰|예순|일흔|여든|아흔)(?:하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉)?|하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉`
  + String.raw`|[영일이삼사오육칠팔구십백천만]{1,6}|[〇零一二三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]{1,6}|[甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌戍亥]`;
/** Docling이 글머리표 뒤에 남기는 원본 번호('- 가. 항목', '- (1) 항목', '- 제1조 항목', '- ① 항목', '- →1. 항목'). 서버 대조의 목록 표시 규칙과 같다. */
const ORIGINAL_NUMBER = new RegExp(String.raw`^((?:[^\p{L}\p{N}_\s()]{1,2}\s?)?\(?(?:제\s?(?:${LIST_NUMERAL})\s?[조항장절관편]`
  + String.raw`|(?:${LIST_NUMERAL})(?:\.(?:${LIST_NUMERAL}))*[.)．、]|[①-⑳㉑-㉟㊱-㊿⑴-⒇⒈-⒛㉠-㉻㈀-㈜])\)?)\s+(.*)$`, 'u');
const SEPARATOR = /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;
const COMMENT = /^\s*<!--\s*([\s\S]*?)\s*-->\s*$/;
const IMAGE = /^\s*!\[([^\]]*)\]\(([^)]*)\)\s*$/;
const FENCE = /^\s*(```|~~~)\s*([\w+-]*)\s*$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
export const SUPPLEMENT_MARK = 'docops:supplement';

/** 표 한 줄 → 칸. 이스케이프한 \| 는 칸 경계가 아니다. */
export function splitRow(line: string): string[] {
  let body = line.trim();
  if (body.startsWith('|')) body = body.slice(1);
  if (body.endsWith('|') && !body.endsWith('\\|')) body = body.slice(0, -1);
  const cells: string[] = [];
  let current = '';
  for (let i = 0; i < body.length; i++) {
    const ch = body[i];
    if (ch === '\\' && body[i + 1] === '|') { current += '|'; i++; continue; }
    if (ch === '|') { cells.push(current.trim()); current = ''; continue; }
    current += ch;
  }
  cells.push(current.trim());
  return cells;
}

function alignOf(cell: string): Align {
  const left = cell.startsWith(':'), right = cell.endsWith(':');
  return left && right ? 'center' : right ? 'right' : left ? 'left' : null;
}

const isTableStart = (lines: string[], i: number) =>
  lines[i].trimStart().startsWith('|') && i + 1 < lines.length && lines[i + 1].includes('-') && SEPARATOR.test(lines[i + 1]);

export function parseMarkdown(markdown: string): Block[] {
  const lines = markdown.replace(/\r\n?/g, '\n').split('\n');
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const number = i + 1;
    if (!line.trim()) { i++; continue; }
    const fence = FENCE.exec(line);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !(lines[i].trim().startsWith(fence[1]) && FENCE.test(lines[i]))) body.push(lines[i++]);
      i++;
      blocks.push({ kind: 'code', lang: fence[2], text: body.join('\n'), line: number });
      continue;
    }
    const comment = COMMENT.exec(line);
    if (comment) {
      const text = comment[1];
      blocks.push(text === 'image' ? { kind: 'figure', text: '', line: number }
        : text === SUPPLEMENT_MARK ? { kind: 'supplement', line: number } : { kind: 'comment', text, line: number });
      i++;
      continue;
    }
    const image = IMAGE.exec(line);
    if (image) { blocks.push({ kind: 'figure', text: image[1], line: number }); i++; continue; }
    const heading = headingOf(line);
    if (heading) { blocks.push({ kind: 'heading', level: heading.level, text: heading.text, line: number }); i++; continue; }
    if (isTableStart(lines, i)) {
      const header = splitRow(line);
      const align = splitRow(lines[i + 1]).map(alignOf);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].trimStart().startsWith('|')) rows.push(splitRow(lines[i++]));
      const width = Math.max(header.length, ...rows.map(row => row.length));
      const pad = (row: string[]) => row.concat(Array(width - row.length).fill(''));
      blocks.push({ kind: 'table', header: pad(header), rows: rows.map(pad), align: Array.from({ length: width }, (_, c) => align[c] ?? null), line: number });
      continue;
    }
    if (RULE.test(line)) { blocks.push({ kind: 'rule', line: number }); i++; continue; }
    if (LIST.test(line)) {
      const items: ListItem[] = [];
      const indents: number[] = [];
      while (i < lines.length && lines[i].trim() && !isTableStart(lines, i)) {
        const match = LIST.exec(lines[i]);
        if (!match) {
          // 목록 항목에 이어지는 줄(들여 쓴 줄)은 앞 항목에 붙인다. 표·제목·주석이 오면 목록을 끝낸다.
          if (HEADING.test(lines[i]) || COMMENT.test(lines[i]) || !/^\s/.test(lines[i]) || !items.length) break;
          items[items.length - 1].text += '\n' + lines[i].trim();
          i++;
          continue;
        }
        const indent = match[1].replace(/\t/g, '    ').length;
        while (indents.length && indents[indents.length - 1] > indent) indents.pop();
        if (!indents.length || indents[indents.length - 1] < indent) indents.push(indent);
        const ordered = /\d/.test(match[2]);
        const original = ordered ? null : ORIGINAL_NUMBER.exec(match[3]);
        items.push({ depth: indents.length - 1, ordered, original: Boolean(original), marker: original ? original[1] : match[2],
          text: original ? original[2] : match[3], line: i + 1 });
        i++;
      }
      blocks.push({ kind: 'list', items, line: number });
      continue;
    }
    if (line.trimStart().startsWith('>')) {
      const body: string[] = [];
      while (i < lines.length && lines[i].trimStart().startsWith('>')) body.push(lines[i++].trimStart().replace(/^>\s?/, ''));
      blocks.push({ kind: 'quote', text: body.join('\n'), line: number });
      continue;
    }
    const body: string[] = [];
    while (i < lines.length && lines[i].trim() && !isTableStart(lines, i) && !HEADING.test(lines[i]) && !COMMENT.test(lines[i])
      && !FENCE.test(lines[i]) && !(body.length && LIST.test(lines[i]))) body.push(lines[i++]);
    blocks.push({ kind: 'paragraph', text: body.join('\n'), line: number });
  }
  return blocks;
}

export type Span = { text: string; bold?: boolean; italic?: boolean; code?: boolean; strike?: boolean; href?: string };

const INLINE = /(`+)([\s\S]*?)\1|\*\*([\s\S]+?)\*\*|__([\s\S]+?)__|~~([\s\S]+?)~~|\*([^*\s][^*]*?)\*|(?<![\w\\])_([^_\s][^_]*?)_(?!\w)|\[([^\]]+)\]\(([^)\s]+)\)/g;
const ESCAPE = /\\([\\`*_{}[\]()#+\-.!|<>~])/g;
// Docling은 본문의 <, >, &를 &lt; &gt; &amp;로 써서 Markdown 원문에 문자 참조가 남는다.
const ENTITY = /&(#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|amp|lt|gt|quot|apos|nbsp);/g;
const NAMED: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\u00a0' };

/** HTML 문자 참조를 글자로 바꾼다(한 번만: '&amp;gt;'는 '&gt;'). 글로만 바꾸며 HTML로 해석하지 않는다. */
export function decodeEntities(text: string) {
  if (!text.includes('&')) return text;
  return text.replace(ENTITY, (whole, name: string) => {
    if (name[0] !== '#') return NAMED[name];
    const code = name[1] === 'x' || name[1] === 'X' ? parseInt(name.slice(2), 16) : parseInt(name.slice(1), 10);
    return code > 0 && code <= 0x10ffff && (code < 0xd800 || code > 0xdfff) ? String.fromCodePoint(code) : whole;
  });
}

/** 읽기 보기에 보이는 글: 굵게·기울임 표시와 이스케이프를 걷고 문자 참조를 글자로 바꾼다(찾기가 화면에 보이는 글로 찾는다). */
export const inlineText = (text: string) => parseInline(text).map(span => span.text).join('');

/** 굵게·기울임·코드·취소선·링크만 알아본다. 링크는 주소를 보여 줄 뿐 열지 않는다. */
export function parseInline(text: string, inherited: Omit<Span, 'text'> = {}): Span[] {
  const spans: Span[] = [];
  let last = 0;
  const push = (value: string, style: Omit<Span, 'text'> = {}) => {
    if (value) spans.push({ text: style.code ? value : decodeEntities(value.replace(ESCAPE, '$1')), ...inherited, ...style });
  };
  for (const match of text.matchAll(INLINE)) {
    const index = match.index ?? 0;
    if (index > 0 && text[index - 1] === '\\') continue;
    push(text.slice(last, index));
    if (match[1]) push(match[2], { code: true });
    else if (match[3] ?? match[4]) spans.push(...parseInline((match[3] ?? match[4])!, { ...inherited, bold: true }));
    else if (match[5]) spans.push(...parseInline(match[5], { ...inherited, strike: true }));
    else if (match[6] ?? match[7]) spans.push(...parseInline((match[6] ?? match[7])!, { ...inherited, italic: true }));
    else if (match[8]) push(match[8], { href: match[9] });
    last = index + match[0].length;
  }
  push(text.slice(last));
  return spans;
}

/** Markdown 원문 한 줄의 조각: 글자는 그대로 두고 표시 기호(제목·목록·인용 표지, 표 세로선·구분선, 굵게 표시, 이스케이프)·주석·문자 참조만 따로 칠한다. 조각을 이으면 원래 줄이다. */
export type RawPart = { text: string; mark?: 'syntax' | 'comment' | 'entity' };
const RAW_RULE = /^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$/;
const RAW_LEAD = /^\s*(?:>\s?)*\s*(?:#{1,6}\s+|(?:[-*+]|\d{1,9}[.)])\s+)?/;
const RAW_TOKEN = /<!--[\s\S]*?(?:-->|$)|&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|amp|lt|gt|quot|apos|nbsp);|\\[!-/:-@[-`{-~]|\*\*|__|~~|\|/g;

export function rawParts(line: string): RawPart[] {
  if (!line) return [];
  if (RAW_RULE.test(line) && line.includes('-')) return [{ text: line, mark: 'syntax' }];
  const parts: RawPart[] = [];
  const push = (text: string, mark?: RawPart['mark']) => {
    if (!text) return;
    const last = parts[parts.length - 1];
    if (last && last.mark === mark) last.text += text; else parts.push(mark ? { text, mark } : { text });
  };
  const lead = RAW_LEAD.exec(line)?.[0] ?? '';
  push(lead, lead.trim() ? 'syntax' : undefined);
  const table = line.trimStart().startsWith('|');
  let at = lead.length;
  for (const match of line.slice(lead.length).matchAll(RAW_TOKEN)) {
    const start = lead.length + (match.index ?? 0), token = match[0];
    if (token === '|' && !table) continue; // 표 줄이 아니면 세로선도 글자다
    push(line.slice(at, start));
    if (token[0] === '\\') { push('\\', 'syntax'); push(token.slice(1)); } // 이스케이프한 글자는 글자다
    else push(token, token.startsWith('<!--') ? 'comment' : token.startsWith('&') ? 'entity' : 'syntax');
    at = start + token.length;
  }
  push(line.slice(at));
  return parts;
}

/** 숫자(단위 포함)만 든 칸. 오른쪽 정렬해 자릿수를 맞춘다. */
export const isNumeric = (cell: string) => /^[-−+±≤≥<>~]?\s*\d[\d,]*(\.\d+)?\s*(%|‰|℃|°C|[a-zA-Zµμ²³/·]{1,8})?$/.test(cell.trim());

/** 화면 폭으로 센 글자 수(한글·한자·전각은 2칸). 표 칸 너비 비율에 쓴다. */
export function displayWidth(text: string) {
  let width = 0;
  for (const ch of text) width += /[ᄀ-ᅟ⺀-꓏가-힣豈-﫿︰-﹏＀-｠￠-￦]/.test(ch) ? 2 : 1;
  return width;
}

/** 글이 차지하는 대강의 너비(em). 표 칸이 낱말·관리번호·숫자를 중간에서 꺾지 않을 최소 너비에 쓴다. */
function textEm(text: string) {
  let em = 0;
  for (const ch of text) em += displayWidth(ch) === 2 ? 1 : /[A-Z0-9%@&±≤≥]/.test(ch) ? .68 : /[\s.,:;'|()[\]\-/]/.test(ch) ? .4 : .58;
  return em;
}
const CELL_PADDING_PX = 17, VOID_PX = 10, TOKEN_MAX_EM = 15, TEXT_MIN_EM = 9;
/** 칸 너비: 값이 하나도 없는 열(가로 병합이 남긴 빈 열)은 가늘게, 나머지는 가장 긴 낱말이 들어갈 만큼은 되게. 표가 화면보다 넓어지면 가로로 민다. */
function tableLayout(header: string[], rows: string[][]) {
  const columns: string[] = [];
  let em = 0, px = 0, key = -1;
  header.forEach((cell, c) => {
    const texts = [cell, ...rows.map(row => row[c] ?? '')];
    if (texts.every(text => !text.trim())) { columns.push(`${VOID_PX}px`); px += VOID_PX; return; }
    let token = 1.2, longest = 0;
    for (const text of texts) {
      longest = Math.max(longest, textEm(text));
      for (const word of text.split(/\s+/)) token = Math.max(token, textEm(word));
    }
    const least = Math.round(Math.max(Math.min(token, TOKEN_MAX_EM), Math.min(longest, TEXT_MIN_EM)) * 100) / 100;
    if (key < 0 && least <= 12) key = c;
    em += least; px += CELL_PADDING_PX;
    columns.push(`minmax(calc(${least}em + ${CELL_PADDING_PX}px), ${Math.min(40, Math.max(3, ...texts.map(displayWidth)))}fr)`);
  });
  return { columns: columns.join(' '), minWidth: `calc(${Math.round(em * 100) / 100}em + ${px}px)`, key };
}

/** columns·minWidth: 같은 표의 모든 줄이 함께 쓰는 칸 너비와 표의 최소 너비. key: 가로로 밀 때 왼쪽에 남길 열(첫 값 열, 없으면 -1). head: 머리글 줄 번호. */
export type TableLine = { role: 'head' | 'rule' | 'row'; cells: string[]; columns: string; minWidth: string; key: number; head: number };
/** 줄 단위 화면(원문 대조)이 쓰는 줄 해석. 읽기 보기와 같은 블록 해석기(parseMarkdown)에서 나온다. */
export type LineKind = TableLine | { role: 'heading'; level: number; text: string } | { role: 'code' }
  | { role: 'item'; depth: number; ordered: boolean; original: boolean; marker: string; text: string } | { role: 'quote'; text: string };

/** 줄 번호 → 표 줄·제목 줄·코드 줄·목록 항목 줄·인용 줄. 같은 표의 줄은 같은 칸 너비를 쓴다. 코드 블록 안의 '# …'은 제목이 아니다. */
export function lineKinds(markdown: string): Map<number, LineKind> {
  const result = new Map<number, LineKind>();
  for (const block of parseMarkdown(markdown)) {
    if (block.kind === 'heading') result.set(block.line, { role: 'heading', level: block.level, text: block.text });
    else if (block.kind === 'code') {
      const lines = block.text ? block.text.split('\n').length : 0;
      for (let n = block.line; n <= block.line + lines + 1; n++) result.set(n, { role: 'code' });
    } else if (block.kind === 'table') {
      const layout = { ...tableLayout(block.header, block.rows), head: block.line };
      result.set(block.line, { role: 'head', cells: block.header, ...layout });
      result.set(block.line + 1, { role: 'rule', cells: [], ...layout });
      block.rows.forEach((row, index) => result.set(block.line + 2 + index, { role: 'row', cells: row, ...layout }));
    } else if (block.kind === 'list') {
      for (const { line, depth, ordered, original, marker, text } of block.items) result.set(line, { role: 'item', depth, ordered, original, marker, text: text.split('\n')[0] });
    } else if (block.kind === 'quote') {
      block.text.split('\n').forEach((text, index) => result.set(block.line + index, { role: 'quote', text }));
    }
  }
  return result;
}

/** 줄 번호 → 표 줄 정보(lineKinds의 표 줄만). */
export function tableLines(markdown: string): Map<number, TableLine> {
  const result = new Map<number, TableLine>();
  for (const [line, kind] of lineKinds(markdown)) if (kind.role === 'head' || kind.role === 'rule' || kind.role === 'row') result.set(line, kind);
  return result;
}
