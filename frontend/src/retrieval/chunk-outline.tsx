import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import { ChevronLeft, ChevronRight, Scissors, Table2 } from 'lucide-react';
import { ListBox } from '../ui';
import { headingOf, inlineText, splitRow } from '../markdown';
import type { StoredChunk } from '../api/live';
import type { Chunk } from '../api/retrieval';
import { fmtInt } from './shared';

export type DraftRow = { refs: number[]; source: StoredChunk | Chunk; text: string; edited?: boolean };
/** 분할 설정의 길이 기준. 상한이 없는 방식은 limit이 없다. */
export type Measure = { unit: 'tokens' | 'chars'; limit?: number };
export type Label = { group: string; title: string; lead: string; place: string };

const PAGE = 200;
const STRIP = 600;

export const charCount = (row: DraftRow) => !row.edited && row.source.chars != null ? row.source.chars : Array.from(row.text).length;
export const touched = (row: DraftRow) => row.edited || row.source.flags.includes('edited');

/** 고친 청크의 토큰은 고치기 전 비율로 어림한다. */
export function sizeOf(row: DraftRow, unit: Measure['unit']) {
  if (unit === 'chars') return charCount(row);
  const tokens = row.source.est_tokens ?? 0;
  return row.edited ? Math.round(charCount(row) * tokens / Math.max(1, row.source.chars ?? Array.from(row.source.text).length)) : tokens;
}
export const sizeText = (size: number, unit: Measure['unit']) => fmtInt(size) + (unit === 'tokens' ? '토큰' : '자');

export function locationOf({ source }: DraftRow) {
  const region = source.regions?.[0];
  return {
    page: (region && 'page' in region ? region.page : source.page) ?? undefined,
    sheet: region && 'sheet' in region ? region.sheet : undefined,
    line: 'line' in source ? source.line : undefined,
  };
}

const plainLines = (text: string) => text.split('\n').map(s => s.trim()).filter(s => s && !/^\|?[\s|:-]+\|$/.test(s));
const plain = (line: string) => inlineText(line.startsWith('|') ? splitRow(line).filter(Boolean).join('  ·  ') : line.replace(/^(?:>\s*|[-*]\s+)/, ''));

/** 청크마다 문서 목차에서의 자리. 모든 청크에 공통인 제목은 빼고, 묶음이 너무 잘면 묶지 않는다. */
export function labelsOf(rows: DraftRow[]): Label[] {
  const paths = rows.map(row => row.source.heading_path ?? []);
  const named = paths.filter(path => path.length);
  let depth = 0;
  while (named.some(path => path.length > depth + 1) && named.every(path => path[depth] === named[0][depth])) depth++;
  const places = rows.map(row => { const { page, sheet } = locationOf(row); return sheet || (page ? page + '쪽' : ''); });
  const runs = (keys: string[]) => keys.filter((key, i) => key && key !== keys[i - 1]).length;
  const fits = (keys: string[]) => runs(keys) > 1 && runs(keys) <= rows.length * .6;
  const sections = paths.map(path => path[depth] ?? '');
  const byHeading = fits(sections), byPlace = !byHeading && fits(places);
  return rows.map((row, i) => {
    const path = paths[i], lines = plainLines(row.text.slice(0, 1200));
    const heading = byHeading && sections[i] ? path.length > depth + 1 ? path[path.length - 1] : '' : path[path.length - 1] ?? lines.map(headingOf).find(Boolean)?.text ?? '';
    const body = lines.find(line => !headingOf(line));
    const lead = plain(body ?? '').trim() || (heading ? '' : plain(headingOf(lines[0] ?? '')?.text ?? ''));
    return { group: byHeading ? sections[i] : byPlace ? places[i] : '', title: plain(heading), lead: lead || (heading ? '' : '새 청크'), place: byPlace ? '' : places[i] };
  });
}

export function SizeGauge({ size, scale, measure, bare }: { size: number; scale: number; measure: Measure; bare?: boolean }) {
  const over = !!measure.limit && size > measure.limit;
  return <span className={'cw-gauge' + (over ? ' is-over' : '')} data-tip={over ? `정한 크기 ${sizeText(measure.limit!, measure.unit)}를 넘습니다.` : undefined}>
    <i aria-hidden="true"><i style={{ width: Math.min(100, 100 * size / Math.max(1, scale)) + '%' }}/></i>{bare ? fmtInt(size) : sizeText(size, measure.unit)}</span>;
}

export function KindMark({ kind }: { kind: string }) {
  if (kind !== 'table' && kind !== 'mixed') return null;
  return <span className="cw-kind"><Table2 size={13} aria-hidden="true"/>{kind === 'table' ? '표' : '본문과 표'}</span>;
}

export function RowState({ row }: { row: DraftRow }) {
  return <>{touched(row) && <em className="cw-state is-edited">수정됨</em>}{!!row.source.qc_total && <em className="cw-state">확인 필요</em>}</>;
}

function SearchExcerpt({ text, search }: { text: string; search: string }) {
  const at = text.toLowerCase().indexOf(search);
  if (at < 0) return null;
  const end = at + search.length;
  const clean = (value: string) => value.replace(/[|#*_]+/g, ' ').replace(/\s+/g, ' ');
  return <span>{at > 20 && '…'}{clean(text.slice(Math.max(0, at - 20), at))}<mark>{text.slice(at, end)}</mark>{clean(text.slice(end, end + 80))}{text.length > end + 80 && '…'}</span>;
}

/** 번호, 목차에서의 이름, 첫 문장, 크기. 앞 청크와 제목이 같으면 첫 문장만 적는다. */
export function ChunkLine({ row, index, label, before, search, scale, measure, short }: {
  row: DraftRow; index: number; label: Label; before?: Label; search: string; scale: number; measure: Measure; short?: boolean;
}) {
  const repeated = !!before && before.title === label.title && before.group === label.group;
  const title = label.title && !(repeated && label.lead) ? label.title : '';
  return <>
    <span className="cw-no">{index + 1}</span>
    <span className="cw-excerpt">{search ? <SearchExcerpt text={row.text} search={search}/> : <>{title && <b>{title}</b>}{!short && label.lead && <span>{label.lead}</span>}</>}</span>
    {!search && label.place && <span className="cw-place">{label.place}</span>}
    <KindMark kind={row.source.kind}/><RowState row={row}/>
    <SizeGauge size={sizeOf(row, measure.unit)} scale={scale} measure={measure} bare={short === undefined}/>
  </>;
}

/** 문서 하나를 잘린 자리대로 나눈 띠. 너비는 청크 크기, 넓은 틈은 목차가 바뀌는 곳이다. */
export function ChunkStrip({ rows, labels, selected, matched, measure, choose }: {
  rows: DraftRow[]; labels: Label[]; selected: number; matched?: Set<number>; measure: Measure; choose: (index: number) => void;
}) {
  if (rows.length < 2 || rows.length > STRIP) return null;
  return <div className={'cw-strip' + (rows.length > 150 ? ' is-dense' : '')} role="group" aria-label="문서 안의 청크 위치">
    {rows.map((row, i) => {
      const size = sizeOf(row, measure.unit), { group, title, lead } = labels[i];
      const state = touched(row) ? ' is-edited' : measure.limit && size > measure.limit ? ' is-over' : row.source.kind === 'table' ? ' is-table' : '';
      return <button key={i} tabIndex={-1} style={{ flexGrow: Math.max(1, size) }} aria-pressed={selected === i} aria-label={`청크 ${i + 1}로 이동`}
        className={(i && group !== labels[i - 1].group ? 'is-section' : '') + state + (matched && !matched.has(i) ? ' is-dim' : '')}
        data-tip={`${i + 1} · ${sizeText(size, measure.unit)}\n${[group, title || lead.slice(0, 40)].filter(Boolean).join(' › ')}`} onClick={() => choose(i)}/>;
    })}
  </div>;
}

export function ChunkIndex({ rows, labels, selected, visible, search, choose, head, empty, scale, measure }: {
  rows: DraftRow[]; labels: Label[]; selected: number; visible: number[]; search: string; choose: (index: number) => void;
  head: ReactNode; empty: ReactNode; scale: number; measure: Measure;
}) {
  const position = visible.indexOf(selected);
  const start = Math.max(0, Math.floor(position / PAGE) * PAGE);
  const indices = visible.slice(start, start + PAGE);
  const rail = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const entries = rail.current?.querySelector<HTMLElement>('.cw-entries');
    if (!entries || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      const active = entries.querySelector<HTMLElement>('[aria-selected=true]');
      if (!active || !entries.clientHeight) return;
      const rect = entries.getBoundingClientRect(), item = active.getBoundingClientRect();
      if (item.top < rect.top) entries.scrollTop += item.top - rect.top;
      else if (item.bottom > rect.bottom) entries.scrollTop += item.bottom - rect.bottom;
    });
    observer.observe(entries);
    return () => observer.disconnect();
  }, [!!visible.length]);
  return <div className="cw-index" ref={rail}>
    <div className="cw-reader-head">{head}<small className="cw-unit">{measure.unit === 'tokens' ? '토큰' : '글자'}</small></div>
    <ListBox label="청크 목록" className="cw-entries" items={indices} value={position < 0 ? null : String(selected)}
      getKey={String} onChange={i => choose(Number(i))} empty={empty} groupBy={i => labels[i].group}
      render={i => <ChunkLine row={rows[i]} index={i} label={labels[i]} before={search ? undefined : labels[i - 1]} search={search} scale={scale} measure={measure}/>}/>
    {visible.length > PAGE && <div className="cw-paging">
      <button className="button-quiet" disabled={!start} onClick={() => choose(visible[start - PAGE])}><ChevronLeft size={14}/>이전</button>
      <span>{start + 1}–{start + indices.length} / {fmtInt(visible.length)}</span>
      <button className="button-quiet" disabled={start + PAGE >= visible.length} onClick={() => choose(visible[start + PAGE])}>다음<ChevronRight size={14}/></button>
    </div>}
  </div>;
}

/** 앞 청크의 끝이나 다음 청크의 시작. 어디서 잘렸는지 본문과 이어서 읽는다. */
export function Neighbor({ rows, index, side, choose }: { rows: DraftRow[]; index: number; side: 'before' | 'after'; choose: (index: number) => void }) {
  const at = side === 'before' ? index - 1 : index + 1, row = rows[at];
  if (!row) return <p className="cw-cut is-end">{side === 'before' ? '문서의 시작' : '문서의 끝'}</p>;
  const lines = plainLines(side === 'before' ? row.text.slice(-600) : row.text.slice(0, 600));
  const opening = lines.findIndex(line => !headingOf(line)), titles = (opening < 0 ? lines : lines.slice(0, opening)).map(line => headingOf(line)!.text);
  const text = side === 'before' ? lines.slice(-2).map(line => plain(headingOf(line)?.text ?? line)).join('\n') :
    [titles.map(plain).join(' › '), plain(lines[opening] ?? '')].filter(Boolean).join('\n');
  const [first, second] = side === 'before' ? [row, rows[index]] : [rows[index], row];
  const overlap = touched(first) || touched(second) ? 0 : first.source.end - second.source.start;
  const cut = <span className="cw-cut"><Scissors size={13} aria-hidden="true"/>{overlap > 0 ? fmtInt(overlap) + '자 겹침' : '여기서 나눔'}</span>;
  return <div className={'cw-neighbor is-' + side}>
    {side === 'after' && cut}
    <button onClick={() => choose(at)} aria-label={side === 'before' ? `앞 청크 ${at + 1}의 끝으로 이동` : `뒤 청크 ${at + 1}의 시작으로 이동`}>
      <span className="cw-no">{at + 1}</span><span>{text || '빈 청크'}</span></button>
    {side === 'before' && cut}
  </div>;
}
