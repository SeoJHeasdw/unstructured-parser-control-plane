import { useEffect, useRef, useState } from 'react';
import { Check, FileSpreadsheet, Sparkles } from 'lucide-react';
import { Segmented } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { downloadXlsx, stamp } from './api';
import { advice, mapColumns } from './governance';
import type { Advice, Column, Hit, Mapping, SourceTarget } from './governance';
import { PasteBox, useDictionary } from './shared';
import type { ShapeChoice } from './shared';
import DocumentReader from './DocumentReader';
import EntryEditor from './EntryEditor';
import type { Edit } from './EntryEditor';
import { useSources } from './useSources';
import { Passages } from './StandardsEvidence';
import { setupHint, useQueue } from './ai';
import './standards.css';

type Props = {active: boolean; onNavigate: (route: WorkspaceRoute) => void};
const PAGE = 80;

function Inspector({row, domain, connected, save, propose, onNavigate, queued, processing, allowInference}: {
  queued?: Advice | string; processing: boolean; allowInference: boolean;
  row: Column; domain: string; connected: boolean; save: (item: Column) => void;
  propose: (item: Column) => void; onNavigate: Props['onNavigate'];
}) {
  const [korean, setKorean] = useState(row.name);
  const [hint, setHint] = useState('');
  const [result, setResult] = useState<Advice>();
  const [citation, setCitation] = useState(row.citation ?? '');
  const [target, setTarget] = useState<SourceTarget | undefined>(row.target);
  const [reading,setReading] = useState<SourceTarget>();
  const [error, setError] = useState('');
  const [generating, setGenerating] = useState(false);
  const [ai, setAi] = useState(row.basis.startsWith('AI ') ? row.basis.split(' · ')[0] : '');
  const [description,setDescription] = useState(row.definition ?? '');
  const [dismissed,setDismissed] = useState<Advice | string>();
  const ticket = useRef(0);
  async function search(generate = false) {
    const id = ++ticket.current;
    setError(''); setGenerating(generate);
    if (generate) setDismissed(queued);
    try {
      const data = await advice(row, domain, hint, korean, generate, allowInference);
      if (id === ticket.current) setResult(data);
    } catch (e) { if (id === ticket.current) setError((e as Error).message); }
    finally { if (id === ticket.current) setGenerating(false); }
  }
  useEffect(() => {
    setResult(undefined);
    const timer = window.setTimeout(() => search(), 220);
    return () => { ticket.current++; window.clearTimeout(timer); };
  }, [korean, hint]);
  function cite(hit: Hit, quote?: string) {
    setTarget({source:hit.source, passage:hit.id, token:row.column, quote}); setCitation(hit.title + ' · ' + hit.location + ' (#' + hit.id + ')' + (quote ? ' “' + quote + '”' : ''));
  }
  const pending = queued !== dismissed && !row.reviewed ? queued : undefined;
  const response = result?.suggestion ? result : typeof pending === 'object' ? pending : undefined;
  const suggestion = response?.suggestion;
  const proof = response?.hits.find(h => h.id === suggestion?.id);
  const infer = allowInference && !!row.sample?.trim();
  const ready = !!result && (!!result.hits.length || infer);
  const item = {...row, name:result?.name || korean.trim(), abbr:result?.abbr ?? '', definition:description, basis:(ai ? ai + ' · ' : '') + (result?.basis ?? ''), citation, target, reviewed:true};
  const valid = !!result && !!korean.trim() && !generating;
  function changeName(name: string) {setKorean(name); if (!description) setAi('');}
  return <div className="gov-main gov-inspector">
    <div className="gov-bar"><h3>{[row.system, row.schema, row.table, row.column].filter(Boolean).join('.')}</h3>
      <span>{row.datatype}</span>{row.reviewed && <span className="std-code is-ok">검토함</span>}</div>
    {row.sample && <p className="gov-sample">표본 값　{row.sample}</p>}
    <div className="gov-form">
      <label>한글 컬럼명<input value={korean} maxLength={200} disabled={generating} placeholder="확인한 이름을 입력하세요" onChange={e => changeName(e.target.value)}/></label>
      <label>영문 컬럼명 · 사전 계산<output>{korean.trim() ? result?.abbr || '약어 확인 필요' : '—'}</output></label>
      <label className="wide">컬럼 정의<textarea rows={2} value={description} maxLength={500}
        placeholder="업무에서 이 값이 나타내는 의미" onChange={e => setDescription(e.target.value)}/></label>
    </div>
    <div className="gov-bar">{result?.candidates.map(c => <button key={c} disabled={generating} className="std-chip" onClick={() => changeName(c)}>{c}</button>)}
      {korean && result && <span>{ai && ai + ' · '}{result.basis}</span>}</div>
    {citation && <div className="gov-citation">{citation}
      {target && <button className="text-button" onClick={() => setReading(target)}>원문 대조</button>} <button className="text-button" onClick={() => {setCitation(''); setTarget(undefined);}}>해제</button></div>}
    <div className="gov-bar">
      <button className="button-primary" disabled={!valid} onClick={() => save(item)}><Check size={15}/>검토값 적용</button>
      <button className="button-secondary" disabled={!valid} onClick={() => propose(item)}>용어 등록 요청</button>
    </div>
    <div className="gov-rule"/>
    <div className="gov-bar">
      <h3>{domain || '업무'} 근거</h3>
      {domain && <input className="gov-hint" aria-label="추가 검색어" maxLength={200} value={hint} disabled={generating}
        onChange={e => setHint(e.target.value)} placeholder="검색어 추가 · 업무명, 관련 단어"/>}
      <button className="button-secondary" disabled={!connected || generating || processing || !ready} onClick={() => search(true)}>
        <Sparkles size={15}/>{generating ? '분석 중…' : 'AI 이름 제안'}</button>
    </div>
    {!domain && <p>업무 영역을 고르면 원문과 대조할 수 있습니다. <WorkspaceLink className="text-button" to={{page:'evidence'}} onNavigate={onNavigate}>자료 등록하기</WorkspaceLink></p>}
    {error && <p className="std-error" role="alert">{error}</p>}
    {typeof pending === 'string' && !error && <p className="std-error">일괄 제안 · {pending}</p>}
    {suggestion && <div className={'gov-suggestion' + (suggestion.inferred ? ' is-inferred' : '')}>
      <strong>{suggestion.inferred ? 'AI 표본 추정 · 원문 없음 · 담당자 확인 필요' : 'AI 제안 · 원문 인용'}</strong>
      <strong>{suggestion.name} · {suggestion.abbr || '약어 확인 필요'}</strong>
      {suggestion.definition && <p>{suggestion.definition}</p>}
      <p>{suggestion.reason}</p>
      {proof && <><blockquote>“{suggestion.quote}”</blockquote>
        <button className="text-button" onClick={() => setReading({source:proof.source,
          passage:proof.id,quote:suggestion.quote,token:row.column})}>인용 원문 열기</button></>}
      <button className="text-button" disabled={!proof && !suggestion.inferred} onClick={() => {
        setKorean(suggestion.name); setAi(suggestion.inferred ? 'AI 표본 추정' : 'AI 제안');
        if (suggestion.definition) setDescription(suggestion.definition);
        if (proof) cite(proof,suggestion.quote);
        else {setCitation('');setTarget(undefined);}
        setDismissed(queued);
        setResult(prev => prev && {...prev,suggestion:null});
      }}>{suggestion.inferred ? '추정값을 입력란에 넣기' : '이 이름과 근거 선택'}</button>
    </div>}
    {reading && <DocumentReader target={reading} close={() => setReading(undefined)}/>}
    {domain && result && (result.hits.length ? <Passages items={result.hits} select={cite} chosen={target?.passage} token={row.column}/> :
      <p className="std-none">일치하는 근거가 없습니다. 관련 업무명을 검색어에 넣어 보세요.</p>)}
  </div>;
}

export default function StandardsMapping({active, onNavigate}: Props) {
  const catalog = useSources(active);
  const dictionary = useDictionary(active);
  const [input, setInput] = useState<'columns'|'samples'>('columns');
  const [table, setTable] = useState('');
  const samples = input === 'samples';
  const [text, setText] = useState('');
  const [result, setResult] = useState<Mapping>();
  const [domain, setDomain] = useState('');
  const [index, setIndex] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [edit, setEdit] = useState<Edit>();
  const [open, setOpen] = useState(true);
  const [revision, setRevision] = useState(0);
  const [page, setPage] = useState(0);
  const [missingOnly,setMissingOnly] = useState(false);
  const [allowInference,setAllowInference] = useState(false);
  const selected = result?.rows[index];
  const rows = result?.rows ?? [];
  const missing = rows.flatMap((r,i) => r.name && r.abbr ? [] : [i]);
  const visible = missingOnly ? missing : rows.map((_,i) => i);
  const pageIndices = visible.slice(page*PAGE,(page+1)*PAGE);
  function filterMissing(only: boolean) {
    const first = only && !missing.includes(index) ? missing[0] : index;
    setMissingOnly(only);setIndex(first);setPage(Math.floor((only ? missing.indexOf(first) : first)/PAGE));
  }
  function move(next: number) {setPage(next);setIndex(visible[next*PAGE]);}
  const current = domain || (catalog.domains.length === 1 ? catalog.domains[0] : '');
  const ai = useQueue<Advice>(JSON.stringify([revision,current]),active);
  const processing = !!ai.progress;
  const unfinished = missing.filter(i => !rows[i].reviewed);
  const eligible = unfinished.filter(i => current || (allowInference && rows[i].sample?.trim()));
  const remaining = eligible.filter(i => !ai.items[i] || typeof ai.items[i] === 'string');
  const failures = unfinished.filter(i => typeof ai.items[i] === 'string').length;
  const proposals = unfinished.filter(i => typeof ai.items[i] === 'object').length;
  function batch() {
    ai.run(remaining,1,async ([i]) => {
      const row = rows[i];
      return {[i]:await advice(row,current,'',row.name,true,allowInference)};
    });
  }
  useEffect(() => {
    if (!domain && catalog.domains.length === 1) setDomain(catalog.domains[0]);
  }, [catalog.domains, domain]);

  async function load(shape?: ShapeChoice) {
    if (processing) return;
    if (rows.some(r => r.reviewed) && !window.confirm('다시 계산하면 검토값이 초기화됩니다. 계속할까요?')) return;
    setBusy(true); setError(''); setMessage('');
    try {
      const data = await mapColumns({text, samples, table, ...shape});
      setResult(data); setAllowInference(false); setMissingOnly(false); setIndex(0); setPage(0); setRevision(v => v + 1);
      if (!data.rows.length) setError('원천 컬럼을 읽지 못했습니다. 열을 확인해 주세요.');
      else setOpen(false);
    } catch (e) { setError((e as Error).message); }
    finally {setBusy(false);}
  }
  async function download() {
    try {
      await downloadXlsx('컬럼설계_' + stamp() + '.xlsx', [{name:'컬럼 설계',
        headers:['업무 영역','원천 시스템','원천 스키마','원천 테이블','원천 컬럼','자료형','기존 한글명','한글 컬럼명','영문 컬럼명','산출 기준','업무 근거','검토','컬럼 정의'],
        rows:rows.map(r => [current,r.system ?? "",r.schema,r.table,r.column,r.datatype,r.korean,r.name,r.abbr,r.basis,r.citation ?? '',r.reviewed ? '검토함' : '후보',r.definition ?? ''])}]);
    } catch (e) { setError((e as Error).message); }
  }
  function apply(item: Column) {
    setResult(prev => prev && {...prev,rows:prev.rows.map((r,i) => i === index ? item : r)});
    if (missingOnly && item.name && item.abbr) {
      if (missing.length === 1) filterMissing(false);
      else {
        const next = missing.filter(i => i !== index);
        const offset = Math.min(next.length-1,missing.indexOf(index));
        setIndex(next[offset]);setPage(Math.floor(offset/PAGE));
      }
    }
    setMessage(item.column + ' 검토값을 적용했습니다. Excel로 내려받아 보관하세요.');
  }
  return <div className="std-page">
    {(error || catalog.error || dictionary.error) && <p role="alert" className="std-error">{error || catalog.error || dictionary.error}</p>}
    {message && <p className="gov-success" role="status">{message}</p>}
    <section className="panel gov-panel">
      <div className="gov-bar">
        <h2>원천 컬럼 {result && <small>{rows.length.toLocaleString()}개</small>}</h2>
        <label className="std-select">업무 영역<select value={current} onChange={e => {
          if (rows.some(r => r.reviewed) && !window.confirm('영역을 바꾸면 이 표의 검토값과 근거가 초기화됩니다. 계속할까요?')) return;
          setDomain(e.target.value); setMessage(''); if (result && rows.some(r => r.reviewed)) {setResult(undefined);setOpen(true);}
        }} disabled={busy || processing || !catalog.domains.length}>
          {catalog.domains.length > 1 && <option value="">업무 영역 선택</option>}
          {!catalog.domains.length && <option value="">등록한 자료 없음</option>}
          {catalog.domains.map(d => <option key={d} value={d}>{d}</option>)}</select></label>
        <span className="std-spacer"/>
        {result && <><button className="button-secondary" onClick={() => setOpen(!open)}>{open ? '입력 접기' : '입력과 열 설정'}</button>
          <button className="button-secondary" disabled={!rows.length || busy} onClick={download}><FileSpreadsheet size={15}/>Excel 내려받기</button></>}
      </div>
      <div hidden={!open}>
        <div className="gov-bar">
          <Segmented value={input} label="입력 형식" options={[{id:'columns',label:'컬럼 목록'},{id:'samples',label:'조회 결과 행'}]}
            onChange={next => {
              if (busy || processing || next === input || (rows.some(r => r.reviewed) && !window.confirm('입력 형식을 바꾸면 검토값이 초기화됩니다. 계속할까요?'))) return;
              setInput(next); setResult(undefined); setMessage(''); setError('');
            }}/>
          {samples && <label className="std-field">테이블명<input maxLength={200} disabled={processing} value={table}
            onChange={e => {setTable(e.target.value); setResult(undefined);}} placeholder="선택 사항"/></label>}
        </div>
        <p className="gov-intro">{samples ? '첫 행에 컬럼명이 있는 조회 결과를 넣으세요. 처음 100행에서 서로 다른 표본 값을 열마다 최대 5개씩 모읍니다.' :
          '원천 컬럼명 한 열만 있어도 시작할 수 있습니다. 테이블명, 자료형, 표본 값이 있으면 함께 넣으세요.'}</p>
        <PasteBox label="원천 목록" value={text} onChange={v => {setText(v); setResult(undefined); setMessage('');}} placeholder={samples ? 'CUST_NO\tAMT\n1001\t2500' : '시스템\t테이블명\t컬럼명\t표본값\nSHOP\tORDERS\tCUST_NO\t1001, 1002'}
          materials={catalog.sources.filter(s => s.domain === current && ['xlsx','xlsm','csv','tsv'].includes(s.format))}
          start="file" shape={result} onShape={load} disabled={busy || processing}/>
        <div className="gov-bar">
          <button className="button-primary" disabled={!text.trim() || busy || processing} onClick={() => load()}>{busy ? '읽는 중…' : '사전으로 이름 찾기'}</button>
          <span>사전으로 찾은 후 AI로 이름과 정의를 제안받을 수 있습니다. 표본 열은 결과 파일에 포함하지 않습니다.</span>
        </div>
      </div>
      {selected && <div className="gov-ai">
        <div className="gov-bar">
          <strong><Sparkles size={16}/>AI 한글명·정의</strong>
          {rows.some(r => r.sample?.trim()) && <label><input type="checkbox" checked={allowInference} disabled={processing}
            onChange={e => setAllowInference(e.target.checked)}/>원문이 없으면 표본 추정 허용</label>}
          <span className="std-spacer"/>
          {processing ? <><span role="status">{ai.progress}</span><button className="button-secondary" onClick={ai.stop}>중지</button></> :
            <button className="button-secondary" disabled={!catalog.connected || !remaining.length || busy} onClick={batch}>
              미완성 {remaining.length}건 AI 일괄 제안</button>}
        </div>
        <small>{!catalog.connected ? setupHint : 'AI 실행 시 컬럼 정보와 표본 값, 검색된 근거를 한 건씩 보냅니다. 일괄 제안은 검토한 행을 건너뜁니다.'}</small>
        {(!!proposals || !!failures) && <div role="status">검토할 제안 {proposals}건 · 제안 실패 {failures}건 · 컬럼을 눌러 확인하세요.</div>}
      </div>}
      {selected && <div className="gov-layout is-mapping">
        <aside className="gov-index" aria-label="컬럼 목록">
          <div className="gov-bar">
            <button className={'std-chip' + (!missingOnly ? ' is-on' : '')} aria-pressed={!missingOnly} onClick={() => filterMissing(false)}>전체 {rows.length}</button>
            <button className={'std-chip' + (missingOnly ? ' is-on' : '')} aria-pressed={missingOnly} disabled={!missing.length}
              onClick={() => filterMissing(true)}>이름 미완성 {missing.length}</button>
          </div>
          <div className="gov-bar">검토 {rows.filter(r => r.reviewed).length} / {rows.length}
            {visible.length > PAGE && <><button className="text-button" disabled={!page} onClick={() => move(page-1)}>이전</button>
              <button className="text-button" disabled={(page+1)*PAGE >= visible.length} onClick={() => move(page+1)}>다음</button></>}
          </div>
          {pageIndices.map(i => {
            const r = rows[i], draft = ai.items[i];
            return <button key={r.line} aria-pressed={r === selected} onClick={() => {setIndex(i);setMessage('');}}>
            <small>{r.line}{samples ? '열' : '행'} · {[r.system,r.table].filter(Boolean).join('.') || r.schema || r.datatype}</small>
            <strong>{r.column}{r.reviewed && <Check aria-label="검토함" size={15}/>}</strong>
            <span>{r.name || '직접 확인'}{r.abbr && ' · ' + r.abbr}</span>
            {!r.reviewed && draft && <small className="gov-ai-result">{typeof draft === 'string' ? '제안 실패 · 직접 확인' :
              (draft.suggestion?.inferred ? 'AI 추정 · ' : 'AI 제안 · ') + draft.suggestion?.name}</small>}
          </button>;})}
        </aside>
        <Inspector key={revision + '-' + current + '-' + index + '-' + selected.column} row={selected} domain={current} connected={catalog.connected}
          queued={ai.items[index]} processing={processing} allowInference={allowInference}
          onNavigate={onNavigate} save={apply} propose={item => setEdit({mode:'add',base:dictionary.state?.terms?.fingerprint ?? null,
            entry:{line:1,name:item.name,abbr:item.abbr,description:item.definition,
              sources:[{system:item.system || '',table:item.table || '',column:item.column}]},label:(item.column + ' · ' + (item.citation || item.basis)).slice(0,120)})}/>
      </div>}
    </section>
    {edit && <EntryEditor kind="terms" edit={edit} close={() => setEdit(undefined)} done={r => {
      setEdit(undefined); setMessage('용어 후보를 보냈습니다. 승인 관리에서 요청 #' + r.batch + '을 확인하세요.');
    }}/>}
  </div>;
}
