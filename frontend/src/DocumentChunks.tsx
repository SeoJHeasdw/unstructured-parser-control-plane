import { Fragment, useEffect, useState } from 'react';
import { LoaderCircle, RefreshCw, Scissors, TriangleAlert } from 'lucide-react';
import { getDocumentChunks, rechunkDocument } from './api/live';
import type { DocChunks, LiveDoc, StoredChunk } from './api/live';
import { SourceLink } from './SourceLink';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import { flagMeta, fmtInt } from './retrieval/shared';
import { KindMark, SizeGauge, labelsOf, sizeOf } from './retrieval/chunk-outline';
import type { Label, Measure } from './retrieval/chunk-outline';
import { MarkdownView } from './MarkdownView';
import './chunkWorkspace.css';
import './documentChunks.css';
import { LoadBar } from './ui';

const PAGE = 100;
const POLLS = 40;
const SHOWN_FLAGS = ['edited', 'table-column', 'confirmed-wrong', 'unverified', 'over-limit', 'table-cut', 'table-no-header', 'caption-detached', 'image-empty'];

const flagged = (chunk: StoredChunk) => chunk.flags.includes('confirmed-wrong') || chunk.flags.includes('unverified');

/** 청크가 원본의 어디인지: 쪽·슬라이드·시트, 없으면 결과 줄. */
export function regionText(place: Pick<StoredChunk, 'line' | 'regions'> & { line_end?: number }, format: string) {
  const pages = (place.regions ?? []).flatMap(region => region.page ? [region.page] : []);
  const sheets = (place.regions ?? []).flatMap(region => region.sheet ? [region.sheet] : []);
  const range = pages.length > 1 ? `${pages[0]}–${pages[pages.length - 1]}` : `${pages[0]}`;
  if (pages.length) return ['PPTX', 'PPTM', 'PPT'].includes(format.toUpperCase()) ? `슬라이드 ${range}` : `${range}쪽`;
  if (sheets.length) return sheets.length > 1 ? `${sheets[0]} 외 ${sheets.length - 1}시트` : sheets[0];
  return !place.line_end || place.line === place.line_end ? `${place.line}줄` : `${place.line}–${place.line_end}줄`;
}

function ChunkRow({ chunk, label, scale, measure, doc, runId, stale, onNavigate }: { label: Label; scale: number; measure: Measure; chunk: StoredChunk; doc: LiveDoc; runId: string | null; stale: boolean; onNavigate?: (route: WorkspaceRoute) => void }) {
  const [open, setOpen] = useState(false);
  const region = chunk.regions?.[0];
  const focus = { line: chunk.line, page: region?.page, sheet: region?.sheet, run: runId ?? undefined };
  const flags = chunk.flags.filter(flag => SHOWN_FLAGS.includes(flag));
  const long = chunk.text.length > 360 || chunk.text.split('\n').length > 6;
  return <li className={'dc-chunk' + (chunk.flags.includes('confirmed-wrong') ? ' is-wrong' : flagged(chunk) ? ' is-open' : '')}>
    <div className="dc-meta">
      <span className="cw-no">{chunk.index + 1}</span>
      {label.title && <span className="dc-path" data-tip-overflow data-tip={label.title}>{label.title}</span>}
      <KindMark kind={chunk.kind}/>
      {!onNavigate && <span>{regionText(chunk, doc.format)}</span>}
      {flags.map(flag => <span key={flag} className={`ui-pill is-${flagMeta(flag).tone === 'bad' ? 'bad' : flagMeta(flag).tone === 'info' ? 'accent' : 'warn'}`} data-tip={flagMeta(flag).desc}>{flagMeta(flag).label}</span>)}
      <SizeGauge size={sizeOf({ refs: [], source: chunk, text: chunk.text }, measure.unit)} scale={scale} measure={measure}/>
      {onNavigate && <SourceLink doc={doc.id} seq={doc.seq} format={doc.format} focus={focus} stale={stale}
        region={region?.page || region?.sheet ? regionText(chunk, doc.format) : undefined}
        edited={chunk.flags.includes('edited')} onNavigate={onNavigate}/>}
    </div>
    <div className={'dc-text' + (long && !open ? ' is-clamped' : '')}><MarkdownView markdown={chunk.text}/></div>
    {long && <button className="dc-more" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? '접기' : '전체 보기'}</button>}
    {!!chunk.qc?.length && <ul className="dc-findings" aria-label="이 청크에 걸린 검수 지점">{chunk.qc.slice(0, 3).map((spot, index) => <li key={spot.id ?? spot.key ?? index}>
      <span className={`ui-pill is-${spot.review?.status === 'wrong' ? 'bad' : 'warn'}`}>{spot.review?.status === 'wrong' ? '틀림' : spot.review?.status === 'unclear' ? '보류' : spot.key ?? '확인 전'}</span>{spot.message}</li>)}
      {(chunk.qc_total ?? 0) > 3 && <li className="dc-findings-more">외 {(chunk.qc_total ?? 0) - 3}곳</li>}</ul>}
  </li>;
}

/** 문서 상세의 '청크' 탭: 최신 성공 실행을 저장 전략으로 나눈 청크와 걸린 검수 지점. */
export function DocumentChunks({ doc, onNavigate }: { doc: LiveDoc; onNavigate?: (route: WorkspaceRoute) => void }) {
  const [data, setData] = useState<DocChunks | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [onlyFlagged, setOnlyFlagged] = useState(false);
  const [limit, setLimit] = useState(PAGE);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined, polls = 0;
    const load = () => getDocumentChunks(doc.id, controller.signal).then(body => {
      if (controller.signal.aborted) return;
      setData(body);
      setError('');
      if (body.state === 'pending' && ++polls < POLLS) timer = window.setTimeout(load, 1500);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '청크를 불러오지 못했습니다.');
    });
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [doc.id, doc.updated_at, revision]);
  async function rechunk() {
    setBusy(true);
    try {
      setData(await rechunkDocument(doc.id));
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '청킹하지 못했습니다.');
    } finally {
      setBusy(false);
    }
  }
  const rechunkButton = (label: string) => <button className="lw-btn" onClick={() => void rechunk()} disabled={busy}>
    {busy ? <LoaderCircle size={16} className="ui-spin" /> : <RefreshCw size={16} />}{busy ? '나누는 중' : label}</button>;
  const work = onNavigate && data?.run_id && !data.is_stale && <WorkspaceLink className="lw-btn" to={{page:'chunks', doc:doc.id}} onNavigate={onNavigate}><Scissors size={16}/>편집·임베딩</WorkspaceLink>;
  const compare = onNavigate && data?.run_id && <WorkspaceLink className="lw-btn" to={{ page: 'chunking', doc: doc.id }} onNavigate={onNavigate}><Scissors size={16} />다른 전략과 비교</WorkspaceLink>;
  if (error && !data) return <section className="dc-root" aria-label="청크"><p className="lw-message is-error" role="alert">{error} <button className="lw-btn" onClick={() => setRevision(n => n + 1)}>다시 시도</button></p></section>;
  if (!data) return <section className="dc-root" aria-label="청크"><LoadBar label="청크를 불러오는 중입니다."/></section>;
  const chunks = onlyFlagged ? data.chunks.filter(flagged) : data.chunks;
  const drafts = data.chunks.map(source => ({ refs: [], source, text: source.text }));
  const labels = new Map(labelsOf(drafts).map((label, i) => [data.chunks[i].index, label]));
  const { size, unit } = data.strategy.params;
  const measure: Measure = { unit: unit === 'chars' ? 'chars' : 'tokens', limit: typeof size === 'number' ? size : undefined };
  const scale = Math.max(measure.limit ?? 0, ...drafts.map(row => sizeOf(row, measure.unit)));
  const flaggedCount = data.chunks.filter(flagged).length;
  return <section className="dc-root" aria-label="청크">
    <div className="lw-reader-head dc-head">
      <span><Scissors size={18} />{data.state === 'ready' ? <>청크 <b className="ui-num">{fmtInt(data.chunks.length)}</b>개</> : '청크'} · {data.strategy_label}
        {data.custom && <span className="ui-pill is-accent">문서별 적용</span>}
        {data.embedding && <span className="ui-pill is-ok">임베딩 {data.embedding.dims}차원</span>}
        {data.is_stale && <span className="ui-pill is-warn">이전 성공본</span>}</span>
      <span className="dc-actions">{data.state === 'ready' && !!flaggedCount && <label className="dc-toggle"><input type="checkbox" checked={onlyFlagged} onChange={event => { setOnlyFlagged(event.target.checked); setLimit(PAGE); }} />
        검수 지점이 걸린 청크만 <span className="ui-num">{flaggedCount}</span></label>}{work}{compare}{data.state === 'ready' && !data.custom && rechunkButton('다시 나누기')}</span>
    </div>
    {error && <p className="lw-message is-error" role="alert">{error}</p>}
    {data.state === 'none' ? <div className="lw-placeholder"><p>파싱이 성공하면 이 문서의 청크를 저장합니다.</p></div>
      : data.state === 'pending' ? <div className="lw-placeholder dc-pending" role="status"><p><LoaderCircle size={16} className="ui-spin" /> 최신 결과를 나누는 중입니다. 파싱을 기다리는 문서가 있으면 그 뒤에 나눕니다.</p>{rechunkButton('지금 나누기')}</div>
      : data.state === 'failed' ? <div className="lw-message is-error" role="alert"><TriangleAlert size={18} /><div><strong>청킹하지 못했습니다. 파싱 결과는 그대로입니다.</strong><p>{data.error}</p>{rechunkButton('다시 나누기')}</div></div>
      : !data.chunks.length ? <div className="lw-placeholder"><p>결과에 나눌 글이 없습니다.</p></div>
      : <>
        <ol className="dc-list">{chunks.slice(0, limit).map((chunk, i, shown) => {
          const label = labels.get(chunk.index)!;
          return <Fragment key={chunk.index}>
            {label.group && label.group !== (i ? labels.get(shown[i - 1].index)!.group : '') && <li className="dc-group">{label.group}</li>}
            <ChunkRow chunk={chunk} label={label} scale={scale} measure={measure} doc={doc} runId={data.run_id} stale={data.is_stale} onNavigate={onNavigate} />
          </Fragment>;
        })}</ol>
        {chunks.length > limit && <button className="lw-btn dc-next" onClick={() => setLimit(limit + PAGE)}>다음 {fmtInt(Math.min(PAGE, chunks.length - limit))}개 보기</button>}
      </>}
  </section>;
}
