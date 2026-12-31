import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { ArrowUpRight, BookOpenCheck, Copy, Database, GitCompareArrows, LoaderCircle, Play, Search, TextSearch } from 'lucide-react';
import { compareSearch, evaluateSearch, getSearchStatus, searchChunks } from './api/search';
import type { RankMode, SamePlace, SearchEval, SearchHit, SearchPlace, SearchResponse, SearchStatus } from './api/search';
import { getInventory, type VectorGroup, type ChunkKind } from './api/retrieval';
import { DocNumber } from './LiveDocumentView';
import { regionText } from './DocumentChunks';
import { SourceLink } from './SourceLink';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import { CHUNK_KIND, errorText, flagMeta, fmtInt } from './retrieval/shared';
import { BASIS_LABEL, KIND_SHORT, METRICS, fmtMetric } from './retrieval/eval-common';
import type { Basis } from './retrieval/eval-common';
import './search.css';
import './searchDesk.css';
import { LoadBar, Segmented } from './ui';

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

function SearchSource({place, chunk, edited, stale, onNavigate}: {
  place: SearchPlace; chunk?: SearchHit['chunk']; edited?: boolean; stale?: boolean; onNavigate: (route: WorkspaceRoute) => void;
}) {
  const region = place.regions[0];
  return <SourceLink doc={place.doc_id} seq={place.seq} format={place.format} focus={sourceRoute(place).focus}
    region={region?.page || region?.sheet ? regionText(chunk ?? place, place.format) : undefined}
    edited={edited ?? chunk?.flags.includes('edited')} stale={stale} onNavigate={onNavigate}/>;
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
      <SearchSource place={place} edited={place.flags?.includes('edited')} stale={place.is_stale} onNavigate={onNavigate}/>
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
        data-tip="문서번호·소수·수치+단위처럼 글자 그대로 맞아야 하는 조각 중 이 청크에 있는 수. 키워드와 결합 검색에서 이 수가 많은 청크를 우선합니다.">번호·수치 {hit.exact}/{hit.exact_total}</span>}
      {hit.ranks && <span className="sr-ranks ui-num">
        <span>키워드 <b>{position(hit.ranks.keyword)}</b></span>
        <span>의미 <b>{position(hit.ranks.semantic)}</b></span>
        <span>결합 <b>{position(hit.ranks.hybrid)}</b></span>
        {hit.similarity!=null && <>유사도 {hit.similarity.toFixed(3)}</>}
      </span>}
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
    <span className="sr-engine" data-tip={status.engine === 'fts5' ? '저장 청크의 SQLite 전문 검색 색인(FTS5)으로 찾습니다.' : '콘솔 PC의 SQLite에 전문 검색(FTS5)이 없어 저장 청크를 모두 훑습니다. 결과 순서는 같고 문서가 많으면 느립니다.'}>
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
      <div><h2 id="sr-eval-title"><BookOpenCheck size={19}/>평가 질문으로 재기</h2>
        <p>전체 저장 청크에서 키워드 검색만 평가합니다. 임베딩 평가는 선택한 문서를 다시 나누므로 검색 범위와 청크가 다를 수 있습니다. 질문은 <WorkspaceLink to={{ page: 'embedding' }} onNavigate={onNavigate}>임베딩 평가</WorkspaceLink>에서 고칩니다.</p></div>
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

const position = (n?:number) => n ? n+'위' : '—';
const orders: {id:RankMode; label:string}[] = [
  {id:'hybrid',label:'결합 순위'},{id:'keyword',label:'키워드 순위'},{id:'semantic',label:'의미 순위'},
];

export default function SearchWorkspace({ active, onNavigate }: { active: boolean; onNavigate: (route: WorkspaceRoute) => void }) {
  const [query, setQuery] = useState('');
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState<SearchStatus | null>(null);
  const [statusError, setStatusError] = useState('');
  const [mode,setMode] = useState<'keyword'|'compare'>('keyword');
  const [order,setOrder] = useState<RankMode>('hybrid');
  const [groups,setGroups] = useState<VectorGroup[]>();
  const [selected,setSelected] = useState('');
  const [loadError,setLoadError] = useState('');
  const [limit,setLimit] = useState(LIMIT);
  const request = useRef<AbortController|null>(null);
  const comparing = mode==='compare';
  const group = groups?.find(g=>g.id===selected);
  useEffect(() => {
    if (!active || comparing) return;
    const controller = new AbortController();
    getSearchStatus(controller.signal).then(body => { if(!controller.signal.aborted){setStatus(body); setStatusError('');} })
      .catch(reason => { if (!controller.signal.aborted) setStatusError(errorText(reason)); });
    return () => controller.abort();
  }, [active, response, comparing]);
  useEffect(()=>{
    if (!active || !comparing) return;
    const ctl = new AbortController();
    setLoadError(''); setGroups(undefined);
    getInventory(ctl.signal,'','',0,1).then(data=>{
      if (ctl.signal.aborted) return;
      const available = data.collections.filter(item=>item.state==='linked');
      setGroups(available);
      if (!available.some(item=>item.id===selected)) {
        setSelected(available.find(item=>item.storage==='milvus')?.id ?? available[0]?.id ?? '');
        setResponse(null);
      }
    }).catch(e=>{if(!ctl.signal.aborted) setLoadError(errorText(e));});
    return ()=>ctl.abort();
  },[active,comparing]);
  useEffect(()=>{
    if (!active) setBusy(false);
    return ()=>request.current?.abort();
  },[active]);
  const pattern = useMemo(() => markPattern(response?.marks ?? []), [response]);
  function clearResults() {
    request.current?.abort();
    setBusy(false); setResponse(null); setError('');
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    const text = query.trim();
    if (!text || busy || (comparing && !group)) return;
    clearResults();
    const ctl = new AbortController();
    request.current=ctl;
    setBusy(true);
    try {
      const result = comparing ? await compareSearch(selected,text,limit,ctl.signal) : await searchChunks(text,limit,ctl.signal);
      if (!ctl.signal.aborted) setResponse(result);
    } catch (reason) {
      if (!ctl.signal.aborted) setError(errorText(reason));
    } finally {
      if (!ctl.signal.aborted) setBusy(false);
    }
  }
  const hits = response?.results ?? [];
  const results = !comparing ? hits : hits.filter(hit=>(hit.ranks?.[order] ?? Infinity)<=limit)
    .sort((a,b)=>a.ranks![order]!-b.ranks![order]!);
  const times = response?.timing_ms;
  return <div className="sr-root">
    <form className="sr-controls" data-mode={mode} role="search" onSubmit={event => void submit(event)}>
      <div className="sr-intro">
        <div className="sr-title">
          <span>{comparing ? <GitCompareArrows size={24}/> : <TextSearch size={24}/>}</span>
          <div><h2>{comparing ? '검색 순위 비교' : '원문 근거 찾기'}</h2>
            <p>{comparing ? '같은 질문으로 방식별 순위와 응답 시간을 확인합니다.' : '문서번호와 수치가 맞는 청크를 먼저 찾고, 원문에서 확인합니다.'}</p></div>
        </div>
        <WorkspaceLink to={{page:'vectordb'}} onNavigate={onNavigate}><Database size={15}/>벡터 관리<ArrowUpRight size={14}/></WorkspaceLink>
      </div>
      <div className="sr-settings">
        <Segmented label="검색 방식" value={mode} options={[{id:'keyword',label:'키워드 검색'},{id:'compare',label:'세 방식 비교'}]}
          onChange={next=>{clearResults(); setMode(next);}}/>
        <span>{comparing ? '키워드 · 의미 · 결합 검색' : '전체 저장 청크 · 모델 호출 없음'}</span>
        <label>결과 수 <select className="ui-select" value={limit} onChange={e=>{clearResults();setLimit(Number(e.target.value));}}>
          {[5,10,20,50].map(n=><option key={n} value={n}>{n}개</option>)}
        </select></label>
      </div>
      {comparing && <div className="sr-scope">
        {loadError ? <span role="alert">{loadError}</span> : !groups ? <LoadBar label="컬렉션을 불러오는 중입니다."/> :
          !groups.length ? <span>현재 설정에 맞는 벡터가 없습니다. 문서별 상태와 모델 연결을 확인하세요.</span> :
          <><select className="ui-select" aria-label="비교할 컬렉션" value={selected} onChange={e=>{clearResults();setSelected(e.target.value);}}>
            {groups.map(g=><option value={g.id} key={g.id}>{g.storage==='local'?'콘솔 PC':'Milvus · '+g.db} · {g.model} · {fmtInt(g.dims)}차원 · 문서 {fmtInt(g.documents)}건 · {g.collection.startsWith('docops_') ? g.collection.slice(-6) : g.collection}</option>)}
          </select>
          <span>비교를 누르면 선택한 모델에 질문을 보내 이 컬렉션만 검색합니다.</span></>}
        {!groups?.length && <WorkspaceLink to={{page:'chunks'}} onNavigate={onNavigate}>청크 작업 열기</WorkspaceLink>}
      </div>}
      <div className="sr-bar">
        <label className="sr-input"><Search size={18} aria-hidden="true" /><span className="sr-visually-hidden">찾을 말</span>
          <input type="search" value={query} maxLength={1000} onChange={event => {clearResults();setQuery(event.target.value);}} placeholder="질문, 문서번호, 수치와 단위를 입력하세요." /></label>
        <button className="lw-btn is-primary" type="submit" disabled={busy || !query.trim() || (comparing && !group)}>
          {busy ? <LoaderCircle size={16} className="ui-spin" /> : <Search size={16} />}{comparing ? '비교' : '찾기'}
        </button>
      </div>
      {!comparing && <StatusLine status={status} error={statusError} onNavigate={onNavigate} />}
    </form>
    {!response && !error && !busy && !comparing && status?.documents===0 && <section className="sr-start">
      <div><b>저장한 청크가 없습니다</b><p>문서함에서 파싱을 마치면 키워드 검색용 청크가 자동으로 만들어집니다.</p></div>
      <WorkspaceLink to={{page:'live'}} onNavigate={onNavigate}>문서함 열기 <ArrowUpRight size={15}/></WorkspaceLink>
    </section>}
    {error && <p className="lw-message is-error" role="alert">{error}</p>}
    {response && <section className="sr-results" aria-label="검색 결과">
      {times && <div className="sr-comparison">
        <div className="sr-settings"><Segmented label="표시할 순위" options={orders} value={order} onChange={setOrder}/>
          <span>문서 {fmtInt(response.documents!)}건 · 청크 {fmtInt(response.chunks!)}개</span>
          <span className="ui-num">키워드 {times.keyword} ms · 의미 {times.semantic} ms · 전체 {times.total} ms</span>
        </div>
        <p>결합 순위는 번호·수치 일치 수를 먼저 보고, 두 검색에서 상위에 오른 근거를 우선합니다. — 표시는 해당 방식의 상위 100개 후보에 없다는 뜻입니다.</p>
      </div>}
      <p className="sr-results-head" role="status">{results.length ? <>“{response.query}” 결과 <b className="ui-num">{fmtInt(results.length)}</b>개{results.length >= limit ? ` (상위 ${limit}개)` : ''} · 같은 글은 한 결과로 접었습니다</> : <>“{response.query}”에 맞는 청크가 없습니다.</>}</p>
      {!!results.length && <ol className="sr-list">{results.map((hit, index) => <Hit key={`${hit.doc_id}:${hit.index}`} hit={hit} rank={index + 1} pattern={pattern} onNavigate={onNavigate} />)}</ol>}
    </section>}
    {!comparing && <EvalPanel onNavigate={onNavigate} />}
  </div>;
}
