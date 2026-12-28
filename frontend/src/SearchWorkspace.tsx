import { Fragment, useEffect, useMemo, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Copy, LoaderCircle, Play, Search } from 'lucide-react';
import { evaluateSearch, getSearchStatus, searchChunks } from './api/search';
import type { SamePlace, SearchEval, SearchHit, SearchPlace, SearchResponse, SearchStatus } from './api/search';
import type { ChunkKind } from './api/retrieval';
import { DocNumber } from './LiveDocumentView';
import { regionText } from './DocumentChunks';
import { SourceLink } from './SourceLink';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import { CHUNK_KIND, errorText, flagMeta, fmtInt } from './retrieval/shared';
import { BASIS_LABEL, KIND_SHORT, METRICS, fmtMetric } from './retrieval/eval-common';
import type { Basis } from './retrieval/eval-common';
import './search.css';
import { LoadBar } from './ui';

const LIMIT = 20;
const SHOWN_FLAGS = ['confirmed-wrong', 'unverified', 'table-cut', 'table-no-header', 'caption-detached', 'image-empty'];
const CLAMP_LINES = 8;

/** 칠할 낱말: 영문·숫자 낱말은 더 긴 영문·숫자 낱말 안에서, 숫자는 앞뒤가 숫자로 이어지는 자리에서 칠하지 않는다. */
function markPattern(marks: string[]) {
  const words = [...marks].filter(Boolean).sort((a, b) => b.length - a.length).map(word => {
    const body = word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const before = /^\d/.test(word) ? '(?<![a-z0-9.,])' : /^[a-z]/i.test(word) ? '(?<![a-z0-9])' : '';
    const after = /\d$/.test(word) ? '(?!\\d|[.,]\\d)' : /[a-z]$/i.test(word) ? '(?![a-z0-9])' : '';
    return before + body + after;
  });
  return words.length ? new RegExp(`(${words.join('|')})`, 'giu') : null;
}

function Marked({ text, pattern }: { text: string; pattern: RegExp | null }) {
  if (!pattern) return <>{text}</>;
  return <>{text.split(pattern).map((part, index) => index % 2 ? <mark key={index}>{part}</mark> : <Fragment key={index}>{part}</Fragment>)}</>;
}

/** 긴 청크는 처음 맞은 줄 바로 앞부터 보여 준다. */
function excerpt(text: string, pattern: RegExp | null) {
  const lines = text.split('\n');
  if (lines.length <= CLAMP_LINES || !pattern) return { skipped: 0, text };
  const first = lines.findIndex(line => { pattern.lastIndex = 0; return pattern.test(line); });
  const start = first > 2 ? first - 1 : 0;
  return { skipped: start, text: lines.slice(start).join('\n') };
}

const sourceRoute = (place: SearchPlace) => {
  const region = place.regions[0];
  return { page: 'live', doc: place.doc_id, review: 'source', focus: { line: place.line, page: region?.page, sheet: region?.sheet, run: place.run_id } } satisfies WorkspaceRoute;
};

function SearchSource({place, chunk, stale, onNavigate}: {
  place: SearchPlace; chunk?: SearchHit['chunk']; stale?: boolean; onNavigate: (route: WorkspaceRoute) => void;
}) {
  const region = place.regions[0];
  return <SourceLink doc={place.doc_id} seq={place.seq} format={place.format} focus={sourceRoute(place).focus}
    region={region?.page || region?.sheet ? regionText(chunk ?? place, place.format) : undefined}
    edited={chunk?.flags.includes('edited')} stale={stale} onNavigate={onNavigate}/>;
}

function SameList({ same, onNavigate }: { same: SamePlace[]; onNavigate: (route: WorkspaceRoute) => void }) {
  const files = same.filter(place => place.same_file).length;
  return <details className="sr-same">
    <summary><Copy size={14} aria-hidden="true" />같은 글 {fmtInt(same.length)}곳 더{files ? ` · 같은 원본 파일 ${fmtInt(files)}` : ''}</summary>
    <ul>{same.map(place => <li key={`${place.doc_id}:${place.index}`}>
      <span className="sr-doc">{place.name}</span>
      <span>#{place.index + 1}</span>
      <span className={'ui-pill' + (place.same_file ? ' is-accent' : '')}>{place.same_file ? '같은 원본 파일' : '다른 파일'}</span>
      {place.flags?.filter(flag => SHOWN_FLAGS.includes(flag)).map(flag =>
        <span key={flag} className={`ui-pill is-${flagMeta(flag).tone === 'bad' ? 'bad' : 'warn'}`} data-tip={flagMeta(flag).desc}>{flagMeta(flag).label}</span>)}
      <SearchSource place={place} stale={place.is_stale} onNavigate={onNavigate}/>
    </li>)}</ul>
  </details>;
}

function Hit({ hit, rank, pattern, onNavigate }: { hit: SearchHit; rank: number; pattern: RegExp | null; onNavigate: (route: WorkspaceRoute) => void }) {
  const [open, setOpen] = useState(false);
  const chunk = hit.chunk;
  const flags = chunk.flags.filter(flag => SHOWN_FLAGS.includes(flag));
  const shown = open ? { skipped: 0, text: chunk.text } : excerpt(chunk.text, pattern);
  const long = chunk.text.split('\n').length > CLAMP_LINES || chunk.text.length > 600;
  const wrong = chunk.flags.includes('confirmed-wrong'), unverified = chunk.flags.includes('unverified');
  return <li className={'sr-hit' + (wrong ? ' is-wrong' : unverified ? ' is-open' : '')}>
    <div className="sr-hit-head">
      <span className="sr-rank ui-num" aria-label={`${rank}위`}>{rank}</span>
      <WorkspaceLink className="sr-doc" to={{ page: 'live', doc: hit.doc_id, tab: 'chunks' }} onNavigate={onNavigate} data-tip="문서의 청크 탭 열기">{hit.name}</WorkspaceLink>
      <SearchSource place={hit} chunk={chunk} stale={hit.is_stale} onNavigate={onNavigate}/>
    </div>
    <div className="sr-meta">
      <span>#{chunk.index + 1}</span>
      <span>{CHUNK_KIND[chunk.kind as ChunkKind] ?? chunk.kind}</span>
      {!!chunk.heading_path?.length && <span className="sr-path" data-tip-overflow data-tip={chunk.heading_path.join(' › ')}>{chunk.heading_path.join(' › ')}</span>}
      {hit.exact_total > 0 && <span className={'ui-pill ' + (hit.exact === hit.exact_total ? 'is-ok' : hit.exact ? 'is-warn' : '')}
        data-tip="문서번호·소수·수치+단위처럼 글자 그대로 맞아야 하는 조각 중 이 청크에 있는 수. 이 수가 많은 청크가 먼저 옵니다.">번호·수치 {hit.exact}/{hit.exact_total}</span>}
      {flags.map(flag => <span key={flag} className={`ui-pill is-${flagMeta(flag).tone === 'bad' ? 'bad' : 'warn'}`} data-tip={flagMeta(flag).desc}>{flagMeta(flag).label}</span>)}
    </div>
    <pre className={'sr-text' + (long && !open ? ' is-clamped' : '')}>{shown.skipped > 0 && <span className="sr-skip">⋯ 앞 {fmtInt(shown.skipped)}줄{'\n'}</span>}<Marked text={shown.text} pattern={pattern} /></pre>
    {long && <button className="sr-more" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? '접기' : '청크 전체 보기'}</button>}
    {!!chunk.qc?.length && <ul className="sr-findings" aria-label="이 청크에 걸린 검수 지점">{chunk.qc.slice(0, 3).map((spot, index) => <li key={spot.id ?? spot.key ?? index}>
      <span className={`ui-pill is-${spot.review?.status === 'wrong' ? 'bad' : 'warn'}`}>{spot.review?.status === 'wrong' ? '틀림' : spot.review?.status === 'unclear' ? '보류' : spot.key ?? '확인 전'}</span>{spot.message}</li>)}
      {(chunk.qc_total ?? 0) > 3 && <li className="sr-findings-more">외 {fmtInt((chunk.qc_total ?? 0) - 3)}곳</li>}</ul>}
    {!!hit.same.length && <SameList same={hit.same} onNavigate={onNavigate} />}
  </li>;
}

function StatusLine({ status, error, onNavigate }: { onNavigate:(route:WorkspaceRoute)=>void; status: SearchStatus | null; error: string }) {
  if (error) return <p className="sr-status is-error" role="alert">{error}</p>;
  if (!status) return <LoadBar label="색인 상태를 불러오는 중입니다."/>;
  const parts: ReactNode[] = [<>문서 <b className="ui-num">{fmtInt(status.documents)}</b>개</>, <>청크 <b className="ui-num">{fmtInt(status.chunks)}</b>개</>];
  if (status.pending) parts.push(<>나누기 전 <b className="ui-num">{fmtInt(status.pending)}</b>개</>);
  if (status.failed) parts.push(<span className="is-bad">청킹 실패 <b className="ui-num">{fmtInt(status.failed)}</b>개</span>);
  return <p className="sr-status">
    {parts.map((part, index) => <Fragment key={index}>{index > 0 && ' · '}{part}</Fragment>)}
    <span className="sr-engine" data-tip={status.engine === 'fts5' ? '저장 청크의 SQLite 전문 검색 색인(FTS5)으로 찾습니다.' : '이 PC의 SQLite에 전문 검색(FTS5)이 없어 저장 청크를 모두 훑습니다. 결과 순서는 같고 문서가 많으면 느립니다.'}>
      키워드 검색{status.engine === 'scan' ? ' · 전체 훑기' : ''}</span>
    <WorkspaceLink className="sr-note" to={{page:'vectordb',vectorTab:'semantic'}} onNavigate={onNavigate}>벡터 DB에서 의미 검색</WorkspaceLink>
  </p>;
}

function placeLabel(place: SearchPlace | null) {
  return place ? <><DocNumber seq={place.seq} />{place.name} · {regionText(place, place.format)}</> : '—';
}

function EvalPanel({ onNavigate }: { onNavigate: (route: WorkspaceRoute) => void }) {
  const [result, setResult] = useState<SearchEval | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [basis, setBasis] = useState<Basis>('doc');
  async function run() {
    setBusy(true);
    try {
      setResult(await evaluateSearch());
      setError('');
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }
  const counted = result ? result.questions.length : 0;
  const rows = result ? result.questions.filter(row => basis === 'doc' || row.span) : [];
  return <section className="sr-eval" aria-labelledby="sr-eval-title">
    <div className="sr-eval-head">
      <div><h2 id="sr-eval-title">평가 질문으로 재기</h2>
        <p>임베딩 평가의 평가 질문으로 키워드 검색의 순위를 잽니다. 같은 잣대(정답 문서·정답 구절)라 임베딩 결과와 견줄 수 있습니다. 질문은 <WorkspaceLink to={{ page: 'embedding' }} onNavigate={onNavigate}>임베딩 평가</WorkspaceLink>에서 고칩니다.</p></div>
      <button className="lw-btn" onClick={() => void run()} disabled={busy}>{busy ? <LoaderCircle size={16} className="ui-spin" /> : <Play size={16} />}{busy ? '재는 중' : result ? '다시 재기' : '재기'}</button>
    </div>
    {error && <p className="lw-message is-error" role="alert">{error}</p>}
    {result && !counted && <p className="lw-message is-neutral">{result.total ? '색인된 문서를 가리키는 평가 질문이 없습니다.' : '평가 질문이 없습니다.'}{result.skipped.no_document ? ` 문서를 찾을 수 없는 질문 ${fmtInt(result.skipped.no_document)}개` : ''}{result.skipped.not_indexed ? ` · 아직 나누지 않은 문서의 질문 ${fmtInt(result.skipped.not_indexed)}개` : ''}</p>}
    {result && !!counted && <>
      <table className="sr-metrics">
        <caption className="sr-visually-hidden">키워드 검색 정확도</caption>
        <thead><tr><th scope="col">채점 기준</th><th scope="col">질문</th>{METRICS.map(metric => <th key={metric.key} scope="col">{metric.label}</th>)}</tr></thead>
        <tbody>{(['doc', 'span'] as Basis[]).map(key => <tr key={key}><th scope="row">{BASIS_LABEL[key]}</th>
          <td className="ui-num">{fmtInt(key === 'doc' ? counted : result.span_questions)}</td>
          {METRICS.map(metric => <td key={metric.key} className="ui-num">{fmtMetric(metric.key, result[key]?.[metric.key])}</td>)}</tr>)}</tbody>
      </table>
      <p className="sr-eval-note">질문 {fmtInt(result.total)}개 중 {fmtInt(counted)}개를 쟀습니다.
        {result.skipped.no_document ? ` 문서를 찾을 수 없는 질문 ${fmtInt(result.skipped.no_document)}개(예시 문서 포함),` : ''}
        {result.skipped.not_indexed ? ` 아직 나누지 않은 문서의 질문 ${fmtInt(result.skipped.not_indexed)}개는 뺐습니다.` : ''}
        {result.phrase_missing ? ` 정답 문구가 문서 청크에 없는 질문 ${fmtInt(result.phrase_missing)}개는 정답 구절 0점으로 셉니다.` : ''}
        {' '}같은 글로 접힌 결과는 그 안에 정답 문서가 있으면 맞힌 것으로 봅니다.</p>
      <div className="sr-eval-bar"><span>질문별 순위</span>
        <div role="group" aria-label="채점 기준" className="sr-basis">{(['doc', 'span'] as Basis[]).map(key => <button key={key} aria-pressed={basis === key} onClick={() => setBasis(key)}>{BASIS_LABEL[key]}</button>)}</div></div>
      <ol className="sr-eval-rows">{rows.map(row => {
        const metric = basis === 'doc' ? row.doc : row.span;
        const rank = metric?.rank ?? null;
        return <li key={row.id} className={rank === null || rank > 5 ? 'is-miss' : rank === 1 ? 'is-first' : ''}>
          <span className="sr-eval-rank ui-num" data-tip={rank === null ? '상위 10개 안에 없음' : `${rank}위`}>{rank === null ? '10+' : rank}</span>
          <span className="sr-eval-q"><b>{row.question}</b><small>{KIND_SHORT[row.kind] ?? row.kind}{row.answer ? ` · 정답 문구 "${row.answer}"` : ''}{row.phrase_found === false ? ' · 문서에 이 문구가 없음' : ''}</small></span>
          <span className="sr-eval-top">{row.top ? <WorkspaceLink to={sourceRoute(row.top)} onNavigate={onNavigate} data-tip="1위 결과를 원문에서 보기">{placeLabel(row.top)}</WorkspaceLink> : '결과 없음'}</span>
        </li>;
      })}</ol>
    </>}
  </section>;
}

/** 저장 청크의 키워드 검색 시험: 질문을 넣고, 결과 청크에서 원문 위치로 간다. */
export default function SearchWorkspace({ active, onNavigate }: { active: boolean; onNavigate: (route: WorkspaceRoute) => void }) {
  const [query, setQuery] = useState('');
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState<SearchStatus | null>(null);
  const [statusError, setStatusError] = useState('');
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    getSearchStatus(controller.signal).then(body => { setStatus(body); setStatusError(''); })
      .catch(reason => { if (!controller.signal.aborted) setStatusError(errorText(reason)); });
    return () => controller.abort();
  }, [active, response]);
  const pattern = useMemo(() => markPattern(response?.marks ?? []), [response]);
  async function submit(event: FormEvent) {
    event.preventDefault();
    const text = query.trim();
    if (!text) return;
    setBusy(true);
    try {
      setResponse(await searchChunks(text, LIMIT));
      setError('');
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }
  return <div className="sr-root">
    <form className="sr-bar" role="search" onSubmit={event => void submit(event)}>
      <label className="sr-input"><Search size={18} aria-hidden="true" /><span className="sr-visually-hidden">찾을 말</span>
        <input type="search" value={query} maxLength={1000} onChange={event => setQuery(event.target.value)} placeholder="질문이나 낱말을 넣으세요. 문서번호·수치는 글자 그대로 맞은 청크가 먼저 나옵니다." /></label>
      <button className="lw-btn is-primary" type="submit" disabled={busy || !query.trim()}>{busy ? <LoaderCircle size={16} className="ui-spin" /> : <Search size={16} />}찾기</button>
    </form>
    <StatusLine status={status} error={statusError} onNavigate={onNavigate} />
    {error && <p className="lw-message is-error" role="alert">{error}</p>}
    {response && <section className="sr-results" aria-label="검색 결과">
      <p className="sr-results-head" role="status">{response.results.length ? <>“{response.query}” 결과 <b className="ui-num">{fmtInt(response.results.length)}</b>개{response.results.length >= LIMIT ? ` (상위 ${LIMIT}개)` : ''} · 같은 글은 한 결과로 접었습니다</> : <>“{response.query}”에 맞는 청크가 없습니다.</>}</p>
      {!!response.results.length && <ol className="sr-list">{response.results.map((hit, index) => <Hit key={`${hit.doc_id}:${hit.index}`} hit={hit} rank={index + 1} pattern={pattern} onNavigate={onNavigate} />)}</ol>}
    </section>}
    <EvalPanel onNavigate={onNavigate} />
  </div>;
}
