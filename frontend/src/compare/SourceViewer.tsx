import { Component, useContext, useEffect, useRef, useState } from 'react';
import type { CSSProperties, ErrorInfo, FormEvent, KeyboardEvent, PointerEvent, ReactNode } from 'react';
import { ArrowDownToLine, ArrowLeft, ArrowRight, Eye, EyeOff, ExternalLink, FileText, Highlighter, Maximize2, MoveHorizontal, RotateCcw, Shapes } from 'lucide-react';
import { getSourceImage, getSourceTextIndex, getSourceUnit } from '../api/live';
import type { CellLook, PageFind, SourceBasis, SourcePreview, SourceUnitLines, TextRun } from '../api/live';
import { sourceBasisNote } from './sourceBasis';
import { OriginalFind, type OriginalFindState } from './originalFind';
import type { FindQuery } from './textSearch';
import { Modal } from '../ui';
import type { ReviewLocation } from './ResultReview';
import { cellCoordinates, clampColumnWidth, COLUMN_MAX_PX, COLUMN_MIN_PX, columnName, fitColumnWidth } from './worksheet';
import { cellBorders, fontStack, PT_PX, Runs, SheetDrawings, spillRoom, textLook, useGridGeometry } from './sheetLook';

type OriginalProps = {
  name: string;
  label: string;
  href?: string;
  downloadName?: string;
  preview?: (expanded: boolean) => ReactNode;
  fallback?: ReactNode;
};

export function OriginalPane({ name, label, href, downloadName, preview, fallback }: OriginalProps) {
  const [expanded, setExpanded] = useState(false);
  const originalLink = href && (downloadName
    ? <a className="button-secondary" href={href} download={downloadName}><ArrowDownToLine size={15} aria-hidden="true" />원본 다운로드</a>
    : <a className="button-secondary" href={href} target="_blank" rel="noreferrer">원본 열기 <ExternalLink size={15} aria-hidden="true" /></a>);
  return <section className="panel compare-original" aria-label="원본 문서">
    <header>
      <div className="compare-original-identity">
        <div className="compare-original-label">
          <h2><FileText size={18} aria-hidden="true" />원본 문서</h2>
          <span className="compare-source-badge">{label}</span>
        </div>
        <p className="compare-source-filename" data-tip={name} data-tip-overflow>{name}</p>
      </div>
      <div className="compare-original-actions">
        {preview && <button type="button" className="button-secondary compare-enlarge" aria-haspopup="dialog" onClick={() => setExpanded(true)}><Maximize2 size={14} aria-hidden="true" />크게 보기</button>}
        {originalLink}
      </div>
    </header>
    {expanded ? <div className="compare-source-placeholder"><p>원본을 확대해 보고 있어요.</p></div>
      : preview ? <SourceErrorBoundary key={name}>{preview(false)}</SourceErrorBoundary> : <div className="compare-source-placeholder">{fallback}</div>}
    {expanded && <Modal open title="원본 문서" subtitle={name} size="xl" flush onClose={() => setExpanded(false)} extra={originalLink}>
      <div className="compare-source-expanded">{preview ? <SourceErrorBoundary key={name}>{preview(true)}</SourceErrorBoundary> : <div className="compare-source-placeholder">{fallback}</div>}</div>
    </Modal>}
  </section>;
}

export function PdfSource({ href, page, expanded, pages, onPage, pageImage, findOnPage }: {
  href: string; page: number; expanded: boolean; pages?: number; onPage?: (page: number) => void;
  /** 쪽 그림 주소와 그 쪽 안 찾기: 둘 다 있으면 텍스트 찾기 중에 쪽 그림 위에 찾은 글자를 칠한다(브라우저 PDF 뷰어는 칠할 수 없다). */
  pageImage?: (page: number) => string;
  findOnPage?: (page: number, query: FindQuery, signal: AbortSignal) => Promise<PageFind>;
}) {
  const find = useContext(OriginalFind);
  const [viewer, setViewer] = useState(false);
  const [counted, setCounted] = useState<number>();
  const canPaint = !!find && !!pageImage && !!findOnPage;
  const paint = canPaint && !viewer;
  const total = pages ?? counted;
  const pager = (!expanded || paint) && total !== undefined && total > 1 && onPage;
  return <div className="compare-pdf-source">
    {(pager || canPaint) && <div className="compare-source-pages" role="group" aria-label="원본 PDF 페이지">
      {pager && <>
        <button type="button" className="plain-icon" aria-label="이전 원본 페이지" data-tip="이전 페이지" onClick={() => onPage(page - 1)} disabled={page <= 1}><ArrowLeft size={16} aria-hidden="true" /></button>
        <span aria-live="polite">{page} / {total}쪽</span>
        <button type="button" className="plain-icon" aria-label="다음 원본 페이지" data-tip="다음 페이지" onClick={() => onPage(page + 1)} disabled={page >= total}><ArrowRight size={16} aria-hidden="true" /></button>
      </>}
      {canPaint && <button type="button" className="button-quiet pdf-view-toggle" aria-pressed={paint} onClick={() => setViewer(!viewer)}
        data-tip={paint ? '브라우저 PDF 뷰어로 봅니다(확대·선택은 되지만 찾은 글자는 칠하지 않습니다)' : '쪽 그림 위에 찾은 글자를 칠해 봅니다'}>
        <Highlighter size={14} aria-hidden="true" />찾은 글자 칠하기</button>}
    </div>}
    {paint ? <PdfPageMarks key={page} src={pageImage(page)} page={page} find={find} load={findOnPage} onPages={setCounted} />
      : <iframe key={`${href}#${page}`} title="PDF 원문" src={`${href}#page=${page}&view=FitH${expanded ? '' : '&toolbar=0'}`} />}
  </div>;
}

/** PDF 한 쪽 그림 위에 찾은 글자 상자를 칠한다. 텍스트 찾기에서 고른 자리(같은 쪽의 몇 번째)는 진하게 칠하고 그 자리로 옮긴다. */
function PdfPageMarks({ src, page, find, load, onPages }: {
  src: string; page: number; find: OriginalFindState;
  load: (page: number, query: FindQuery, signal: AbortSignal) => Promise<PageFind>; onPages: (pages: number) => void;
}) {
  const [state, setState] = useState<{ key: string; data?: PageFind; error?: string }>();
  const [image, setImage] = useState<'loading' | 'ready' | 'failed'>('loading');
  const box = useRef<HTMLDivElement>(null);
  const { query } = find;
  const key = `${query.ignoreSpaces ? 1 : 0}:${query.text}`;
  useEffect(() => {
    const controller = new AbortController();
    setState({ key });
    load(page, query, controller.signal).then(data => {
      if (controller.signal.aborted) return;
      setState({ key, data });
      onPages(data.pages);
    }).catch((reason: unknown) => {
      if (!controller.signal.aborted) setState({ key, error: reason instanceof Error ? reason.message : '이 쪽에서 찾지 못했습니다.' });
    });
    return () => controller.abort();
  }, [key, page]); // eslint-disable-line react-hooks/exhaustive-deps
  const loaded = state?.key === key ? state : undefined;
  const hits = loaded?.data?.hits ?? [];
  const current = find.page === page && find.occurrence < hits.length ? find.occurrence : -1;
  useEffect(() => {
    const scroller = box.current;
    const target = scroller?.querySelector<HTMLElement>('.pdf-find-mark.is-current') ?? scroller?.querySelector<HTMLElement>('.pdf-find-mark');
    if (!scroller || !target || image !== 'ready') return;
    const outer = scroller.getBoundingClientRect(), inner = target.getBoundingClientRect();
    scroller.scrollTop += inner.top - outer.top - outer.height / 3;
  }, [hits, current, image]);
  const status = image === 'failed' ? '쪽 그림을 불러오지 못했습니다. 위 단추로 PDF 뷰어로 보세요.'
    : loaded?.error ? loaded.error
    : !loaded?.data ? '이 쪽에서 찾는 중…'
    : hits.length ? `이 쪽에서 ${hits.length.toLocaleString('ko-KR')}곳${loaded.data.more ? '+' : ''}을 칠했습니다.`
    : '이 쪽의 글자 층에는 찾은 글자가 없습니다(스캔·그림 속 글자는 칠하지 못합니다).';
  return <div className="pdf-page-view" ref={box}>
    <p className="pdf-page-status" role="status">{status}</p>
    <div className="pdf-page-sheet">
      <img src={src} alt={`원본 ${page}쪽`} onLoad={() => setImage('ready')} onError={() => setImage('failed')} />
      {hits.map((rects, index) => rects.map(([left, top, right, bottom], part) => <span key={`${index}:${part}`} aria-hidden="true"
        className={`pdf-find-mark${index === current ? ' is-current' : ''}`}
        style={{ left: `${left * 100}%`, top: `${top * 100}%`, width: `${(right - left) * 100}%`, height: `${(bottom - top) * 100}%` }} />))}
    </div>
  </div>;
}

export type Worksheet = Extract<SourcePreview, { kind: 'sheet' }>;
const ROW_HEADER_PX = 46;
const KEY_STEP_PX = 12;
/** Excel처럼 접어 둔 숨긴 열의 폭. 값은 '숨긴 열·행 펼치기'로 본다 */
export const HIDDEN_COLUMN_PX = 14;
function sheetWidths(data: Worksheet) {
  if (!data.widths || data.widths.length !== data.columns.length) return null;
  return data.widths.map((width, index) => Math.min(COLUMN_MAX_PX, Math.max(data.hidden?.[index] ? 64 : COLUMN_MIN_PX, width)));
}

/** 병합 범위의 첫 칸 → [행 수, 열 수, 원래 범위], 범위에 덮인 칸 → 그 병합의 첫 칸 */
function mergeMap(data: Worksheet) {
  const origin = new Map<string, [number, number, string | undefined]>();
  const covered = new Map<string, string>();
  for (const [row, col, rows, cols, range] of data.merges ?? []) {
    origin.set(`${row}:${col}`, [rows, cols, range]);
    for (let r = row; r < row + rows; r += 1) for (let c = col; c < col + cols; c += 1) if (r !== row || c !== col) covered.set(`${r}:${c}`, `${row}:${col}`);
  }
  return { origin, covered };
}

/** 고른 셀의 창 안 칸. 병합에 덮인 칸이면 그 병합 칸이다(Excel도 병합 칸 전체를 고른다). */
function targetKey(data: Worksheet, covered: Map<string, string>) {
  const target = cellCoordinates(data.cell);
  const col = target ? data.columns.indexOf(columnName(target.column)) : -1;
  if (!target || col < 0) return '';
  const key = `${target.row - data.first_row}:${col}`;
  return covered.get(key) ?? key;
}

// 셀 위치를 옮기면 표가 새로 그려지므로, 사용자가 조절한 열 너비는 화면 밖에 문서·시트·열 기준으로 기억한다.
const adjustedWidths = new Map<string, number>();
const widthKey = (scope: string, sheet: string, column: string) => `${scope}\u0000${sheet}\u0000${column}`;

const VERTICAL: Record<string, string> = { top: 'top', middle: 'middle', bottom: 'bottom' };

/** Excel 칸 하나의 화면 서식: 글꼴·채우기·테두리·들여쓰기·줄 바꿈. 맞춤은 align이 따로 준다. */
function excelCell(look: CellLook | undefined, align: { textAlign?: string; verticalAlign?: string } | undefined): CSSProperties {
  const style: CSSProperties = { ...textLook(look) };
  if (look?.fill) style.background = look.fill;
  if (look?.indent) style[align?.textAlign === 'right' ? 'paddingRight' : 'paddingLeft'] = 3 + look.indent * 9;
  return style;
}

function rotated(look: CellLook | undefined): CSSProperties | undefined {
  if (!look?.rotate) return undefined;
  if (look.rotate === 255) return { writingMode: 'vertical-rl', textOrientation: 'upright' };
  return { display: 'inline-block', transform: `rotate(${look.rotate <= 90 ? -look.rotate : look.rotate - 90}deg)` };
}

export function WorksheetSource({ data, onLocation, scope = '', media }: {
  data: Worksheet; onLocation: (location: ReviewLocation) => void; scope?: string;
  /** 통합문서 안 그림 주소(셀 위 그림·칸 안 그림). 없으면 그림 자리만 표시한다 */
  media?: (part: string) => string;
}) {
  const [address, setAddress] = useState(data.cell);
  const [showHidden, setShowHidden] = useState(false);
  const [showDrawings, setShowDrawings] = useState(true);
  const [, redraw] = useState(0);
  const drag = useRef<{ index: number; x: number; width: number } | null>(null);
  const tableRef = useRef<HTMLTableElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const excel = Array.isArray(data.styles);
  const drawings = data.drawings ?? [];
  const geometry = useGridGeometry(tableRef, excel && showDrawings && drawings.length > 0);
  function goToCell(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = event.currentTarget.elements.namedItem('cell') as HTMLInputElement;
    const cell = address.trim().toUpperCase();
    if (!cellCoordinates(cell)) {
      input.setCustomValidity('시트 범위의 셀 주소를 입력하세요. 예 A1, B12');
      input.reportValidity();
      return;
    }
    onLocation({ page: null, sheet: data.sheet, cell });
  }
  const cut = new Map((data.cut ?? []).map(([row, col, total]) => [`${row}:${col}`, total]));
  const fit = (index: number) => fitColumnWidth(data.rows.map(row => row[index] ?? ''), data.columns[index]);
  const keys = data.columns.map(column => widthKey(scope, data.sheet, column));
  const adjusted = keys.some(key => adjustedWidths.has(key));
  const original = sheetWidths(data);
  const base = original ?? (adjusted ? data.columns.map((_, index) => fit(index)) : null);
  const widths = base && base.map((width, index) => adjustedWidths.get(keys[index]) ?? width);
  const setWidth = (index: number, width: number) => { adjustedWidths.set(keys[index], clampColumnWidth(width)); redraw(value => value + 1); };
  const fitAll = () => { data.columns.forEach((_, index) => adjustedWidths.set(keys[index], fit(index))); redraw(value => value + 1); };
  const restore = () => { keys.forEach(key => adjustedWidths.delete(key)); redraw(value => value + 1); };
  const current = (index: number) => widths?.[index] ?? fit(index);
  const hiddenCols = data.columns.map((_, index) => Boolean(data.hidden?.[index]));
  const hiddenRows = data.rows.map((_, index) => Boolean(data.hidden_rows?.[index]));
  const hiddenCount = hiddenCols.filter(Boolean).length + hiddenRows.filter(Boolean).length;
  const folded = (index: number) => hiddenCols[index] && !showHidden;
  const shown = widths && widths.map((width, index) => folded(index) ? HIDDEN_COLUMN_PX : width);
  const { origin: mergeOrigin, covered } = mergeMap(data);
  const selected = targetKey(data, covered);
  const formulas = new Map((data.formulas ?? []).map(([row, col, formula, uncached]) => [`${row}:${col}`, { formula, uncached }]));
  const aligned = new Map((data.align ?? []).map(([row, col, textAlign, verticalAlign]) => [`${row}:${col}`, { textAlign: textAlign ?? undefined, verticalAlign: verticalAlign ?? undefined }]));
  const looks = new Map((data.cell_styles ?? []).map(([row, col, index]) => [`${row}:${col}`, data.styles?.[index]]));
  const lookAt = (row: number, col: number) => { const key = `${row}:${col}`; return looks.get(covered.get(key) ?? key); };
  const rich = new Map<string, TextRun[]>((data.rich ?? []).map(([row, col, runs]) => [`${row}:${col}`, runs]));
  const cellPictures = new Map((data.pictures ?? []).map(([row, col, part, drawable]) => [`${row}:${col}`, { part, drawable }]));
  const notes = new Map((data.notes ?? []).map(([row, col, text]) => [`${row}:${col}`, text]));
  const [selectedRow, selectedCol] = selected ? selected.split(':').map(Number) : [-1, -1];
  const selectedAddress = selected ? `${data.columns[selectedCol]}${data.first_row + selectedRow}` : '';
  const excelWidths = data.columns.map((_, index) => hiddenCols[index] ? 0 : data.widths?.[index] ?? NaN).map(width => Number.isNaN(width) ? undefined : width);
  const excelHeights = data.rows.map((_, index) => hiddenRows[index] ? 0 : data.heights?.[index] ?? NaN).map(height => Number.isNaN(height) ? undefined : height);
  const blocked = (row: number) => (col: number) => covered.has(`${row}:${col}`) || mergeOrigin.has(`${row}:${col}`) || cellPictures.has(`${row}:${col}`);

  useEffect(() => {
    const scroller = scrollRef.current, cell = scroller?.querySelector<HTMLElement>('td.is-cell');
    if (!scroller || !cell) return;
    const top = cell.offsetTop, left = cell.offsetLeft;
    if (top + cell.offsetHeight > scroller.scrollTop + scroller.clientHeight || top < scroller.scrollTop) scroller.scrollTop = Math.max(0, top - scroller.clientHeight / 3);
    if (left + cell.offsetWidth > scroller.scrollLeft + scroller.clientWidth || left < scroller.scrollLeft) scroller.scrollLeft = Math.max(0, left - scroller.clientWidth / 3);
  }, [data]);

  function onGripKey(event: KeyboardEvent<HTMLElement>, index: number) {
    const step = event.shiftKey ? KEY_STEP_PX * 4 : KEY_STEP_PX;
    if (event.key === 'ArrowLeft') setWidth(index, current(index) - step);
    else if (event.key === 'ArrowRight') setWidth(index, current(index) + step);
    else if (event.key === 'Enter' || event.key === ' ') setWidth(index, fit(index));
    else if (event.key === 'Escape' || event.key === 'Delete') { adjustedWidths.delete(keys[index]); redraw(value => value + 1); }
    else return;
    event.preventDefault();
  }
  function onGripDown(event: PointerEvent<HTMLElement>, index: number) {
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    drag.current = { index, x: event.clientX, width: current(index) };
  }
  function onGripMove(event: PointerEvent<HTMLElement>) {
    if (drag.current) setWidth(drag.current.index, drag.current.width + event.clientX - drag.current.x);
  }

  const gridlines = data.gridlines !== false;
  const size: [number, number] = [data.rows.length, data.columns.length];
  const sheetFont: CSSProperties | undefined = excel && data.font
    ? { fontFamily: fontStack(data.font.name), fontSize: `${Math.round(data.font.size * PT_PX * 100) / 100}px` } : undefined;
  const tableWidth = shown ? ROW_HEADER_PX + shown.reduce((sum, width) => sum + width, 0) : undefined;

  function excelContent(value: string, row: string[], index: number, col: number, look: CellLook | undefined,
    align: { textAlign?: string; verticalAlign?: string } | undefined, wrap: boolean, merged: boolean): [ReactNode, boolean] {
    const key = `${index}:${col}`;
    const picture = cellPictures.get(key);
    if (picture) {
      return [picture.drawable && media ? <img className="xl-cell-picture" src={media(picture.part)} alt="칸 안 그림" draggable={false} /> : value, false];
    }
    const runs = rich.get(key);
    const inner = runs ? <Runs runs={runs} /> : value;
    const turn = rotated(look);
    const room = !wrap && !turn && !merged && value && shown ? spillRoom(row, col, shown, blocked(index), align?.textAlign) : null;
    if (room) {
      const horizontal = align?.textAlign === 'right' ? 'right' : align?.textAlign === 'center' ? 'center' : 'left';
      const vertical = align?.verticalAlign === 'top' ? 'top' : align?.verticalAlign === 'middle' ? 'middle' : 'bottom';
      const inset = horizontal === 'left' ? { left: 3 + (look?.indent ?? 0) * 9 } : horizontal === 'right' ? { right: 3 + (look?.indent ?? 0) * 9 } : {};
      // 글자 장식(밑줄·취소선)은 칸 밖으로 뺀(절대 위치) 글에 이어지지 않는다.
      const { textDecorationLine, textDecorationStyle } = textLook(look);
      return [<span className={`xl-spill is-${horizontal} is-${vertical}`} style={{ maxWidth: room.total - 4, ...inset, textDecorationLine, textDecorationStyle }}>{inner}</span>, true];
    }
    return [turn ? <span style={turn}>{inner}</span> : inner, false];
  }

  return <div className={`compare-sheet-preview${excel ? ' is-excel' : ''}`}>
    <div className="compare-sheet-selector">
      <label className="compare-sheet-select">시트 <select value={data.sheet} onChange={event => onLocation({ page: null, sheet: event.target.value, cell: 'A1' })}>
        {data.sheets.map(name => <option key={name} value={name}>{name}{data.hidden_sheets?.[name] ? (data.hidden_sheets[name] === 'veryHidden' ? ' (매우 숨김 시트)' : ' (숨긴 시트)') : ''}</option>)}
      </select></label>
      <div className="compare-sheet-widths" role="group" aria-label="열 너비">
        <button type="button" className="button-quiet" onClick={fitAll} data-tip="보이는 열마다 내용 길이에 맞춥니다. 헤더 오른쪽 끝을 끌거나 방향키로 한 열씩 조절할 수도 있어요.">
          <MoveHorizontal size={14} aria-hidden="true" />내용에 맞춤</button>
        {adjusted && <button type="button" className="button-quiet" onClick={restore}><RotateCcw size={14} aria-hidden="true" />원본 너비로</button>}
        {hiddenCount > 0 && <button type="button" className="button-quiet" aria-pressed={showHidden} onClick={() => setShowHidden(value => !value)}
          data-tip="Excel에서 숨긴 열·행(필터·그룹 접기 포함)입니다. 접어 두면 Excel 화면처럼, 펼치면 숨긴 칸의 값을 빗금 위에 보여 줍니다.">
          {showHidden ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
          {showHidden ? '숨긴 열·행 접기' : `숨긴 열·행 ${hiddenCount}개 펼치기`}</button>}
        {drawings.length > 0 && <button type="button" className="button-quiet" aria-pressed={showDrawings} onClick={() => setShowDrawings(value => !value)}
          data-tip="셀 위에 떠 있는 글상자·도형·그림·선·차트 자리·양식 컨트롤을 원본 자리에 그렸습니다. 감추면 그 아래 칸 값을 볼 수 있어요. 차트는 자리와 제목만 보입니다.">
          <Shapes size={14} aria-hidden="true" />{showDrawings ? '셀 위 개체 감추기' : `셀 위 개체 ${drawings.length}개 보이기`}</button>}
      </div>
      <form className="compare-cell-control" onSubmit={goToCell}>
        <input aria-label="원본 셀 주소" name="cell" value={address} autoComplete="off" maxLength={10}
          onChange={event => { event.target.setCustomValidity(''); setAddress(event.target.value); }} />
        <button type="submit" className="button-secondary">이동</button>
      </form>
    </div>
    {data.hidden_sheets?.[data.sheet] && <p className="compare-sheet-hidden-note" role="note">이 시트는 Excel에서 {data.hidden_sheets[data.sheet] === 'veryHidden' ? '매우 숨김(시트 목록에도 안 보임)' : '숨긴'} 시트입니다. 파싱 결과에는 들어가지 않습니다.</p>}
    <div className="compare-sheet-scroll" role="region" aria-label="시트 원본 셀 값" tabIndex={0} ref={scrollRef}>
      <div className="xl-canvas" style={tableWidth ? { width: tableWidth } : undefined}>
      <table ref={tableRef} className={shown ? 'is-sized' : undefined} style={shown || sheetFont ? { width: tableWidth, ...sheetFont } : undefined}>
      {shown && <colgroup><col style={{ width: ROW_HEADER_PX }} />{shown.map((width, index) => <col key={data.columns[index]} style={{ width }} />)}</colgroup>}
      <thead><tr><td />{data.columns.map((column, index) => <th key={column} scope="col"
        className={hiddenCols[index] ? (folded(index) ? 'is-hidden is-folded' : 'is-hidden') : undefined}
        aria-label={`${column}${hiddenCols[index] ? '숨김' : ''}`} data-tip={folded(index) ? `${column}열은 Excel에서 숨긴 열입니다` : undefined}>
        {folded(index) ? null : <>{column}{hiddenCols[index] && <small>숨김</small>}</>}
        {!folded(index) && <span className="compare-col-grip" role="separator" aria-orientation="vertical" tabIndex={0} aria-label={`${column}열 너비 조절`}
          aria-valuemin={COLUMN_MIN_PX} aria-valuemax={COLUMN_MAX_PX} aria-valuenow={current(index)}
          data-tip="끌어서 열 너비 조절 · 방향키 ←→ · Enter 내용에 맞춤 · Esc 원본 너비"
          onPointerDown={event => onGripDown(event, index)} onPointerMove={onGripMove}
          onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}
          onDoubleClick={() => setWidth(index, fit(index))} onKeyDown={event => onGripKey(event, index)} />}
      </th>)}</tr></thead>
      <tbody>{data.rows.map((row, index) => {
        const rowFolded = hiddenRows[index] && !showHidden;
        const height = excel && !rowFolded ? data.heights?.[index] : undefined;
        return <tr key={data.first_row + index} className={hiddenRows[index] ? (rowFolded ? 'is-hidden-row is-folded' : 'is-hidden-row') : undefined}
          style={height ? { height } : undefined}>
          <th scope="row" aria-label={`${data.first_row + index}${hiddenRows[index] ? '숨김' : ''}`}
            data-tip={rowFolded ? `${data.first_row + index}행은 Excel에서 숨긴 행입니다` : undefined}>
            {rowFolded ? null : <>{data.first_row + index}{hiddenRows[index] && <small>숨김</small>}</>}</th>
        {row.map((value, col) => {
          const key = `${index}:${col}`;
          if (covered.has(key)) return null;
          const span = mergeOrigin.get(key);
          const total = cut.get(key);
          const formula = formulas.get(key);
          const note = notes.get(key);
          const hide = rowFolded || folded(col);
          const align = aligned.get(key);
          const look = excel ? looks.get(key) : undefined;
          const wrap = !!look?.wrap || total !== undefined;
          const [content, spill] = excel && !hide ? excelContent(value, row, index, col, look, align, wrap, !!span) : [hide ? null : value, false];
          const classes = [key === selected ? 'is-cell' : '', span ? 'is-merged' : '',
            hiddenCols[col] || hiddenRows[index] ? 'is-hidden-cell' : '', formula ? 'has-formula' : '',
            excel && wrap ? 'is-wrap' : '', spill ? 'is-spill' : '', note ? 'has-note' : ''].filter(Boolean).join(' ');
          const style = excel ? { verticalAlign: 'bottom', ...align, ...excelCell(look, align),
            ...cellBorders(index, col, [span?.[0] ?? 1, span?.[1] ?? 1], lookAt, size, gridlines) } as CSSProperties : align;
          const tip = [span && (span[2] ? `병합 ${span[2]}` : `병합 ${span[0]}×${span[1]}칸`), formula && `수식 ${formula.formula}${formula.uncached ? ' · 저장된 계산값 없음(Excel에서 열면 계산됨)' : ''}`,
            note && `메모: ${note}`].filter(Boolean).join(' · ');
          return <td key={data.columns[col]} className={classes || undefined} rowSpan={span?.[0]} colSpan={span?.[1]} style={style}
            data-tip={tip || undefined} aria-description={formula ? `수식 ${formula.formula}` : note ? `메모 ${note}` : undefined}>{content}
            {!hide && total !== undefined && <span className="compare-sheet-cut">… 원본 칸 {total.toLocaleString()}자 중 앞 {value.length.toLocaleString()}자만 보입니다(Excel 한 칸 한도 초과)</span>}</td>;
        })}
      </tr>; })}</tbody>
      </table>
      {excel && showDrawings && geometry && drawings.length > 0 && <SheetDrawings drawings={drawings} geometry={geometry} media={media}
        widths={data.columns.map((_, index) => excelWidths[index] ?? geometry.cols[index]?.[1] ?? 0)}
        heights={data.rows.map((_, index) => excelHeights[index] ?? geometry.rows[index]?.[1] ?? 0)}
        linked={at => at === selectedAddress} />}
      </div></div>
  </div>;
}

export function TextSource({ text, truncated }: { text: string; truncated: boolean }) {
  return <div className="compare-paper"><pre>{text || '빈 원본 파일입니다.'}</pre>{truncated && <p>원본의 처음 60,000자</p>}</div>;
}

/** 원본 그리기가 렌더 중 오류를 내도 검수 화면 전체가 멈추지 않게 그 칸만 안내로 바꾼다. */
export class SourceErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error('[원본 보기] 그리기 실패', error, info.componentStack); }
  render() {
    if (!this.state.failed) return this.props.children;
    return <div className="compare-source-placeholder" role="alert">
      <strong>이 원본을 화면에 그리지 못했어요</strong>
      <p>파일의 일부 구조를 이 화면이 처리하지 못했습니다. 원본 다운로드로 확인하고, 이 파일을 알려 주시면 고치겠습니다.</p>
      <button type="button" className="button-secondary" onClick={() => this.setState({ failed: false })}>다시 그리기</button>
    </div>;
  }
}

const UNIT_KIND: Record<string, string> = { hidden: '숨김', scan: '글자 층 없음', garbled: '글자 깨짐', empty: '빈 단위', hidden_text: '숨은 글자 층', chart: '차트', alternative: '결과에 없는 HTML 본문' };
const TEXT_VIEW_LINES = 3000;

/** 화면에 그리지 못하는 형식(메일·HTML 등)의 원본 보기: 서버가 파서와 별개로 읽은 원본 글자를 단위별로 보인다.
 * run: 대조하는 실행. 그 실행을 만든 파싱 설정(예: 메일 본문 텍스트·HTML)으로 읽는다. */
export function SourceTextView({ id, run }: { id: string; run?: string }) {
  const [state, setState] = useState<{ units: SourceUnitLines[]; method: string; notes: string[]; cut: boolean; basis?: SourceBasis; error?: string; done: boolean }>(
    { units: [], method: '', notes: [], cut: false, done: false });
  useEffect(() => {
    const controller = new AbortController();
    setState({ units: [], method: '', notes: [], cut: false, done: false });
    (async () => {
      const index = await getSourceTextIndex(id, controller.signal, run);
      const units: SourceUnitLines[] = [];
      let lines = 0;
      for (const info of index.units) {
        if (lines >= TEXT_VIEW_LINES) break;
        const unit = await getSourceUnit(id, info.key, controller.signal, run);
        units.push({ ...unit, lines: unit.lines.slice(0, TEXT_VIEW_LINES - lines) });
        lines += unit.lines.length;
        if (!controller.signal.aborted) setState({ units: [...units], method: index.method, notes: index.notes, cut: index.truncated, basis: index.basis, done: false });
      }
      if (!controller.signal.aborted) setState({ units, method: index.method, notes: index.notes, cut: index.truncated || lines > TEXT_VIEW_LINES, basis: index.basis, done: true });
    })().catch(reason => {
      if (!controller.signal.aborted) setState(previous => ({ ...previous, done: true, error: reason instanceof Error ? reason.message : '원본 글자를 읽지 못했어요.' }));
    });
    return () => controller.abort();
  }, [id, run]);
  const basis = sourceBasisNote(state.basis);
  return <div className="compare-paper source-text-view" aria-label="원본 글자">
    <p className="source-text-note">원본 글자 · {state.method || '파서와 별개로 읽음'}{basis && ` · ${basis}`} · 서식·배치는 보이지 않습니다. 정확한 모양은 원본 다운로드로 확인하세요.</p>
    {state.error && <p role="alert">{state.error}</p>}
    {!state.done && !state.units.length && !state.error && <p role="status">원본 글자를 읽는 중…</p>}
    {state.units.map(unit => <section key={unit.key} className={`source-text-unit is-${unit.kind}`} aria-label={unit.label}>
      <h3>{unit.label}{UNIT_KIND[unit.kind] && <small>{UNIT_KIND[unit.kind]}</small>}</h3>
      {unit.note && <p className="source-text-unit-note">{unit.note}</p>}
      {unit.lines.length ? <pre>{unit.lines.map(line => line.text).join('\n')}</pre> : <p className="source-text-unit-note">글자 없음</p>}
    </section>)}
    {state.cut && state.done && <p className="source-text-note">앞부분만 보입니다(원본이 길어 일부만 읽었거나 화면 한도 {TEXT_VIEW_LINES.toLocaleString('ko-KR')}줄).</p>}
    {state.notes.map(note => <p key={note} className="source-text-note">{note}</p>)}
  </div>;
}

// '크게 보기'는 미리보기를 내리고 팝업에 새로 그린다: 보던 프레임은 화면 밖에 문서별로 기억한다.
const shownFrames = new Map<string, number>();

/** 그림 원본을 서버가 PNG로 그린 프레임으로 보인다(TIFF 등 브라우저가 못 그리는 형식, 여러 쪽 그림). */
export function ImageFrames({ id, name }: { id: string; name: string }) {
  const [frame, setFrameState] = useState(() => shownFrames.get(id) ?? 1);
  const setFrame = (next: (value: number) => number) => setFrameState(value => { const moved = next(value); shownFrames.set(id, moved); return moved; });
  const [state, setState] = useState<{ url?: string; frames: number; error?: string }>({ frames: 1 });
  useEffect(() => {
    const controller = new AbortController();
    let url: string | undefined;
    getSourceImage(id, frame, controller.signal).then(({ blob, frames }) => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      setState({ url, frames });
    }).catch(reason => { if (!controller.signal.aborted) setState(previous => ({ ...previous, url: undefined, error: reason instanceof Error ? reason.message : '그림을 그리지 못했어요.' })); });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [id, frame]);
  return <div className="compare-image-source">
    {state.frames > 1 && <div className="compare-source-pages" role="group" aria-label="그림 프레임">
      <button type="button" className="plain-icon" aria-label="이전 프레임" onClick={() => setFrame(value => value - 1)} disabled={frame <= 1}><ArrowLeft size={16} aria-hidden="true" /></button>
      <span aria-live="polite">{frame} / {state.frames}프레임</span>
      <button type="button" className="plain-icon" aria-label="다음 프레임" onClick={() => setFrame(value => value + 1)} disabled={frame >= state.frames}><ArrowRight size={16} aria-hidden="true" /></button>
    </div>}
    {state.error ? <p role="alert">{state.error}</p> : state.url ? <img src={state.url} alt={`${name} ${frame}프레임`} /> : <p role="status">그림을 그리는 중…</p>}
  </div>;
}

