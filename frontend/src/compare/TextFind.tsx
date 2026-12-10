import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, RefObject } from 'react';
import { ChevronDown, ChevronLeft, ChevronRight, LoaderCircle, Search, X } from 'lucide-react';
import type { SourceFind, SourceHit } from '../api/live';
import type { ReviewLocation } from './ResultReview';
import { sourceBasisNote } from './sourceBasis';
import { alignHits, clearPaint, domMatches, findLines, findRanges, isSearchable, paintMatches, scrollToRange } from './textSearch';
import type { FindQuery } from './textSearch';

/** 결과 줄의 원문 위치(쪽·슬라이드 또는 시트·행) */
export type ResultPlace = { page?: number; sheet?: string; row?: number; cell?: string };

/** 찾은 글자를 칠한다. */
export function Highlighted({ text, query }: { text: string; query: FindQuery }) {
  const ranges = findRanges(text, query, 200);
  if (!ranges.length) return <>{text}</>;
  const parts = [];
  let at = 0;
  for (const [start, end] of ranges) {
    if (start > at) parts.push(text.slice(at, start));
    parts.push(<mark key={start} className="find-hit">{text.slice(start, end)}</mark>);
    at = end;
  }
  parts.push(text.slice(at));
  return <>{parts}</>;
}

export function sourceLocation(hit: SourceHit): ReviewLocation | undefined {
  if (hit.page) return { page: hit.page, sheet: null };
  if (hit.sheet) return { page: null, sheet: hit.sheet, cell: hit.cell ?? (hit.row ? `A${hit.row}` : 'A1') };
  return undefined;
}

function samePlace(hit: SourceHit, place: ResultPlace | null) {
  if (!place) return false;
  if (place.page !== undefined) return hit.page === place.page;
  if (place.sheet !== undefined) return hit.sheet === place.sheet && (place.row === undefined || hit.row === place.row);
  return false;
}

const hitWhere = (hit: SourceHit) => hit.cell ? `${hit.label} · ${hit.cell}` : hit.ref.startsWith(hit.label) ? hit.ref : `${hit.label} · ${hit.ref}`;
const count = (value: number) => value.toLocaleString('ko-KR');
const DEBOUNCE_MS = 250;

type SourceState = { key: string; data?: SourceFind; error?: string };

type Props = {
  /** 추출 결과 전체 줄(쪽으로 나눠 보여도 전체에서 찾는다) */
  lines: string[];
  query: FindQuery;
  onQuery: (query: FindQuery) => void;
  onClose: () => void;
  inputRef: RefObject<HTMLInputElement | null>;
  /** 새로 찾을 때 이 줄부터 결과의 첫 자리를 고른다(지금 보고 있는 쪽). */
  fromLine: number;
  placeOf: (line: number) => ResultPlace | null;
  goResult: (line: number, focusPane: boolean) => void;
  goOriginal: (location: ReviewLocation | undefined, focusPane: boolean) => void;
  /** 원본 전체에서 찾기(서버가 파서와 별개로 읽은 원본 글자). 없으면 화면에 그린 원본에서만 찾는다. */
  findSource?: (text: string, ignoreSpaces: boolean, signal: AbortSignal) => Promise<SourceFind>;
  /** 원본 칸(화면에 그린 원본 글자를 칠한다) */
  sourceRoot: RefObject<HTMLElement | null>;
  /** 원본 쪽 안에서는 칠하지 못하는 경우의 안내(PDF) */
  /** 고른 원본 자리: 쪽과 그 쪽 안에서 몇 번째(0부터). 쪽 그림 위에 칠하는 원본(PDF)이 지금 자리를 따로 칠한다. */
  onOriginalPlace?: (place: { page: number; occurrence: number } | null) => void;
};

export function TextFind({ lines, query, onQuery, onClose, inputRef, fromLine, placeOf, goResult, goOriginal, findSource, sourceRoot, onOriginalPlace }: Props) {
  const [draft, setDraft] = useState(query.text);
  const [resultIndex, setResultIndex] = useState(-1);
  const [originalIndex, setOriginalIndex] = useState(-1);
  const [source, setSource] = useState<SourceState>();
  const [domCount, setDomCount] = useState(0);
  const [listOpen, setListOpen] = useState(false);
  const listAnchor = useRef<HTMLDivElement>(null);
  const listToggle = useRef<HTMLButtonElement>(null);
  const pendingScroll = useRef(false);
  const resultAt = useRef(-1);
  const searchable = isSearchable(query);
  const queryKey = `${query.ignoreSpaces ? 1 : 0}:${query.text}`;
  const result = useMemo(() => findLines(lines, searchable ? query : null), [lines, query, searchable]);
  const server = !!findSource;
  const loaded = source?.key === queryKey ? source : undefined;
  const hits = useMemo(() => loaded?.data?.hits ?? [], [loaded]);
  const originalTotal = server ? loaded?.data?.total ?? 0 : domCount;
  const originalCount = server ? hits.length : domCount;

  // 열자마자 찾기 칸에 둔다(이전 찾을 글자는 골라 두어 새로 치면 바뀐다).
  useLayoutEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // 입력이 멈추면 찾는다(Enter는 바로).
  useEffect(() => {
    if (draft === query.text) return;
    const timer = setTimeout(() => onQuery({ ...query, text: draft }), DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [draft, query, onQuery]);

  // 짝: 같은 쪽·슬라이드·시트 행. 원문 위치가 없는 형식(텍스트·Word)은 양쪽에서 찾은 수가 같을 때 같은 차례끼리.
  function originalFor(index: number, list: SourceHit[], current: number) {
    const line = result.lines[index];
    if (!line) return -1;
    const place = placeOf(line);
    if (place) return list[current] && samePlace(list[current], place) ? current : list.findIndex(hit => samePlace(hit, place));
    return list.length === result.lines.length && !list.some(hit => hit.page || hit.sheet) ? index : -1;
  }
  function resultFor(index: number) {
    const hit = hits[index];
    if (!hit) return -1;
    if (hit.page || hit.sheet) {
      const current = result.lines[resultIndex];
      return current && samePlace(hit, placeOf(current)) ? resultIndex : result.lines.findIndex(line => samePlace(hit, placeOf(line)));
    }
    return hits.length === result.lines.length && !result.lines.some(line => placeOf(line)) ? index : -1;
  }
  function toResult(index: number, focusPane: boolean, sync = true) {
    const line = result.lines[index];
    if (!line) return;
    setResultIndex(index);
    resultAt.current = index;
    goResult(line, focusPane);
    if (!sync || !server) return;
    const match = originalFor(index, hits, originalIndex);
    if (match >= 0 && match !== originalIndex) toOriginal(match, false, false);
  }
  function toOriginal(index: number, focusPane: boolean, sync = true) {
    if (index < 0 || index >= originalCount) return;
    setOriginalIndex(index);
    pendingScroll.current = true;
    const hit = server ? hits[index] : undefined;
    goOriginal(hit && sourceLocation(hit), focusPane);
    if (!sync || !hit) return;
    const match = resultFor(index);
    if (match >= 0 && match !== resultIndex) toResult(match, false, false);
  }
  const step = (side: 'result' | 'original', delta: number) => {
    const total = side === 'result' ? result.lines.length : originalCount;
    if (!total) return;
    const at = side === 'result' ? resultIndex : originalIndex;
    const next = at < 0 ? (delta > 0 ? 0 : total - 1) : (at + delta + total) % total;
    if (side === 'result') toResult(next, true); else toOriginal(next, true);
  };

  // 새로 찾으면 결과는 지금 보는 쪽부터 첫 자리로 옮긴다(원본은 받은 뒤 그 자리에 맞춘다).
  useEffect(() => {
    setOriginalIndex(-1);
    setListOpen(false);
    if (!searchable || !result.lines.length) { setResultIndex(-1); resultAt.current = -1; return; }
    const first = result.lines.findIndex(line => line >= fromLine);
    toResult(first >= 0 ? first : 0, false, false);
  }, [queryKey, lines]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!findSource || !searchable) { setSource(undefined); return; }
    const controller = new AbortController();
    const key = queryKey;
    setSource({ key });
    findSource(query.text, query.ignoreSpaces, controller.signal).then(data => {
      if (controller.signal.aborted) return;
      setSource({ key, data });
      if (!data.hits.length) return;
      const match = originalFor(resultAt.current, data.hits, -1);
      const index = match >= 0 ? match : 0;
      setOriginalIndex(index);
      pendingScroll.current = true;
      goOriginal(sourceLocation(data.hits[index]), false);
    }).catch(reason => {
      if (!controller.signal.aborted) setSource({ key, error: reason instanceof Error ? reason.message : '원본에서 찾지 못했습니다.' });
    });
    return () => controller.abort();
  }, [findSource, queryKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // 화면에 그린 원본(DOCX·PPTX·시트·텍스트)에서 찾은 자리를 칠하고, 고른 자리로 원본 칸을 옮긴다. 원본이 늦게 그려져도 따라간다.
  useEffect(() => {
    const root = sourceRoot.current;
    if (!root || !searchable) { clearPaint(); setDomCount(0); return; }
    let frame = 0;
    const apply = () => {
      frame = 0;
      const matches = domMatches(root, query);
      let current = -1;
      if (server) {
        const hit = hits[originalIndex];
        if (hit?.cell) current = matches.findIndex(match => !!match.range.startContainer.parentElement?.closest('.is-cell'));
        if (hit && current < 0) current = alignHits(hits.slice(0, originalIndex + 1), matches)[originalIndex] ?? -1;
      } else current = originalIndex < matches.length ? originalIndex : -1;
      paintMatches(matches, current);
      setDomCount(matches.length);
      if (pendingScroll.current && matches[current]) { pendingScroll.current = false; scrollToRange(matches[current].range, root); }
    };
    apply();
    const observer = typeof MutationObserver === 'function' ? new MutationObserver(() => { if (!frame) frame = requestAnimationFrame(apply); }) : null;
    observer?.observe(root, { childList: true, subtree: true, characterData: true });
    return () => { observer?.disconnect(); if (frame) cancelAnimationFrame(frame); };
  }, [sourceRoot, query, searchable, server, hits, originalIndex]);
  useEffect(() => clearPaint, []);

  useEffect(() => {
    if (!listOpen) return;
    const outside = (event: PointerEvent) => { if (!listAnchor.current?.contains(event.target as Node)) setListOpen(false); };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [listOpen]);

  function onKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); onClose(); return; }
    if (event.key !== 'Enter' || event.nativeEvent.isComposing) return;
    event.preventDefault();
    if (draft !== query.text) { onQuery({ ...query, text: draft }); return; }
    if (event.altKey) step('original', event.shiftKey ? -1 : 1);
    else step('result', event.shiftKey ? -1 : 1);
  }

  const current = server ? hits[originalIndex] : undefined;
  const currentPage = current?.page ?? null;
  const occurrence = currentPage === null ? -1
    : hits.slice(0, originalIndex).reduce((sum, hit) => sum + (hit.page === currentPage ? hit.count : 0), 0);
  useEffect(() => {
    onOriginalPlace?.(currentPage === null ? null : { page: currentPage, occurrence });
  }, [onOriginalPlace, currentPage, occurrence]);
  let originalStatus;
  if (!searchable) originalStatus = '–';
  else if (server && !loaded?.data && !loaded?.error) originalStatus = <LoaderCircle size={13} className="ui-spin" aria-label="원본에서 찾는 중" />;
  else if (loaded?.error) originalStatus = <span data-tip={loaded.error}>찾을 수 없음</span>;
  else if (!originalTotal) originalStatus = '없음';
  else originalStatus = <>{originalIndex >= 0 ? count(originalIndex + 1) : '–'} / {count(originalTotal)}{loaded?.data?.more && originalTotal >= 10000 ? '+' : ''}곳</>;
  const notes: string[] = [];
  if (loaded?.data?.no_text_units) notes.push(`글자 층이 없거나 깨진 ${count(loaded.data.no_text_units)}쪽(${loaded.data.no_text_labels.join(', ')}${loaded.data.no_text_units > loaded.data.no_text_labels.length ? ' …' : ''})은 원본 찾기에 들지 않습니다. 원본 화면에서 직접 보세요.`);
  if (loaded?.data && loaded.data.total > hits.length) notes.push(`원본은 앞 ${count(hits.length)}곳까지 옮겨 갑니다(모두 ${count(loaded.data.total)}${loaded.data.more && loaded.data.total >= 10000 ? '+' : ''}곳). 더 긴 글자로 좁혀 찾으세요.`);
  if (loaded?.data?.truncated) notes.push('원본이 커서 앞부분만 읽었습니다.');
  if (loaded?.data?.basis?.legacy.length) notes.push(`원본 찾기: ${sourceBasisNote(loaded.data.basis)}.`);

  return <section className="text-find" role="search" aria-label="텍스트 찾기">
    <div className="tf-bar">
      <label className="tf-field"><Search size={15} aria-hidden="true" />
        <input ref={inputRef} value={draft} maxLength={200} aria-label="찾을 글자" placeholder="원본과 추출 결과에서 찾기" autoComplete="off" spellCheck={false}
          aria-keyshortcuts="Enter Shift+Enter Alt+Enter Escape"
          onChange={event => setDraft(event.target.value)} onKeyDown={onKey} /></label>
      <label className="tf-option" data-tip="'시험 성적서'와 '시험성적서'를 같게 봅니다(PDF 글자 층의 띄어쓰기가 다를 때)">
        <input type="checkbox" checked={query.ignoreSpaces} onChange={event => onQuery({ text: draft, ignoreSpaces: event.target.checked })} />띄어쓰기 무시</label>
      <div className="tf-side" role="group" aria-label="추출 결과에서 찾은 줄">
        <span className="tf-name">결과</span>
        <button type="button" className="plain-icon" aria-label="결과에서 이전" data-tip="이전 줄 · Shift+Enter" disabled={!result.lines.length} onClick={() => step('result', -1)}><ChevronLeft size={15} aria-hidden="true" /></button>
        <span className="tf-count ui-num" aria-live="polite" data-tip={result.occurrences ? `${count(result.occurrences)}번 나옴` : undefined}>
          {!searchable ? '–' : result.lines.length ? <>{resultIndex >= 0 ? count(resultIndex + 1) : '–'} / {count(result.lines.length)}줄</> : '없음'}</span>
        <button type="button" className="plain-icon" aria-label="결과에서 다음" data-tip="다음 줄 · Enter" disabled={!result.lines.length} onClick={() => step('result', 1)}><ChevronRight size={15} aria-hidden="true" /></button>
      </div>
      <div className="tf-side" role="group" aria-label="원본에서 찾은 곳">
        <span className="tf-name" data-tip={server ? '파서와 별개로 원본 파일에서 직접 읽은 글자에서 찾습니다' : '화면에 그린 원본에서 찾습니다'}>원본</span>
        <button type="button" className="plain-icon" aria-label="원본에서 이전" data-tip="이전 곳 · Alt+Shift+Enter" disabled={!originalCount} onClick={() => step('original', -1)}><ChevronLeft size={15} aria-hidden="true" /></button>
        <span className="tf-count ui-num" aria-live="polite">{originalStatus}</span>
        <button type="button" className="plain-icon" aria-label="원본에서 다음" data-tip="다음 곳 · Alt+Enter" disabled={!originalCount} onClick={() => step('original', 1)}><ChevronRight size={15} aria-hidden="true" /></button>
        {server && hits.length > 0 && <div className="tf-list-anchor" ref={listAnchor} onKeyDown={event => {
          if (event.key === 'Escape' && listOpen) { event.stopPropagation(); setListOpen(false); listToggle.current?.focus(); }
        }}>
          <button type="button" ref={listToggle} className="rc-list-toggle" aria-expanded={listOpen} aria-controls="tf-list" onClick={() => setListOpen(!listOpen)}>목록<ChevronDown size={14} aria-hidden="true" /></button>
          {listOpen && <ul id="tf-list" className="rc-list tf-list" aria-label="원본에서 찾은 곳 목록">
            {hits.map((hit, index) => <li key={`${hit.unit}:${hit.ref}:${index}`}><button type="button" aria-current={index === originalIndex || undefined}
              onClick={() => { toOriginal(index, true); setListOpen(false); }}>
              <span className="rc-where">{hitWhere(hit)}</span>
              <span className="rc-line-text"><Highlighted text={hit.text} query={query} /></span>
              {hit.count > 1 && <span className="rc-state">{count(hit.count)}번</span>}
            </button></li>)}
          </ul>}
        </div>}
      </div>
      <button type="button" className="plain-icon tf-close" aria-label="찾기 닫기" data-tip="닫기 · Esc" onClick={onClose}><X size={15} aria-hidden="true" /></button>
    </div>
    {current && <p className="tf-snippet"><b>{hitWhere(current)}</b><span><Highlighted text={current.text} query={query} /></span></p>}
    {notes.map(note => <p key={note} className="tf-note">{note}</p>)}
  </section>;
}
