import { useEffect, useRef, useState } from 'react';
import { Check, Sparkles } from 'lucide-react';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { advice } from './governance';
import type { Advice, Column, Hit, SourceTarget } from './governance';
import DocumentReader from './DocumentReader';
import { Passages } from './StandardsEvidence';

export default function ColumnInspector({row, domain, connected, save, onNavigate, processing, allowInference}: {
  processing: boolean; allowInference: boolean;
  row: Column; domain: string; connected: boolean; save: (item: Column) => void;
  onNavigate: (route: WorkspaceRoute) => void;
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

  const ticket = useRef(0);
  async function search(generate = false) {
    const id = ++ticket.current;
    setError(''); setGenerating(generate);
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
  const suggestion = result?.suggestion;
  const proof = result?.hits.find(h => h.id === suggestion?.id);
  const infer = allowInference;
  const ready = !!result && (!!result.hits.length || infer);
  const item = {...row, name:result?.name || korean.trim(), abbr:result?.abbr ?? '', definition:description, basis:(ai ? ai + ' · ' : '') + (result?.basis ?? ''), citation, target, reviewed:true};
  const valid = !processing && !!result && !!korean.trim() && !generating;
  function changeName(name: string) {setKorean(name); setAi(''); setTarget(undefined); setCitation('');}
  return <div className="gov-main gov-inspector">
    <div className="gov-bar"><h3>{[row.system, row.schema, row.table, row.column].filter(Boolean).join('.')}</h3>
      <span>{row.datatype}</span>{row.reviewed && <span className="std-code is-ok">검토함</span>}</div>
    {row.sample && <p className="gov-sample">표본 값　{row.sample}</p>}
    <div className="gov-form">
      <label>한글 컬럼명<input value={korean} maxLength={200} disabled={generating} placeholder="확인한 이름을 입력하세요" onChange={e => changeName(e.target.value)}/></label>
      <label>영문 컬럼명 · 사전 계산<output>{korean.trim() ? result?.abbr || '약어 확인 필요' : '—'}</output></label>
      <label className="wide">컬럼 정의<textarea rows={2} value={description} maxLength={4000}
        placeholder="업무에서 이 값이 나타내는 의미" onChange={e => setDescription(e.target.value)}/></label>
    </div>
    <div className="gov-bar">{result?.candidates.map(c => <button key={c} disabled={generating} className="std-chip" onClick={() => changeName(c)}>{c}</button>)}
      {korean && result && <span>{ai && ai + ' · '}{result.basis}</span>}</div>
    {citation && <div className="gov-citation">{citation}
      {target && <button className="text-button" onClick={() => setReading(target)}>원문 대조</button>} <button className="text-button" onClick={() => {setCitation(''); setTarget(undefined);}}>해제</button></div>}
    <div className="gov-bar">
      <button className="button-primary" disabled={!valid} onClick={() => save(item)}><Check size={15}/>검토값 적용</button>
    </div>
    <div className="gov-rule"/>
    <div className="gov-bar">
      <h3>{domain || '업무'} 근거</h3>
      {domain && <input className="gov-hint" aria-label="추가 검색어" maxLength={200} value={hint} disabled={generating}
        onChange={e => setHint(e.target.value)} placeholder="검색어 추가 · 업무명, 관련 단어"/>}
      {connected && <button className="button-secondary" disabled={generating || processing || !ready} onClick={() => search(true)}>
        <Sparkles size={15}/>{generating ? '분석 중…' : 'AI 이름 제안'}</button>}
    </div>
    {!domain && <p>업무 영역을 고르면 원문과 대조할 수 있습니다. <WorkspaceLink className="text-button" to={{page:'evidence'}} onNavigate={onNavigate}>자료 등록하기</WorkspaceLink></p>}
    {error && <p className="std-error" role="alert">{error}</p>}

    {suggestion && <div className={'gov-suggestion' + (suggestion.inferred ? ' is-inferred' : '')}>
      <strong>{suggestion.inferred ? (suggestion.inference || 'AI 표본 추정')+' · 원문 없음 · 담당자 확인 필요' : 'AI 제안 · 원문 인용'}</strong>
      <strong>{suggestion.name} · {suggestion.abbr || '약어 확인 필요'}</strong>
      {suggestion.definition && <p>{suggestion.definition}</p>}
      <p>{suggestion.reason}</p>
      {proof && <><blockquote>“{suggestion.quote}”</blockquote>
        <button className="text-button" onClick={() => setReading({source:proof.source,
          passage:proof.id,quote:suggestion.quote,token:row.column})}>인용 원문 열기</button></>}
      <button className="text-button" disabled={!proof && !suggestion.inferred} onClick={() => {
        setKorean(suggestion.name); setAi(suggestion.inferred ? suggestion.inference || 'AI 표본 추정' : 'AI 제안');
        if (suggestion.definition) setDescription(suggestion.definition);
        if (proof) cite(proof,suggestion.quote);
        else {setCitation('');setTarget(undefined);}

        setResult(prev => prev && {...prev,suggestion:null});
      }}>{suggestion.inferred ? '추정값을 입력란에 넣기' : '이 이름과 근거 선택'}</button>
    </div>}
    {reading && <DocumentReader target={reading} close={() => setReading(undefined)}/>}
    {domain && result && (result.hits.length ? <Passages items={result.hits} select={cite} chosen={target?.passage} token={row.column}/> :
      <p className="std-none">일치하는 근거가 없습니다. 관련 업무명을 검색어에 넣어 보세요.</p>)}
  </div>;
}
