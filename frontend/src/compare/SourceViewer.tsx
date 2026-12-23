import { Component, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, ErrorInfo, FormEvent, KeyboardEvent, PointerEvent, ReactNode } from 'react';
import { ArrowDown, ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUp, Eye, EyeOff, ExternalLink, FileText, Highlighter, Maximize2, MoveHorizontal, RotateCcw, Shapes, ZoomIn, ZoomOut } from 'lucide-react';
import { getSourceImage, getSourceTextIndex, getSourceUnit } from '../api/live';
import type { CellLook, PageFind, SheetAlign, SourceBasis, SourcePreview, SourceUnitLines, TextRun } from '../api/live';
import { sourceBasisNote } from './sourceBasis';
import { OriginalFind } from './originalFind';
import type { FindQuery } from './textSearch';
import { LoadBar, Modal } from '../ui';
import type { PageMark, ReviewLocation } from './ResultReview';
import { cellCoordinates, clampColumnWidth, COLUMN_MAX_PX, COLUMN_MIN_PX, columnName, fitColumnWidth } from './worksheet';
import { cellBorders, fontStack, PT_PX, Runs, SheetDrawings, spillRoom, textLook, useGridGeometry } from './sheetLook';
import { canvasFont, DistributedText, FillText, fitNumber, repeatToFill, shrunkSize } from './cellText';
import { cellBackground, DataBarMark, FilterButton, IconMark } from './sheetMarks';
import { ChartView } from './chartView';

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

const PDF_VIEW_KEY = 'docops.review.pdf';
function readPdfView() {
  try { return localStorage.getItem(PDF_VIEW_KEY) === 'image'; } catch { return false; }
}
const ZOOMS = [100, 150, 200, 300];

export function PdfSource({ href, page, expanded, pages, pageCount, onPage, pageImage, findOnPage, mark, locate }: {
  href: string; page: number; expanded: boolean; pages?: number; onPage?: (page: number) => void;
  /** 쪽 그림 보기에서만 쓰는 전체 쪽 수(브라우저 PDF 뷰어는 제 스크롤로 넘긴다) */
  pageCount?: number;
  /** 쪽 그림 주소와 그 쪽 안 찾기: 둘 다 있으면 텍스트 찾기 중에 쪽 그림 위에 찾은 글자를 칠한다(브라우저 PDF 뷰어는 칠할 수 없다). */
  pageImage?: (page: number) => string;
  findOnPage?: (page: number, query: FindQuery, signal: AbortSignal) => Promise<PageFind>;
  /** 고른 결과 칸·의심점의 자리. 있으면 쪽 그림 위에 표시하고, 뒤로도 쪽 그림 보기를 이어 간다. */
  mark?: PageMark;
  locate?: (page: number, mark: PageMark, signal: AbortSignal) => Promise<PageFind>;
}) {
  const find = useContext(OriginalFind);
  const [chosen, setChosen] = useState<'image' | 'viewer' | null>(() => readPdfView() ? 'image' : null);
  const [findInViewer, setFindInViewer] = useState(false);
  const [marked, setMarked] = useState(false);
  const [counted, setCounted] = useState<number>();
  const [zoom, setZoom] = useState(ZOOMS[0]);
  useEffect(() => { if (mark) setMarked(true); }, [mark]);
  const finding = !!find && !!findOnPage;
  const paint = !!pageImage && (finding ? !findInViewer : chosen ? chosen === 'image' : !!mark || marked);
  const total = pages ?? (paint ? pageCount ?? counted : undefined);
  const pager = (!expanded || paint) && total !== undefined && total > 1 && onPage;
  function choose() {
    if (finding) { setFindInViewer(paint); return; }      // 찾기를 닫으면 고르던 보기로 돌아간다
    const next = paint ? 'viewer' : 'image';
    setChosen(next);
    try { if (next === 'image') localStorage.setItem(PDF_VIEW_KEY, next); else localStorage.removeItem(PDF_VIEW_KEY); } catch { /* 기억하지 못해도 동작은 같다 */ }
  }
  const request = useMemo<MarkRequest | undefined>(() => finding && find
    ? { key: `find:${find.query.ignoreSpaces ? 1 : 0}:${find.query.text}`, load: signal => findOnPage!(page, find.query, signal), current: find.page === page ? find.occurrence : -1, kind: 'find' }
    : mark && locate ? { key: 'mark:' + JSON.stringify(mark), load: signal => locate(page, mark, signal), current: 0, kind: mark.box ? 'area' : 'mark' } : undefined,
  [finding, find, findOnPage, locate, mark, page]);
  return <div className="compare-pdf-source">
    {(pager || pageImage) && <div className="compare-source-pages" role="group" aria-label="원본 PDF 페이지">
      {pager && <>
        <button type="button" className="plain-icon" aria-label="이전 원본 페이지" data-tip="이전 페이지" onClick={() => onPage(page - 1)} disabled={page <= 1}><ArrowLeft size={16} aria-hidden="true" /></button>
        <span aria-live="polite">{page} / {total}쪽</span>
        <button type="button" className="plain-icon" aria-label="다음 원본 페이지" data-tip="다음 페이지" onClick={() => onPage(page + 1)} disabled={page >= total}><ArrowRight size={16} aria-hidden="true" /></button>
      </>}
      {paint && <>
        <button type="button" className="plain-icon" aria-label="원본 작게" data-tip="작게" onClick={() => setZoom(ZOOMS[ZOOMS.indexOf(zoom) - 1])} disabled={zoom === ZOOMS[0]}><ZoomOut size={16} aria-hidden="true" /></button>
        <span>{zoom}%</span>
        <button type="button" className="plain-icon" aria-label="원본 크게" data-tip="크게" onClick={() => setZoom(ZOOMS[ZOOMS.indexOf(zoom) + 1])} disabled={zoom === ZOOMS[ZOOMS.length - 1]}><ZoomIn size={16} aria-hidden="true" /></button>
      </>}
      {pageImage && <button type="button" className="button-quiet pdf-view-toggle" aria-pressed={paint} onClick={choose}
        data-tip={paint ? '브라우저 PDF 뷰어로 봅니다(글자 선택은 되지만 고른 자리는 표시하지 않습니다)' : '쪽 그림으로 봅니다. 고른 결과 칸·의심점·찾은 글자의 자리를 표시하고, 쪽을 넘기면 결과도 따라옵니다'}>
        <Highlighter size={14} aria-hidden="true" />{finding ? '찾은 글자 칠하기' : '자리 표시'}</button>}
    </div>}
    {paint ? <PdfPageMarks key={page} src={pageImage(page)} page={page} request={request} zoom={zoom} onPages={setCounted} />
      : <iframe key={`${href}#${page}`} title="PDF 원문" src={`${href}#page=${page}&view=FitH${expanded ? '' : '&toolbar=0'}`} />}
  </div>;
}

type MarkRequest = { key: string; load: (signal: AbortSignal) => Promise<PageFind>; current: number; kind: 'find' | 'mark' | 'area' };

/** PDF 한 쪽 그림 위에 찾은 글자나 고른 자리의 상자를 칠한다. 고른 자리(텍스트 찾기는 같은 쪽의 몇 번째)는 진하게 칠하고 그 자리로 옮긴다. */
function PdfPageMarks({ src, page, request, zoom, onPages }: {
  src: string; page: number; request?: MarkRequest; zoom: number; onPages: (pages: number) => void;
}) {
  const [state, setState] = useState<{ key: string; data?: PageFind; error?: string }>();
  const [image, setImage] = useState<'loading' | 'ready' | 'failed'>('loading');
  const box = useRef<HTMLDivElement>(null);
  const key = request?.key;
  useEffect(() => {
    if (!request || !key) return;
    const controller = new AbortController();
    setState({ key });
    request.load(controller.signal).then(data => {
      if (controller.signal.aborted) return;
      setState({ key, data });
      onPages(data.pages);
    }).catch((reason: unknown) => {
      if (!controller.signal.aborted) setState({ key, error: reason instanceof Error ? reason.message : '이 쪽에서 찾지 못했습니다.' });
    });
    return () => controller.abort();
  }, [key, page]);
  const loaded = key && state?.key === key ? state : undefined;
  const hits = loaded?.data?.hits ?? [];
  const current = request && request.current < hits.length ? request.current : -1;
  useEffect(() => {
    const scroller = box.current;
    const target = scroller?.querySelector<HTMLElement>('.pdf-find-mark.is-current') ?? scroller?.querySelector<HTMLElement>('.pdf-find-mark');
    if (!scroller || !target || image !== 'ready') return;
    const outer = scroller.getBoundingClientRect(), inner = target.getBoundingClientRect();
    if (inner.top < outer.top || inner.bottom > outer.bottom) scroller.scrollTop += inner.top - outer.top - outer.height / 3;
    if (inner.left < outer.left || inner.right > outer.right) scroller.scrollLeft += inner.left - outer.left - outer.width / 3;
  }, [hits, current, image, zoom]);
  const status = image === 'failed' ? '쪽 그림을 불러오지 못했습니다. 위 단추로 PDF 뷰어로 보세요.'
    : !request ? ''
    : loaded?.error ? loaded.error
    : !loaded?.data ? '이 쪽에서 찾는 중…'
    : request.kind === 'area' ? '의심점이 가리키는 표를 표시했습니다.'
    : request.kind === 'mark' ? hits.length ? '고른 글의 자리를 표시했습니다.' : '이 쪽의 글자 층에서 고른 글을 찾지 못했습니다(스캔·그림 속 글자이거나 원본과 다르게 읽은 글).'
    : hits.length ? `이 쪽에서 ${hits.length.toLocaleString('ko-KR')}곳${loaded.data.more ? '+' : ''}을 칠했습니다.`
    : '이 쪽의 글자 층에는 찾은 글자가 없습니다(스캔·그림 속 글자는 칠하지 못합니다).';
  return <div className="pdf-page-view" ref={box}>
    {status && <p className="pdf-page-status" role="status">{status}</p>}
    <div className={'pdf-page-sheet' + (zoom > 100 ? ' is-zoomed' : '')} style={zoom > 100 ? { width: `${zoom}%` } : undefined}>
      <img src={src} alt={`원본 ${page}쪽`} onLoad={() => setImage('ready')} onError={() => setImage('failed')} />
      {hits.map((rects, index) => rects.map(([left, top, right, bottom], part) => <span key={`${index}:${part}`} aria-hidden="true"
        className={`pdf-find-mark${index === current ? ' is-current' : ''}${request?.kind === 'area' ? ' is-area' : ''}`}
        style={{ left: `${left * 100}%`, top: `${top * 100}%`, width: `${(right - left) * 100}%`, height: `${(bottom - top) * 100}%` }} />))}
    </div>
  </div>;
}

export type Worksheet = Extract<SourcePreview, { kind: 'sheet' }>;
const ROW_HEADER_PX = 46;
const KEY_STEP_PX = 12;
export const HIDDEN_COLUMN_PX = 14;

type HiddenRun = {start: number; count: number; label: string};
function hiddenRuns(hidden: boolean[], name: (index: number) => string, unit: '열' | '행') {
  const runs = new Array<HiddenRun | undefined>(hidden.length);
  for (let start = 0; start < hidden.length;) {
    if (!hidden[start]) { start++; continue; }
    let end = start + 1;
    while (hidden[end]) end++;
    const range = name(start) + (end > start + 1 ? '~' + name(end - 1) : '');
    runs.fill({start, count:end-start, label:range+unit}, start, end);
    start = end;
  }
  return runs;
}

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

/** Excel 가로 맞춤 → CSS. 선택 영역의 가운데·균등 분할·채우기는 칸 글을 따로 그린다 */
const CSS_ALIGN: Record<SheetAlign, 'center' | 'right' | 'justify' | 'left'> = { center: 'center', right: 'right', justify: 'justify', centerContinuous: 'center', distributed: 'center', fill: 'left' };
/** 칸 안 글이 쓸 수 있는 폭: 열 폭 − 좌우 여백(3px씩) − 오른쪽 테두리 */
const CELL_INSET_PX = 7;
/** 넘쳐 그리는(절대 위치) 글 대신 행 높이를 글꼴 크기만큼 잡는다: Excel은 고정하지 않은 행을 큰 글꼴에 맞춰 늘린다 */
const STRUT = <span aria-hidden="true">{'\u200b'}</span>;

/** Excel 칸 하나의 화면 서식: 글꼴·채우기·테두리·들여쓰기·줄 바꿈. 맞춤은 align이 따로 준다. */
function excelCell(look: CellLook | undefined, align: { textAlign?: string; verticalAlign?: string } | undefined): CSSProperties {
  const style: CSSProperties = { ...textLook(look) };
  Object.assign(style, cellBackground(look));
  if (look?.indent) style[align?.textAlign === 'right' ? 'paddingRight' : 'paddingLeft'] = 3 + look.indent * 9;
  return style;
}

function rotated(look: CellLook | undefined): CSSProperties | undefined {
  if (!look?.rotate) return undefined;
  if (look.rotate === 255) return { writingMode: 'vertical-rl', textOrientation: 'upright' };
  return { display: 'inline-block', transform: `rotate(${look.rotate <= 90 ? -look.rotate : look.rotate - 90}deg)` };
}

export function WorksheetSource({ data, onLocation, onPick, scope = '', media, spotlight }: {
  spotlight?: string;
  data: Worksheet; onLocation: (location: ReviewLocation) => void; scope?: string;
  /** 칸을 눌렀을 때(시트 창은 그대로 두고 누른 칸만 표시한다) */
  onPick?: (location: ReviewLocation) => void;
  /** 통합문서 안 그림 주소(셀 위 그림·칸 안 그림). 없으면 그림 자리만 표시한다 */
  media?: (part: string) => string;
}) {
  const [address, setAddress] = useState(data.cell);
  const [opened, setOpened] = useState<string[]>([]);
  const [showDrawings, setShowDrawings] = useState(true);
  const [, redraw] = useState(0);
  const [picked, setPicked] = useState('');
  const drag = useRef<{ index: number; x: number; width: number } | null>(null);
  const tableRef = useRef<HTMLTableElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const excel = Array.isArray(data.styles);
  const drawings = data.drawings ?? [];
  const geometry = useGridGeometry(tableRef, excel && showDrawings && drawings.length > 0);
  useLayoutEffect(() => {
    for (const clip of tableRef.current?.querySelectorAll<HTMLElement>('.xl-clip') ?? []) {
      const cut = clip.scrollHeight > clip.clientHeight + 1;
      clip.toggleAttribute('data-clipped', cut);
      const cell = clip.closest<HTMLElement>('td')?.dataset.tip;
      if (cut) clip.dataset.tip = ['행 높이가 고정되어 Excel에서도 이 칸의 글이 일부만 보입니다', cell].filter(Boolean).join(' · ');
      else delete clip.dataset.tip;
    }
  });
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
  const base = original ?? (adjusted || data.hidden?.some(Boolean) ? data.columns.map((_, index) => fit(index)) : null);
  const widths = base && base.map((width, index) => adjustedWidths.get(keys[index]) ?? width);
  const setWidth = (index: number, width: number) => { adjustedWidths.set(keys[index], clampColumnWidth(width)); redraw(value => value + 1); };
  const fitAll = () => { data.columns.forEach((_, index) => adjustedWidths.set(keys[index], fit(index))); redraw(value => value + 1); };
  const restore = () => { keys.forEach(key => adjustedWidths.delete(key)); redraw(value => value + 1); };
  const current = (index: number) => widths?.[index] ?? fit(index);
  const hiddenCols = data.columns.map((_, index) => Boolean(data.hidden?.[index]));
  const hiddenRows = data.rows.map((_, index) => Boolean(data.hidden_rows?.[index]));
  const colRuns = hiddenRuns(hiddenCols, i => data.columns[i], '열');
  const rowRuns = hiddenRuns(hiddenRows, i => String(data.first_row+i), '행');
  const runs = [...new Set([...colRuns, ...rowRuns].filter((run): run is HiddenRun => !!run))];
  const open = new Set(opened);
  const hiddenCount = runs.reduce((n, run) => n + (open.has(run.label) ? 0 : run.count), 0);
  const showHidden = hiddenCount === 0;
  const folded = (index: number) => hiddenCols[index] && !open.has(colRuns[index]!.label);
  const foldedRow = (index: number) => hiddenRows[index] && !open.has(rowRuns[index]!.label);
  const shown = widths && widths.map((width, index) => {
    const run = colRuns[index];
    if (!run || open.has(run.label)) return width;
    if (run.start !== index) return 0;
    return run.count === 1 ? HIDDEN_COLUMN_PX : 14 + String(run.count).length * 8;
  });
  function reveal(run: HiddenRun, index: number) {
    if (run.start !== index) return null;
    const label = run.label + ' ' + run.count + '개 펼치기';
    return <button type="button" className="xl-reveal" aria-label={label} data-tip={label}
      onClick={() => setOpened(prev => [...prev,run.label])}>+{run.count > 1 && run.count}</button>;
  }
  const { origin: mergeOrigin, covered } = mergeMap(data);
  const selected = targetKey(data, covered);
  const formulas = new Map((data.formulas ?? []).map(([row, col, formula, uncached]) => [`${row}:${col}`, { formula, uncached }]));
  const aligned = new Map((data.align ?? []).map(([row, col, textAlign, verticalAlign]) => [`${row}:${col}`, { textAlign: textAlign ? CSS_ALIGN[textAlign] : undefined, verticalAlign: verticalAlign ?? undefined }]));
  const horizontals = new Map((data.align ?? []).filter(entry => entry[2]).map(([row, col, textAlign]) => [`${row}:${col}`, textAlign as SheetAlign]));
  const barMap = new Map((data.bars ?? []).map(([row, col, bar]) => [`${row}:${col}`, bar]));
  const iconMap = new Map((data.icons ?? []).map(([row, col, set, index]) => [`${row}:${col}`, { set, index }]));
  const buttonSet = new Set((data.buttons ?? []).map(([row, col]) => `${row}:${col}`));
  const fillParts = new Map((data.fills ?? []).map(([row, col, left, char, right]) => [`${row}:${col}`, { left, char, right }]));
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
  const fixedRows = new Set(data.fixed_rows ?? []);
  /** 글을 자를 칸 높이(px): 높이를 고정한 행의 칸, 병합 칸(Excel은 병합 칸 글에 맞춰 행 높이를 재지 않는다) */
  const clipBox = (index: number, rows: number | undefined) => {
    if (rows === undefined && !fixedRows.has(index)) return undefined;
    let total = 0;
    for (let r = index; r < index + (rows ?? 1); r += 1) {
      if (foldedRow(r)) continue;
      const height = data.heights?.[r];
      if (height === undefined) return undefined;
      total += height;
    }
    return total > 1 ? total : undefined;
  };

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

  const baseFont = { family: sheetFont?.fontFamily ?? fontStack('Calibri'), size: (sheetFont?.fontSize as string | undefined) ?? '14.67px' };
  /** 칸(병합이면 범위) 안 글이 쓸 수 있는 폭 */
  const roomOf = (col: number, cols: number) => shown ? shown.slice(col, col + cols).reduce((sum, width) => sum + width, 0) - CELL_INSET_PX : null;

  function excelContent(value: string, row: string[], index: number, col: number, look: CellLook | undefined,
    align: { textAlign?: string; verticalAlign?: string } | undefined, wrap: boolean, span: [number, number] | undefined, box?: number): [ReactNode, boolean] {
    const key = `${index}:${col}`;
    const merged = !!span;
    const picture = cellPictures.get(key);
    if (picture) {
      const shown = picture.drawable && media ? <img className="xl-cell-picture" src={media(picture.part)} alt="칸 안 그림" draggable={false} /> : value;
      return [box ? <div className="xl-clip is-middle" style={{ height: box - 1 }}>{shown}</div> : shown, false];
    }
    const runs = rich.get(key);
    const kind = data.kinds?.[index]?.[col];
    const numeric = kind === 'n' || kind === 'g';
    const horizontal = horizontals.get(key);
    const room = roomOf(col, span?.[1] ?? 1);
    const style = { ...sheetFont, ...textLook(look) };
    const font = canvasFont(style, baseFont);
    const turn = rotated(look);
    const vertical = align?.verticalAlign === 'top' ? 'top' : align?.verticalAlign === 'middle' ? 'middle' : 'bottom';
    const boxed = box ? { height: box - 1 } : undefined;
    let text = value;
    if (numeric && room !== null && !turn) text = fitNumber(value, kind, room - (look?.indent ?? 0) * 9, font);
    else if (horizontal === 'fill' && room !== null) text = repeatToFill(value, room, font);
    const fill = fillParts.get(key);
    let inner: ReactNode = runs ? <Runs runs={runs} /> : fill && text === value ? <FillText {...fill} /> : text;
    if (horizontal === 'distributed' && !runs && !wrap && value) inner = <DistributedText text={value} indent={(look?.indent ?? 0) * 9} />;
    if (look?.shrink && !wrap && room !== null && value) {
      const size = Number.parseFloat(String(style.fontSize ?? baseFont.size));
      const smaller = Number.isFinite(size) ? shrunkSize(value, room, font, size) : null;
      if (smaller) inner = <span style={{ fontSize: smaller }}>{inner}</span>;
    }
    if (horizontal === 'centerContinuous' && value && !merged && shown) {
      // 선택 영역의 가운데: 같은 맞춤인 이웃 빈 칸까지 펴서 가운데에 둔다
      let before = 0, after = 0;
      for (let next = col - 1; next >= 0 && !row[next] && horizontals.get(`${index}:${next}`) === 'centerContinuous' && !blocked(index)(next); next -= 1) before += shown[next];
      for (let next = col + 1; next < row.length && !row[next] && horizontals.get(`${index}:${next}`) === 'centerContinuous' && !blocked(index)(next); next += 1) after += shown[next];
      if (before || after) {
        const { textDecorationLine, textDecorationStyle } = textLook(look);
        return [<>{!box && STRUT}<span className={`xl-spill is-across is-${vertical}${box ? ' is-boxed' : ''}`}
          style={{ left: -before, width: before + shown[col] + after, textDecorationLine, textDecorationStyle, ...boxed }}>{inner}</span></>, true];
      }
    }
    const spill = !wrap && !turn && !merged && value && shown && !numeric && !fill && !horizontal?.match(/^(distributed|fill|justify)$/)
      ? spillRoom(row, col, shown, blocked(index), align?.textAlign) : null;
    if (spill) {
      const side = align?.textAlign === 'right' ? 'right' : align?.textAlign === 'center' ? 'center' : 'left';
      const inset = side === 'left' ? { left: 3 + (look?.indent ?? 0) * 9 } : side === 'right' ? { right: 3 + (look?.indent ?? 0) * 9 } : {};
      // 글자 장식(밑줄·취소선)은 칸 밖으로 뺀(절대 위치) 글에 이어지지 않는다.
      const { textDecorationLine, textDecorationStyle } = textLook(look);
      return [<>{!box && STRUT}<span className={`xl-spill is-${side} is-${vertical}${box ? ' is-boxed' : ''}`}
        style={{ maxWidth: spill.total - 4, ...inset, textDecorationLine, textDecorationStyle, ...boxed }}>{inner}</span></>, true];
    }
    const body = turn ? <span style={turn}>{inner}</span> : inner;
    // Excel은 높이가 고정된 칸 밖으로 나간 글을 자르고, 넘치는 줄 바꿈 글은 첫 줄부터 보인다.
    return [box ? <div className={`xl-clip is-${vertical}${wrap ? ' is-wrap' : ''}`} style={boxed}>{body}</div> : body, false];
  }

  const lastRow = data.first_row + data.rows.length - 1;
  const firstCol = data.first_col ?? 1;
  const lastCol = firstCol + data.columns.length - 1;
  const extent = data.extent;
  const moreAbove = !!extent && data.first_row > 1;
  const moreBelow = !!extent && lastRow < extent[0];
  const moreLeft = !!extent && firstCol > 1;
  const moreRight = !!extent && lastCol < extent[1];
  const step = Math.max(1, data.rows.length);
  const go = (row: number, col: number) => onLocation({ page: null, sheet: data.sheet, cell: `${columnName(col)}${row}` });

  return <div className={`compare-sheet-preview${excel ? ' is-excel' : ''}`}>
    <div className="compare-sheet-selector">
      <label className="compare-sheet-select">시트 <select className="ui-select" value={data.sheet} onChange={event => onLocation({ page: null, sheet: event.target.value, cell: 'A1' })}>
        {data.sheets.map(name => <option key={name} value={name}>{name}{data.chart_sheets?.includes(name) ? ' (차트 시트)' : ''}{data.hidden_sheets?.[name] ? (data.hidden_sheets[name] === 'veryHidden' ? ' (매우 숨김 시트)' : ' (숨긴 시트)') : ''}</option>)}
      </select></label>
      <div className="compare-sheet-widths" role="group" aria-label="열 너비">
        <button type="button" className="button-quiet" onClick={fitAll} data-tip="보이는 열마다 내용 길이에 맞춥니다. 헤더 오른쪽 끝을 끌거나 방향키로 한 열씩 조절할 수도 있어요.">
          <MoveHorizontal size={14} aria-hidden="true" />내용에 맞춤</button>
        {adjusted && <button type="button" className="button-quiet" onClick={restore}><RotateCcw size={14} aria-hidden="true" />원본 너비로</button>}
        {runs.length > 0 && <button type="button" className="button-quiet" aria-pressed={showHidden}
          onClick={() => setOpened(showHidden ? [] : runs.map(run => run.label))}
          data-tip="Excel에서 숨긴 열·행을 모두 펼치거나 접습니다. 시트 머리글의 +를 누르면 해당 구간만 펼칩니다.">
          {showHidden ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
          {showHidden ? '숨긴 열·행 접기' : `숨긴 열·행 ${hiddenCount}개 펼치기`}</button>}
        {!showHidden && opened.length > 0 && <button type="button" className="button-quiet" onClick={() => setOpened([])}>
          <EyeOff size={14} aria-hidden="true"/>펼친 구간 접기</button>}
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
    {data.chartsheet ? <div className="compare-sheet-scroll xl-chartsheet" role="region" aria-label="차트 시트">
      {data.chartsheet.chart ? <div className="xl-chartsheet-frame" style={{ aspectRatio: `${data.chartsheet.width} / ${data.chartsheet.height}` }}>
        <ChartView chart={data.chartsheet.chart} width={data.chartsheet.width} height={data.chartsheet.height} label={`${data.sheet} 차트`} /></div>
        : <p className="office-status">이 차트 시트의 차트를 읽지 못했습니다. 원본 파일에서 확인하세요.</p>}
    </div> : <>
    {(moreAbove || moreBelow || moreLeft || moreRight) && extent && <div className="compare-sheet-window" role="note">
      <span>시트가 커서 {data.first_row.toLocaleString('ko-KR')}~{lastRow.toLocaleString('ko-KR')}행{moreLeft || moreRight ? ` · ${data.columns[0]}~${data.columns.at(-1)}열` : ''}을 그렸습니다.
        내용은 {extent[0].toLocaleString('ko-KR')}행 · {columnName(extent[1])}열까지 있습니다.</span>
      {moreAbove && <button type="button" className="button-quiet" onClick={() => go(Math.max(1, data.first_row - step + Math.floor(step / 3)), firstCol)}>
        <ArrowUp size={14} aria-hidden="true" />위 행 보기</button>}
      {moreBelow && <button type="button" className="button-quiet" onClick={() => go(lastRow + 1 + Math.floor(step / 3), firstCol)}>
        <ArrowDown size={14} aria-hidden="true" />아래 행 보기</button>}
      {moreLeft && <button type="button" className="button-quiet" onClick={() => go(data.first_row, Math.max(1, firstCol - data.columns.length + Math.floor(data.columns.length / 4)))}>
        <ArrowLeft size={14} aria-hidden="true" />왼쪽 열 보기</button>}
      {moreRight && <button type="button" className="button-quiet" onClick={() => go(data.first_row, lastCol + 1 + Math.floor(data.columns.length / 4))}>
        <ArrowRight size={14} aria-hidden="true" />오른쪽 열 보기</button>}
    </div>}
    <div className="compare-sheet-scroll" role="region" aria-label="시트 원본 셀 값" tabIndex={0} ref={scrollRef}>
      <div className="xl-canvas" style={tableWidth ? { width: tableWidth } : undefined}>
      <table ref={tableRef} className={shown ? 'is-sized' : undefined}
        style={shown || sheetFont ? { width: tableWidth, ...sheetFont, ...(excel && data.line ? { '--xl-line': data.line } : {}) } as CSSProperties : undefined}>
      {shown && <colgroup><col style={{ width: ROW_HEADER_PX }} />{shown.map((width, index) => <col key={data.columns[index]} style={{ width }} />)}</colgroup>}
      <thead><tr><td />{data.columns.map((column, index) => <th key={column} scope="col" data-spotlight={spotlight === column || undefined}
        className={hiddenCols[index] ? (folded(index) ? 'is-hidden is-folded' : 'is-hidden') : undefined}
        aria-label={`${column}${hiddenCols[index] ? '숨김' : ''}`} aria-hidden={folded(index) && colRuns[index]?.start !== index || undefined}>
        {folded(index) ? reveal(colRuns[index]!, index) : <>{column}{hiddenCols[index] && <small>숨김</small>}</>}
        {!folded(index) && <span className="compare-col-grip" role="separator" aria-orientation="vertical" tabIndex={0} aria-label={`${column}열 너비 조절`}
          aria-valuemin={COLUMN_MIN_PX} aria-valuemax={COLUMN_MAX_PX} aria-valuenow={current(index)}
          data-tip="끌어서 열 너비 조절 · 방향키 ←→ · Enter 내용에 맞춤 · Esc 원본 너비"
          onPointerDown={event => onGripDown(event, index)} onPointerMove={onGripMove}
          onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}
          onDoubleClick={() => setWidth(index, fit(index))} onKeyDown={event => onGripKey(event, index)} />}
      </th>)}</tr></thead>
      <tbody>{data.rows.map((row, index) => {
        const rowFolded = foldedRow(index);
        const height = excel && !rowFolded ? data.heights?.[index] : undefined;
        return <tr key={data.first_row + index} className={hiddenRows[index] ? (rowFolded ? 'is-hidden-row is-folded' : 'is-hidden-row') : undefined}
          aria-hidden={rowFolded && rowRuns[index]?.start !== index || undefined} style={height ? { height } : undefined}>
          <th scope="row" aria-label={`${data.first_row + index}${hiddenRows[index] ? '숨김' : ''}`}>
            {rowFolded ? reveal(rowRuns[index]!, index) : <>{data.first_row + index}{hiddenRows[index] && <small>숨김</small>}</>}</th>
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
          const wrap = !!look?.wrap || total !== undefined || horizontals.get(key) === 'justify';
          const box = excel && !hide ? clipBox(index, span?.[0]) : undefined;
          const [content, spill] = excel && !hide ? excelContent(value, row, index, col, look, align, wrap, span ? [span[0], span[1]] : undefined, box) : [hide ? null : value, false];
          const bar = excel && !hide ? barMap.get(key) : undefined;
          const icon = excel && !hide ? iconMap.get(key) : undefined;
          const button = excel && !hide && buttonSet.has(key);
          const classes = [key === selected ? 'is-cell' : '', key === picked ? 'is-picked' : '', span ? 'is-merged' : '',
            hiddenCols[col] || hiddenRows[index] ? 'is-hidden-cell' : '', formula ? 'has-formula' : '',
            excel && wrap ? 'is-wrap' : '', spill ? 'is-spill' : '', note ? 'has-note' : '',
            bar || icon || button ? 'has-mark' : '', icon ? 'has-icon' : '', button ? 'has-filter' : ''].filter(Boolean).join(' ');
          const style = hide ? undefined : excel ? { verticalAlign: 'bottom', ...align, ...excelCell(look, align),
            ...cellBorders(index, col, [span?.[0] ?? 1, span?.[1] ?? 1], lookAt, size, gridlines) } as CSSProperties : align;
          const tip = [span && (span[2] ? `병합 ${span[2]}` : `병합 ${span[0]}×${span[1]}칸`), formula && `수식 ${formula.formula}${formula.uncached ? ' · 저장된 계산값 없음(Excel에서 열면 계산됨)' : ''}`,
            note && `메모: ${note}`, cellPictures.has(key) && '칸 안에 넣은 그림 · 이 기능이 없는 Excel에서는 #UNKNOWN!으로 보임'].filter(Boolean).join(' · ');
          return <td key={data.columns[col]} data-spotlight={spotlight === data.columns[col] || undefined}
            data-folded={hide || undefined} aria-hidden={hide || undefined}
            onClick={!onPick || hide ? undefined : () => {
              if (window.getSelection()?.toString().trim()) return;     // 글을 끌어 고르는 중이다
              setPicked(key);
              onPick({ page: null, sheet: data.sheet, cell: `${data.columns[col]}${data.first_row + index}` });
            }}
            className={classes || undefined} rowSpan={span?.[0]} colSpan={span?.[1]} style={style}
            data-tip={hide ? undefined : tip || undefined} aria-description={hide ? undefined : formula ? `수식 ${formula.formula}` : note ? `메모 ${note}` : undefined}>
            {bar && <DataBarMark bar={bar} />}{icon && <IconMark set={icon.set} index={icon.index} />}
            {bar || icon || button ? <span className="xl-over">{content}</span> : content}{button && <FilterButton />}
            {!hide && total !== undefined && <span className="compare-sheet-cut">… 원본 칸 {total.toLocaleString()}자 중 앞 {value.length.toLocaleString()}자만 보입니다(Excel 한 칸 한도 초과)</span>}</td>;
        })}
      </tr>; })}</tbody>
      </table>
      {excel && showDrawings && geometry && drawings.length > 0 && <SheetDrawings drawings={drawings} geometry={geometry} media={media}
        widths={data.columns.map((_, index) => excelWidths[index] ?? geometry.cols[index]?.[1] ?? 0)}
        heights={data.rows.map((_, index) => excelHeights[index] ?? geometry.rows[index]?.[1] ?? 0)}
        linked={at => at === selectedAddress} />}
      </div></div></>}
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
    {!state.done && !state.units.length && !state.error && <LoadBar label="원본 글자를 읽는 중…"/>}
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

