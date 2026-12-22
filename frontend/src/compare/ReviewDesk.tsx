import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, MouseEvent, PointerEvent, ReactNode } from 'react';
import { BookOpen, GitCompareArrows, LocateFixed, Search } from 'lucide-react';
import { ResultReview, pageLabel, type ResultPane, type ReviewEvidence, type ReviewLocation } from './ResultReview';
import { cellCoordinates, columnName } from './worksheet';
import { HelpTip } from '../ui';
import { Highlighted, TextFind, type ResultPlace } from './TextFind';
import { clearPaint, findRanges, isSearchable, type FindQuery } from './textSearch';
import { OriginalFind } from './originalFind';
import type { SourceFind } from '../api/live';
import { lines } from './diff';
import { inlineText, lineKinds, rawParts } from '../markdown';
import type { LineKind, TableLine } from '../markdown';
import { Inline, ResultModeSwitch, useResultMode } from '../MarkdownView';
import type { ReviewMode } from '../navigation';
import type { ShowAt } from './ReviewChecks';
import './compare.css';

const SPLIT_KEY = 'docops.review.split';
const PICK_HELP = '칸이나 줄을 누르면 원본의 그 자리를 표시합니다. 원본에서 칸을 누르거나 쪽·시트를 넘기면 결과도 따라옵니다.';
/** 읽기 보기의 글머리표: 결과 Markdown의 '-'는 목록 표시일 뿐이라 깊이마다 브라우저 기본 모양(●·○·■ 차례)으로 그린다. */
const BULLETS = ['•', '◦', '▪'];

function paint(part: string, offset: number, ranges: [number, number][]): ReactNode {
  const pieces: ReactNode[] = [];
  let at = 0;
  for (const [start, end] of ranges) {
    const from = Math.max(start - offset, at), to = Math.min(end - offset, part.length);
    if (to <= from) continue;
    if (from > at) pieces.push(part.slice(at, from));
    pieces.push(<mark key={from} className="find-hit">{part.slice(from, to)}</mark>);
    at = to;
  }
  if (at < part.length) pieces.push(part.slice(at));
  return pieces;
}
const SPLIT_MIN = 25, SPLIT_MAX = 75;
function readSplit() {
  try {
    const value = Number(localStorage.getItem(SPLIT_KEY));
    return value >= SPLIT_MIN && value <= SPLIT_MAX ? value : 50;
  } catch { return 50; }
}
function saveSplit(value: number) {
  try { localStorage.setItem(SPLIT_KEY, String(value)); } catch { /* 기억하지 못해도 동작은 같다 */ }
}

/** 강조한 결과 줄. column: 그 줄에서 짚은 칸, still: 결과에서 직접 눌러 이미 보고 있는 줄이라 스크롤하지 않는다. */
type Lit = { line: number; end?: number; text?: string; column?: number; still?: boolean };

type ShownLine = { number: number; table?: TableLine; place: ReactNode; line: ReactNode };
/** 이어진 표 줄을 한 상자로 묶는다: 머리글을 위에 남기고 넓은 표를 함께 가로로 민다. 쪽 나눔(120줄)으로 표가 중간부터 보이면 머리글을 다시 그린다. */
function grouped(shown: ShownLine[], kindOf: (line: number) => LineKind | undefined, inline: (text: string) => ReactNode): ReactNode[] {
  const out: ReactNode[] = [];
  for (let i = 0; i < shown.length;) {
    const { number, table, place, line } = shown[i];
    if (place) out.push(place);
    if (!table) { out.push(line); i += 1; continue; }
    const rows = [line];
    let end = i + 1;
    while (end < shown.length && shown[end].table?.head === table.head && !shown[end].place) { rows.push(shown[end].line); end += 1; }
    const head = table.role === 'head' ? undefined : kindOf(table.head);
    out.push(<div className="source-table" key={`table-${number}`}>
      {head?.role === 'head' && <div className="source-line is-table is-head is-again"><small data-tip="위쪽에서 이어진 표의 머리글">↑</small>
        <div><span className="source-table-line"><span className="source-cells is-head" style={{ gridTemplateColumns: head.columns, minWidth: head.minWidth }}>{head.cells.map((cell, c) =>
          <span key={c} className={c === head.key ? 'is-key' : undefined}>{inline(cell)}</span>)}</span></span></div></div>}
      {rows}</div>);
    i = end;
  }
  return out;
}

type Props = {
  mode: ReviewMode; onMode: (mode: ReviewMode) => void; canCompare: boolean;
  baseline?: ResultPane; candidate?: ResultPane; original: ReactNode; summary: ReactNode;
  sourcePane?: ResultPane; sourceControl?: ReactNode; pairControls?: ReactNode;
  sourceStatus?: ReactNode; pairStatus?: ReactNode;
  sourceKey?: string; onEvidenceSide?: (side: ReviewEvidence['side']) => void;
  onLocation: (location: ReviewLocation) => void;
  /** 모드 전환 줄 왼쪽에 둘 머리(뒤로 가기·문서 이름). */
  heading?: ReactNode;
  /** 화면 높이를 채우고 두 칸이 각각 안에서 스크롤한다(문서 상세의 원문 대조). */
  fill?: boolean;
  /** 원문 대조 위 '확인할 곳' 막대. show로 원본 위치와 결과 줄을 옮긴다. tools는 막대에 둘 '찾기' 단추. */
  checks?: (show: ShowAt, tools: ReactNode) => ReactNode;
  /** 텍스트 찾기의 원본 쪽: 원본 파일 전체에서 찾는다. 없으면 화면에 그린 원본에서만 찾는다. */
  findSource?: (text: string, ignoreSpaces: boolean, signal: AbortSignal) => Promise<SourceFind>;
  /** 원본에서 고른 칸이나 넘긴 쪽·시트. 결과 칸이 그 자리로 간다(n은 고른 차례) */
  followed?: { location: ReviewLocation; n: number };
  /** 처음 열 때 강조할 결과 줄(주소의 line) */
  initialLine?: number;
};
export function ReviewDesk({ mode, onMode, canCompare, baseline, candidate, original, summary, sourcePane, sourceControl, pairControls, sourceStatus, pairStatus, sourceKey, onEvidenceSide, onLocation, heading, fill = false, checks, initialLine, findSource, followed }: Props) {
  const [mobilePane, setMobilePane] = useState<'original' | 'output'>('output');
  const [page, setPage] = useState(0);
  const [highlight, setHighlight] = useState<Lit>();
  const [top, setTop] = useState<{ line: number; n: number }>();
  const [split, setSplit] = useState(readSplit);
  const pair = useRef<HTMLDivElement>(null);
  const appliedLine = useRef(false);
  const [openedRuns, setOpenedRuns] = useState(mode === 'runs');
  const [openedSummary, setOpenedSummary] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const source = useRef<HTMLDivElement>(null);
  const evidenceTrigger = useRef<HTMLElement | null>(null);
  const desk = useRef<HTMLDivElement>(null);
  const findInput = useRef<HTMLInputElement>(null);
  const findToggle = useRef<HTMLButtonElement>(null);
  const [findOpen, setFindOpen] = useState(false);
  const [findQuery, setFindQuery] = useState<FindQuery>({ text: '', ignoreSpaces: false });
  const [originalPlace, setOriginalPlace] = useState<{ page: number; occurrence: number } | null>(null);
  const view = canCompare ? mode : 'source';
  const output = useMemo(() => sourcePane?.text ? lines(sourcePane.text) : [], [sourcePane?.text]);
  const [textMode, setTextMode] = useResultMode();
  // 읽기 보기: 줄 번호와 원문 위치는 그대로 두고 표 줄은 칸으로, 제목 줄은 제목으로 그린다. 읽기 보기(상세)와 같은 블록 해석기를 쓴다
  // (한글 폭을 2칸으로 세어 같은 표는 같은 칸 너비. 코드 블록 안의 '# …'·'#LOT-7'은 제목이 아니다).
  const kinds = useMemo(() => textMode === 'read' && sourcePane?.text ? lineKinds(sourcePane.text) : new Map<number, LineKind>(), [sourcePane?.text, textMode]);
  const findLines = useMemo(() => textMode === 'read' ? output.map(inlineText) : output, [output, textMode]);
  useEffect(() => { if (mode === 'runs') setOpenedRuns(true); }, [mode]);
  const lastSource = useRef(sourceKey);
  useEffect(() => {
    if (lastSource.current === sourceKey) return;
    lastSource.current = sourceKey;
    if (!highlight || highlight.text !== sourcePane?.text) { setPage(0); setHighlight(undefined); }
  }, [sourceKey, highlight, sourcePane?.text]);
  useEffect(() => {
    const box = viewport.current;
    const line = box?.querySelector<HTMLElement>('.source-line.is-evidence');
    if (view !== 'source' || !box || !line || highlight?.still) return;
    box.scrollTop += line.getBoundingClientRect().top - box.getBoundingClientRect().top - Math.min(96, box.clientHeight / 4);
    const cell = line.querySelector<HTMLElement>('.is-hit'), kept = line.querySelector<HTMLElement>('.is-key');
    if (!cell) return;
    const outer = box.getBoundingClientRect(), inner = cell.getBoundingClientRect(), left = kept && kept !== cell ? kept.getBoundingClientRect().right : outer.left;
    if (inner.left < left || inner.right > outer.right - 48) box.scrollLeft += inner.left - left - 24;
  }, [highlight, view, sourcePane?.text, mobilePane]);
  // 원본에서 칸을 고르면 그 행의 줄을 강조하고, 쪽·시트를 넘기면 그 쪽·시트의 첫 줄로 간다.
  useEffect(() => {
    if (!followed || !sourcePane?.text) return;
    const { page: number, sheet, cell } = followed.location;
    const places = [...(sourcePane.locations ?? [])].sort((a, b) => a.start_line - b.start_line);
    const at = cell ? cellCoordinates(cell) : null;
    const inRow = places.filter(l => sheet && l.sheet === sheet && at && l.row === at.row);
    const exact = inRow.find(l => l.column && l.columns && at!.column >= l.column && at!.column < l.column + l.columns);
    if (exact) {
      setHighlight({ line: exact.start_line, end: exact.end_line, text: sourcePane.text, column: at!.column - exact.column! });
      setPage(Math.floor((exact.start_line - 1) / 120));
      return;
    }
    const first = number ? places.find(l => l.page === number) : places.find(l => l.sheet === sheet && (l.row ?? 0) >= (at?.row ?? 1)) ?? places.filter(l => l.sheet === sheet).pop();
    if (!first) return;
    setHighlight(undefined);
    setPage(Math.floor((first.start_line - 1) / 120));
    setTop({ line: first.start_line, n: followed.n });
  }, [followed]);
  useEffect(() => {
    const box = viewport.current;
    const line = top && box?.querySelector<HTMLElement>(`[data-line="${top.line}"]`);
    if (box && line) box.scrollTop += line.getBoundingClientRect().top - box.getBoundingClientRect().top - 40;
  }, [top]);
  const pageCount = Math.max(1, Math.ceil(output.length / 120));
  const show = useCallback<ShowAt>((location, line, lineEnd) => {
    if (location) onLocation(location);
    if (line) {
      setHighlight({ line, end: lineEnd && lineEnd >= line ? lineEnd : line, text: sourcePane?.text });
      setPage(Math.floor((line - 1) / 120));
      setMobilePane(location ? 'original' : 'output');
    } else if (location) setMobilePane('original');
    onMode('source');
  }, [onLocation, onMode, sourcePane?.text]);
  useEffect(() => {
    if (appliedLine.current || !initialLine || !sourcePane?.text) return;
    appliedLine.current = true;
    setHighlight({ line: initialLine, end: initialLine, text: sourcePane.text });
    setPage(Math.floor((initialLine - 1) / 120));
  }, [initialLine, sourcePane?.text]);
  const lit = (number: number) => !!highlight && highlight.text === sourcePane?.text && number >= highlight.line && number <= (highlight.end ?? highlight.line);
  const marking = findOpen && isSearchable(findQuery) ? findQuery : null;
  const originalFind = useMemo(() => marking ? { query: marking, page: originalPlace?.page ?? null, occurrence: originalPlace?.occurrence ?? -1 } : null,
    [marking, originalPlace]);
  const mark = (text: string) => marking ? <Highlighted text={text} query={marking} /> : text;
  // 찾은 범위는 보이는 글 전체에서 잡고 조각(굵게·기울임)마다 나눠 칠한다: 'Northwind **Bio**'에서도 'Northwind Bio'를 칠한다.
  const inline = (text: string) => {
    const ranges = marking ? findRanges(inlineText(text), marking, 200) : [];
    return <Inline text={text} mark={ranges.length ? (part, offset) => paint(part, offset, ranges) : undefined} />;
  };
  // Markdown 원문: 글자는 저장된 그대로, 표시 기호·주석·문자 참조만 흐리게 칠한다. 찾은 범위는 줄 전체에서 잡아 조각마다 칠한다.
  const raw = (text: string) => {
    const ranges = marking ? findRanges(text, marking, 200) : [];
    let offset = 0;
    return rawParts(text).map((part, index) => {
      const body = ranges.length ? paint(part.text, offset, ranges) : part.text;
      offset += part.text.length;
      return part.mark ? <span key={index} className={`raw-${part.mark}`}>{body}</span> : <Fragment key={index}>{body}</Fragment>;
    });
  };
  const openFind = useCallback(() => {
    setFindOpen(true);
    // 새로 열면 TextFind가 그리는 즉시 칸에 둔다. 다음 프레임에 고르면 그 사이 입력한 글자가 골라져 다음 글자에 덮인다.
    const input = findInput.current;
    if (input) { input.focus(); input.select(); }
  }, []);
  const closeFind = useCallback(() => {
    setFindOpen(false); clearPaint();
    requestAnimationFrame(() => findToggle.current?.focus());
  }, []);
  // 결과를 120줄씩 나눠 그려 브라우저 찾기는 다른 쪽을 못 찾는다. 찾기 칸에서 다시 누르면 브라우저 찾기로 넘긴다.
  useEffect(() => {
    if (view !== 'source') return;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || event.key.toLowerCase() !== 'f') return;
      if (!desk.current || desk.current.closest('[hidden]') || document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      if (document.activeElement === findInput.current) return;
      event.preventDefault();
      openFind();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [view, openFind]);
  const placeOf = useCallback((line: number): ResultPlace | null => {
    const location = sourcePane?.locations?.find(l => l.start_line <= line && l.end_line >= line && (l.page || l.sheet));
    if (!location) return null;
    if (location.page) return { page: location.page };
    return { sheet: location.sheet!, row: location.row ?? undefined, cell: location.column && location.row ? columnName(location.column) + location.row : undefined };
  }, [sourcePane?.locations]);
  const findResult = useCallback((line: number, focusPane: boolean) => {
    setHighlight({ line, end: line, text: sourcePane?.text });
    setPage(Math.floor((line - 1) / 120));
    if (focusPane) setMobilePane('output');
  }, [sourcePane?.text]);
  const findOriginal = useCallback((location: ReviewLocation | undefined, focusPane: boolean) => {
    if (location) onLocation(location);
    if (focusPane) setMobilePane('original');
  }, [onLocation]);
  /** 결과의 칸(column)이나 줄을 누르면 원본의 그 자리를 짚는다: 시트는 그 칸, PDF는 그 쪽에서 같은 글이 놓인 자리. 키보드로는 줄 옆의 위치 단추와 텍스트 찾기를 쓴다. */
  const pick = (event: MouseEvent<HTMLElement>, number: number, text: string, cells?: string[]) => {
    const target = event.target as Element;
    if (target.closest('button, a') || window.getSelection()?.toString().trim()) return;    // 글을 끌어 고르는 중이다
    const place = sourcePane?.locations?.find(l => l.start_line <= number && l.end_line >= number && (l.page || l.sheet));
    if (!place) return;
    const picked = target.closest<HTMLElement>('[data-column]')?.dataset.column;
    const column = picked === undefined ? undefined : Number(picked);
    if (place.sheet) {
      if (!place.row || !place.column) return;
      const shift = column !== undefined && cells?.length === place.columns ? column : 0;      // 숨긴 열을 뺀 표는 칸 수가 달라 행의 첫 칸으로 간다
      onLocation({ page: null, sheet: place.sheet, cell: columnName(place.column + shift) + place.row });
    } else {
      const plain = cells?.map(cell => inlineText(cell).trim());
      const value = plain && column !== undefined ? plain[column] : text;
      if (!value.trim()) return;
      onLocation({ page: place.page, sheet: null, mark: sourcePane?.pageUnit === 'slide' ? undefined
        : { text: value, near: plain?.filter((cell, c) => cell && c !== column).sort((a, b) => b.length - a.length), nth: plain?.slice(0, column).filter(cell => cell === value).length } });
    }
    setHighlight({ line: number, end: number, text: sourcePane?.text, column, still: true });
    setMobilePane('original');
  };
  const findButton = <button type="button" ref={findToggle} className="rc-list-toggle tf-toggle" aria-pressed={findOpen} aria-keyshortcuts="Control+F Meta+F"
    data-tip="원본과 추출 결과 전체에서 글자 찾기 · Ctrl+F (찾기 칸에서 한 번 더 누르면 브라우저 찾기)" onClick={() => findOpen ? closeFind() : openFind()}>
    <Search size={14} aria-hidden="true" />텍스트 찾기</button>;
  function resize(clientX: number) {
    const box = pair.current?.getBoundingClientRect();
    if (!box || !box.width) return;
    setSplit(Math.round(Math.min(SPLIT_MAX, Math.max(SPLIT_MIN, (clientX - box.left) * 100 / box.width))));
  }
  function startResize(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    event.preventDefault();
    const handle = event.currentTarget;
    handle.setPointerCapture?.(event.pointerId);
    const move = (next: globalThis.PointerEvent) => resize(next.clientX);
    const stop = () => {
      handle.removeEventListener('pointermove', move); handle.removeEventListener('pointerup', stop); handle.removeEventListener('pointercancel', stop);
      setSplit(value => { saveSplit(value); return value; });
    };
    handle.addEventListener('pointermove', move); handle.addEventListener('pointerup', stop); handle.addEventListener('pointercancel', stop);
  }
  function keyResize(event: KeyboardEvent<HTMLDivElement>) {
    const next = event.key === 'ArrowLeft' ? split - 2 : event.key === 'ArrowRight' ? split + 2 : event.key === 'Home' ? SPLIT_MIN
      : event.key === 'End' ? SPLIT_MAX : event.key === 'Enter' ? 50 : null;
    if (next === null) return;
    event.preventDefault();
    const value = Math.min(SPLIT_MAX, Math.max(SPLIT_MIN, next));
    setSplit(value); saveSplit(value);
  }
  const shownPage = Math.min(page, pageCount - 1);
  const reveal = (location: ReviewLocation, line: number, side?: ReviewEvidence['side']) => {
    const pane = side ? side === 'left' ? baseline : candidate : sourcePane;
    if (side) onEvidenceSide?.(side);
    setHighlight({line, text:pane?.text});
    setPage(Math.floor((line - 1) / 120));
    if (view === 'runs') evidenceTrigger.current = document.activeElement as HTMLElement;
    onLocation(location); setMobilePane('original'); onMode('source');
    requestAnimationFrame(() => source.current?.focus({ preventScroll: true }));
  };
  useEffect(() => {
    if (view !== 'runs' || !evidenceTrigger.current) return;
    const frame = requestAnimationFrame(() => evidenceTrigger.current?.focus({preventScroll:true}));
    return () => cancelAnimationFrame(frame);
  }, [view]);
  const canPick = !!sourcePane?.locations?.some(l => l.page || l.sheet && l.row);
  return <div ref={desk} className={'review-desk' + (fill ? ' is-fill' : '')}>
    <div className="review-mode-bar">{heading}<div className="review-modes" role="group" aria-label="검수 방식">
      <button aria-pressed={view === 'source'} onClick={() => onMode('source')}><BookOpen size={17}/>원문 대조</button>
      <button aria-pressed={view === 'runs'} disabled={!canCompare} onClick={() => onMode('runs')}><GitCompareArrows size={17}/>실행 비교</button>
    </div>{!canCompare && <small>실행 비교는 성공한 결과 2개부터 가능합니다.</small>}</div>
    <div hidden={view !== 'source'} className="review-source-view">
      {checks?.(show, findButton)}
      {findOpen && <TextFind lines={findLines} query={findQuery} onQuery={setFindQuery} onClose={closeFind} inputRef={findInput}
        fromLine={highlight?.text === sourcePane?.text && highlight ? highlight.line : shownPage * 120 + 1} placeOf={placeOf}
        goResult={findResult} goOriginal={findOriginal} findSource={findSource} sourceRoot={source} onOriginalPlace={setOriginalPlace} />}
      <div className="review-mobile-switch" role="group" aria-label="대조 자료">
        <button aria-pressed={mobilePane === 'original'} onClick={() => setMobilePane('original')}>원문</button>
        <button aria-pressed={mobilePane === 'output'} onClick={() => setMobilePane('output')}>추출 결과</button>
      </div>
      <div className="source-pair" data-pane={mobilePane} ref={pair} style={fill ? { ['--split' as string]: `${split}%` } : undefined}>
        <div className="source-original" ref={source} tabIndex={-1}><OriginalFind.Provider value={originalFind}>{original}</OriginalFind.Provider></div>
        {fill && <div className="source-split" role="separator" aria-orientation="vertical" aria-label="원본과 추출 결과 폭"
          aria-valuemin={SPLIT_MIN} aria-valuemax={SPLIT_MAX} aria-valuenow={split} aria-valuetext={`원본 ${split}%`} tabIndex={0}
          data-tip="끌거나 ←·→로 폭을 바꿉니다. Enter·두 번 누르면 반반" onPointerDown={startResize} onKeyDown={keyResize}
          onDoubleClick={() => { setSplit(50); saveSplit(50); }}><span aria-hidden="true" /></div>}
        <section className="source-output" aria-label="추출 결과"><header><h2>추출 결과{canPick && <> <HelpTip side="bottom" text={PICK_HELP} /></>}</h2>{!checks && findButton}{sourceControl}<ResultModeSwitch value={textMode} onChange={setTextMode} />{sourcePane?.meta}</header>
          <div className={'source-lines' + (textMode === 'raw' ? ' is-raw' : '') + (canPick ? ' can-pick' : '')} ref={viewport} tabIndex={0} aria-label="추출 본문">
          {sourceStatus}
          {!sourceStatus && !output.length && <p>표시할 추출 텍스트가 없습니다.</p>}
          {(() => { let previous = new Set<string>(), lastPlace = ''; return grouped(output.slice(shownPage * 120, (shownPage + 1) * 120).map((value, i) => {
            const number = shownPage * 120 + i + 1;
            const locations = sourcePane?.locations?.filter(l => l.start_line <= number && l.end_line >= number) ?? [];
            const origins = new Map<string, ReviewLocation>();
            for (const l of locations) {
              if (l.page) origins.set(pageLabel(l.page, sourcePane?.pageUnit), {page:l.page, sheet:null});
              else if (l.sheet && l.column && l.row) {
                const cell = columnName(l.column) + l.row;
                origins.set(l.sheet + '!' + cell, {page:null, sheet:l.sheet, cell});
              }
            }
            // 쪽·슬라이드는 바뀔 때만 묶음 위 머리줄로 단다(위치 없는 빈 줄을 지나도 같은 쪽이면 다시 달지 않는다).
            // 셀 주소는 같은 주소가 이어지는 줄의 첫 줄에 단다.
            const pages = Array.from(origins).filter(([, loc]) => loc.page);
            const placeKey = pages.map(([label]) => label).join('\n');
            const places = placeKey && placeKey !== lastPlace ? pages : [];
            if (placeKey) lastPlace = placeKey;
            const cells = Array.from(origins).filter(([, loc]) => !loc.page);
            const shown = cells.filter(([label]) => !previous.has(label));
            previous = new Set(cells.map(([label]) => label));
            const kind = kinds.get(number);
            const table = kind && (kind.role === 'head' || kind.role === 'rule' || kind.role === 'row') ? kind : undefined;
            const heading = kind?.role === 'heading' ? kind : null;
            const item = kind?.role === 'item' ? kind : null;
            const quote = kind?.role === 'quote' ? kind : null;
            const body = table ? table.role === 'rule' ? <span className="source-cells-rule" aria-hidden="true" />
              : <span className="source-table-line"><span className={`source-cells${table.role === 'head' ? ' is-head' : ''}`} style={{ gridTemplateColumns: table.columns, minWidth: table.minWidth }}>{table.cells.map((cell, c) => <span key={c} data-column={c}
                className={[c === table.key ? 'is-key' : '', lit(number) && highlight?.column === c ? 'is-hit' : ''].filter(Boolean).join(' ') || undefined}>{inline(cell)}</span>)}</span>
                {/* 표 줄은 칸 정렬이 흐트러지지 않게 근거를 오른쪽 고정 칸에 아이콘으로 단다 */}
                <span className="source-evidence">{shown.map(([label, loc]) => <button className="evidence-link is-icon" key={label} aria-label={label} data-tip={label} onClick={() => reveal(loc, number)}><LocateFixed size={14}/></button>)}</span></span>
              : heading ? <span className={`source-heading is-h${heading.level}`}><span className="source-level" aria-label={`제목 ${heading.level}단계`}>H{heading.level}</span>{inline(heading.text)}</span>
              : item ? <span className="source-item" style={{ ['--depth' as string]: item.depth }}>
                <span className="source-marker" aria-hidden={item.ordered || item.original ? undefined : true}>{item.ordered || item.original ? item.marker : BULLETS[item.depth % BULLETS.length]}</span>{inline(item.text)}</span>
              : quote ? <span className="source-quote">{inline(quote.text)}</span>
              : textMode === 'read' && /^\s*<!--\s*image\s*-->\s*$/.test(value) ? <span className="source-figure">그림 자리 · 그림 안 글자 없음</span>
              : value ? textMode === 'raw' ? raw(value) : kind?.role === 'code' ? mark(value) : inline(value) : ' ';
            const line = <div className={'source-line' + (table ? ` is-table is-${table.role}` : '') + (!value.trim() && !table ? ' is-blank' : '') + (lit(number) ? ' is-evidence' : '')} key={number} data-line={number}
              onClick={canPick && value.trim() && table?.role !== 'rule' ? event => pick(event, number, kind && 'text' in kind ? inlineText(kind.text) : inlineText(value), table?.cells) : undefined}><small aria-hidden="true">{number}</small><div>{body}
              {!table && shown.map(([label, loc]) => <button className="evidence-link" key={label} onClick={() => reveal(loc, number)}><LocateFixed size={14}/>{label}</button>)}</div></div>;
            const place = places.length ? <div className="source-place" key={`place-${number}`}>{places.map(([label, loc]) =>
              <button className="evidence-link" key={label} data-tip="원본에서 이 자리 보기" onClick={() => reveal(loc, number)}><LocateFixed size={13}/>{label}</button>)}</div> : null;
            return { number, table, place, line };
          }), number => kinds.get(number), inline); })()}</div>
          {!sourceStatus && !sourcePane?.locations?.length && <p className="reader-foot">원문 위치 미기록 · 원본에서 직접 확인하세요.</p>}
          {pageCount > 1 && <div className="compare-pages"><button disabled={!shownPage} onClick={() => setPage(shownPage - 1)}>이전</button><span>{shownPage+1} / {pageCount}</span><button disabled={shownPage >= pageCount-1} onClick={() => setPage(shownPage + 1)}>다음</button></div>}
        </section>
      </div>
    </div>
    {canCompare && (view === 'runs' || openedRuns) && <div hidden={view !== 'runs'} className="review-runs-view">
      {pairControls && <details className="review-options"><summary>비교할 실행 선택</summary>{pairControls}</details>}
      {pairStatus ?? <ResultReview baseline={baseline} candidate={candidate} onEvidence={({location, side, line}) => reveal(location, line, side)} />}
      <details className="review-options" onToggle={event => { if (event.currentTarget.open) setOpenedSummary(true); }}><summary>변화 지표와 정답 대조</summary>{openedSummary && !pairStatus && summary}</details>
    </div>}
  </div>;
}
