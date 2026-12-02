import { useRef, useState } from 'react';
import type { FormEvent, KeyboardEvent, PointerEvent, ReactNode } from 'react';
import { ArrowDownToLine, ArrowLeft, ArrowRight, ExternalLink, FileText, Maximize2, MoveHorizontal, RotateCcw } from 'lucide-react';
import type { SourcePreview } from '../api/live';
import { Modal } from '../ui';
import type { ReviewLocation } from './ResultReview';
import { cellCoordinates, clampColumnWidth, COLUMN_MAX_PX, COLUMN_MIN_PX, fitColumnWidth } from './worksheet';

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
      : preview ? preview(false) : <div className="compare-source-placeholder">{fallback}</div>}
    {expanded && <Modal open title="원본 문서" subtitle={name} size="xl" flush onClose={() => setExpanded(false)} extra={originalLink}>
      <div className="compare-source-expanded">{preview ? preview(true) : <div className="compare-source-placeholder">{fallback}</div>}</div>
    </Modal>}
  </section>;
}

export function PdfSource({ href, page, expanded, pages, onPage }: {
  href: string; page: number; expanded: boolean; pages?: number; onPage?: (page: number) => void;
}) {
  return <div className="compare-pdf-source">
    {!expanded && pages !== undefined && pages > 1 && onPage && <div className="compare-source-pages" role="group" aria-label="원본 PDF 페이지">
      <button type="button" className="plain-icon" aria-label="이전 원본 페이지" data-tip="이전 페이지" onClick={() => onPage(page - 1)} disabled={page <= 1}><ArrowLeft size={16} aria-hidden="true" /></button>
      <span aria-live="polite">{page} / {pages}쪽</span>
      <button type="button" className="plain-icon" aria-label="다음 원본 페이지" data-tip="다음 페이지" onClick={() => onPage(page + 1)} disabled={page >= pages}><ArrowRight size={16} aria-hidden="true" /></button>
    </div>}
    <iframe key={`${href}#${page}`} title="PDF 원문" src={`${href}#page=${page}&view=FitH${expanded ? '' : '&toolbar=0'}`} />
  </div>;
}

export type Worksheet = Extract<SourcePreview, { kind: 'sheet' }>;
const ROW_HEADER_PX = 46;
const KEY_STEP_PX = 12;
function sheetWidths(data: Worksheet) {
  if (!data.widths || data.widths.length !== data.columns.length) return null;
  return data.widths.map((width, index) => Math.min(COLUMN_MAX_PX, Math.max(data.hidden?.[index] ? 64 : COLUMN_MIN_PX, width)));
}

// 셀 위치를 옮기면 표가 새로 그려지므로, 사용자가 조절한 열 너비는 화면 밖에 문서·시트·열 기준으로 기억한다.
const adjustedWidths = new Map<string, number>();
const widthKey = (scope: string, sheet: string, column: string) => `${scope}\u0000${sheet}\u0000${column}`;

export function WorksheetSource({ data, onLocation, scope = '' }: { data: Worksheet; onLocation: (location: ReviewLocation) => void; scope?: string }) {
  const [address, setAddress] = useState(data.cell);
  const [, redraw] = useState(0);
  const drag = useRef<{ index: number; x: number; width: number } | null>(null);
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

  return <div className="compare-sheet-preview">
    <div className="compare-sheet-selector">
      <label className="compare-sheet-select">시트 <select value={data.sheet} onChange={event => onLocation({ page: null, sheet: event.target.value, cell: 'A1' })}>
        {data.sheets.map(name => <option key={name}>{name}</option>)}
      </select></label>
      <div className="compare-sheet-widths" role="group" aria-label="열 너비">
        <button type="button" className="button-quiet" onClick={fitAll} data-tip="보이는 열마다 내용 길이에 맞춥니다. 헤더 오른쪽 끝을 끌거나 방향키로 한 열씩 조절할 수도 있어요.">
          <MoveHorizontal size={14} aria-hidden="true" />내용에 맞춤</button>
        {adjusted && <button type="button" className="button-quiet" onClick={restore}><RotateCcw size={14} aria-hidden="true" />원본 너비로</button>}
      </div>
      <form className="compare-cell-control" onSubmit={goToCell}>
        <input aria-label="원본 셀 주소" name="cell" value={address} autoComplete="off" maxLength={10}
          onChange={event => { event.target.setCustomValidity(''); setAddress(event.target.value); }} />
        <button type="submit" className="button-secondary">이동</button>
      </form>
    </div>
    <div className="compare-sheet-scroll" role="region" aria-label="시트 원본 셀 값" tabIndex={0}>
      <table className={widths ? 'is-sized' : undefined} style={widths ? { width: ROW_HEADER_PX + widths.reduce((sum, width) => sum + width, 0) } : undefined}>
      {widths && <colgroup><col style={{ width: ROW_HEADER_PX }} />{widths.map((width, index) => <col key={data.columns[index]} style={{ width }} />)}</colgroup>}
      <thead><tr><td />{data.columns.map((column, index) => <th key={column} scope="col" className={data.hidden?.[index] ? 'is-hidden' : undefined}
        aria-label={`${column}${data.hidden?.[index] ? '숨김' : ''}`}>
        {column}{data.hidden?.[index] && <small>숨김</small>}
        <span className="compare-col-grip" role="separator" aria-orientation="vertical" tabIndex={0} aria-label={`${column}열 너비 조절`}
          aria-valuemin={COLUMN_MIN_PX} aria-valuemax={COLUMN_MAX_PX} aria-valuenow={current(index)}
          data-tip="끌어서 열 너비 조절 · 방향키 ←→ · Enter 내용에 맞춤 · Esc 원본 너비"
          onPointerDown={event => onGripDown(event, index)} onPointerMove={onGripMove}
          onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}
          onDoubleClick={() => setWidth(index, fit(index))} onKeyDown={event => onGripKey(event, index)} />
      </th>)}</tr></thead>
      <tbody>{data.rows.map((row, index) => <tr key={data.first_row + index}><th scope="row">{data.first_row + index}</th>
        {row.map((value, col) => {
          const total = cut.get(`${index}:${col}`);
          return <td key={data.columns[col]} className={data.cell === `${data.columns[col]}${data.first_row + index}` ? 'is-cell' : ''}>{value}
            {total !== undefined && <span className="compare-sheet-cut">… 원본 칸 {total.toLocaleString()}자 중 앞 {value.length.toLocaleString()}자만 보입니다(Excel 한 칸 한도 초과)</span>}</td>;
        })}
      </tr>)}</tbody>
    </table></div>
  </div>;
}

export function TextSource({ text, truncated }: { text: string; truncated: boolean }) {
  return <div className="compare-paper"><pre>{text || '빈 원본 파일입니다.'}</pre>{truncated && <p>원본의 처음 60,000자</p>}</div>;
}
