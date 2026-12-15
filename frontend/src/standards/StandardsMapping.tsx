import { useEffect, useMemo, useRef, useState } from 'react';
import { Check, FileSpreadsheet, Plus, RefreshCw, Search, Sparkles, X } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { rememberedName, rememberName, RequestError, savedAt } from './api';
import type { Column, SourceTarget } from './governance';
import ColumnInspector from './ColumnInspector';
import DocumentReader from './DocumentReader';
import DesignGrid, { extraColumns } from './DesignGrid';
import ColumnFilter, { FilterSummary } from './ColumnFilter';
import { decodeRules, encodeRules } from './columnFilters';
import type { FilterSource } from './columnFilters';
import DesignImport from './DesignImport';
import * as api from './designs';
import type { Design, Edit, Filter, Page, Row } from './designs';
import { useSources } from './useSources';
import { setupHint } from './ai';
import { Transfer } from './Transfer';
import './standards.css';
import './designs.css';

type Props = {active:boolean; onNavigate:(route: WorkspaceRoute)=>void};
const DESIGN_LABELS:Record<string,string> = {column:'원천 컬럼', state:'상태', name:'용어', definition:'용어 설명', abbr:'영문 컬럼명 / 약어', domain:'도메인',
  system:'원천 시스템', table:'원천 테이블', ...Object.fromEntries(extraColumns)};

export default function StandardsMapping({active,onNavigate}:Props) {
  const catalog = useSources(active);
  const [sheets,setSheets] = useState<Design[]>([]);
  const [data,setData] = useState<Page>();
  const [samples,setSamples] = useState<Record<number,string>>({});
  const [importing,setImporting] = useState(false);
  const [filter,setFilter] = useState<Filter>(api.emptyFilter);
  const [page,setPage] = useState(0);
  const [refresh,setRefresh] = useState(0);
  const [selection,setSelection] = useState<number[]>([]);
  const [loading,setLoading] = useState(false), [busy,setBusy] = useState(false);
  const [cell,setCell] = useState(false);
  const [message,setMessage] = useState(''), [error,setError] = useState('');
  const [batch,setBatch] = useState<number>();
  const [detail,setDetail] = useState<Row>();
  const [reading,setReading] = useState<SourceTarget>();
  const [by,setBy] = useState(rememberedName), [note,setNote] = useState('');
  const [request,setRequest] = useState<'selected'|'filtered'>();
  const [allow,setAllow] = useState(false);
  const [progress,setProgress] = useState<{done:number;total:number}>();
  const [stale,setStale] = useState(false);
  const stop = useRef(false);
  const sheet=data?.design, id=sheet?.id;
  const locked = busy || !!progress || cell || loading;
  const current = useRef({sheet,locked,detail,request,importing,selection});
  current.current = {sheet,locked,detail,request,importing,selection};
  const selected = (data?.rows ?? []).filter(r=>selection.includes(r.line));
  const drafts = selected.filter(r=>r.draft);
  const ready = selected.filter(api.canSubmit);
  const hasSamples = Object.keys(samples).length > 0;
  const [wanted,setWanted] = useState<number>();
  const serial = useRef(0);
  useEffect(()=>{
    if (!active) return;
    let live=true, running=false;
    async function poll() {
      if (running || document.hidden) return;
      running=true;
      try {
        const list=await api.list();
        if (!live || !Array.isArray(list)) return;
        setSheets(list);
        const now=current.current;
        const next=list.find(d=>d.id===now.sheet?.id);
        if (next && now.sheet && next.revision > now.sheet.revision) {
          if (now.locked || now.detail || now.request || now.importing || now.selection.length) setStale(true);
          else setRefresh(n=>n+1);
        }
      } catch(e) {if(live)setError((e as Error).message);}
      finally {running=false;}
    }
    poll();
    const timer=window.setInterval(poll,10000);
    document.addEventListener('visibilitychange',poll);
    return ()=>{live=false;stop.current=true;window.clearInterval(timer);document.removeEventListener('visibilitychange',poll);};
  },[active]);
  useEffect(()=>{
    if (!wanted || !active) return;
    const key=++serial.current;
    setLoading(true);
    const timer=window.setTimeout(()=>{
      api.load(wanted,filter,page).then(result=>{
        if (key!==serial.current) return;
        if (page && !result.rows.length) {setPage(0);return;}
        setData(result);setStale(false);setSelection([]);
      },e=>{if(key===serial.current)setError(e.message);}).finally(()=>{if(key===serial.current)setLoading(false);});
    },filter.q ? 180 : 0);
    return ()=>{serial.current++;window.clearTimeout(timer);};
  },[active,wanted,filter,page,refresh]);
  function clear() { setMessage('');setError('');setBatch(undefined); }
  function reset() {
    clear();setPage(0);setSelection([]);setFilter(api.emptyFilter);setDetail(undefined);
    setStale(false);setAllow(false);setImporting(false);setSamples({});
  }
  function switchTo(next:number) {
    if(next===id && !importing) return;
    reset();setData(undefined);setWanted(next || undefined);setRefresh(n=>n+1);
  }
  function created(result:Page,values:Record<number,string>) {
    reset();setData(result);setSamples(values);setWanted(result.design.id);
    setSheets(prev=>[result.design,...prev.filter(d=>d.id!==result.design.id)]);
  }
  function reload() {setRefresh(n=>n+1);}
  function change(patch:Partial<Filter>) {setPage(0);setSelection([]);setFilter({...filter,...patch});}
  const rules = useMemo(()=>decodeRules(filter.column_filter),[filter.column_filter]);
  const filters = useMemo<FilterSource|undefined>(()=>id ? {rules,
    change:next=>{setPage(0);setSelection([]);setFilter(now=>({...now,column_filter:encodeRules(next)}));},
    choices:(column,valueQuery)=>api.choices(id,filter,column,valueQuery)} : undefined,[id,rules,filter]);
  async function save(edits:Edit[]) {
    if (!id || busy) return false;
    clear();setBusy(true);
    try {
      await api.save(id,edits);
      setDetail(undefined);reload();
      return true;
    } catch(e) {setError((e as Error).message);return false;}
    finally {setBusy(false);}
  }
  function applyInspector(item:Column) {
    if (!detail) return;
    save([{line:detail.line,version:detail.version,values:{name:item.name,abbr:item.name===detail.name ? detail.abbr : item.abbr,definition:item.definition ?? ''},
      target:item.target,clear_target:!item.target,inference:item.basis.match(/^AI (표본|컬럼명) 추정/)?.[0]}]);
  }
  function accept(rows:Row[]) {
    save(rows.map(r=>({line:r.line,version:r.version,accept:true})));
  }
  async function submit() {
    if (!sheet || !data || busy) return;
    setBusy(true);clear();
    try {
      const scope=request==='selected' ? {lines:ready.map(r=>r.line)} : {filters:filter,count:data.ready};
      const result=await api.apply(sheet.id,sheet.revision,by,note,scope);
      rememberName(by);setBatch(result.batch);setNote('');setRequest(undefined);
      setMessage('용어 '+result.count.toLocaleString()+'건을 신청했습니다.');reload();
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  async function generate() {
    if (!sheet || busy) return;
    stop.current=false;clear();setBusy(true);
    try {
      const targets=(await api.targets(sheet.id,filter)).filter(row=>(!selection.length || selection.includes(row.line))
        && (sheet.area || allow));
      if (!targets.length) {setMessage('선택한 범위에서 AI로 보완할 미검토 행이 없습니다.');return;}
      let done=0,failed=0,first='',index=0;
      setProgress({done,total:targets.length});
      async function worker() {
        while (!stop.current && index<targets.length) {
          const target=targets[index++];
          try {await api.suggest(sheet!.id,target,samples[target.line] || '',allow);}
          catch(e) {
            failed++;
            first ||= target.line+'행 · '+(e as Error).message;
            if (!(e instanceof RequestError) || e.status!==422) stop.current=true;
          }
          setProgress({done:++done,total:targets.length});
        }
      }
      await Promise.all([worker(),worker()]);
      setMessage((stop.current?'중지 · ':'')+'AI 초안 '+(done-failed)+'건 · 제안 실패 '+failed+'건'+(first?' · '+first:''));
      reload();
    } catch(e) {setError((e as Error).message);}
    finally {setProgress(undefined);setBusy(false);}
  }
  const pages=Math.max(1,Math.ceil((data?.matched ?? 0)/api.pageSize));
  const count=request==='selected'?ready.length:(data?.ready ?? 0);
  return <div className="std-page design-page">
    <div className="gov-bar design-top">
      <h2>공유 작업표</h2>
      <select aria-label="공유 작업표" value={importing?'':wanted ?? ''} disabled={locked || !!request || !!detail}
        onChange={e=>switchTo(Number(e.target.value))}>
        <option value="">{sheets.length?'작업표 선택 · '+sheets.length+'개':'새 작업표'}</option>
        {sheets.map(d=><option key={d.id} value={d.id}>#{d.id} {d.label} · {d.total.toLocaleString()}행 · {savedAt(d.created)}</option>)}
      </select>
      {sheet && !importing && <span>{sheet.area || '사전만 사용'} · {sheet.total.toLocaleString()}행</span>}
      <span className="std-spacer"/>
      <span className="design-sync">10초마다 변경 확인</span>
      {sheet && !importing && <><a className="button-secondary" href={api.excel(sheet.id)}><FileSpreadsheet size={15}/>Excel 내려받기</a>
        <button className="button-secondary" disabled={locked} onClick={()=>{clear();setImporting(true);}}><Plus size={15}/>새 작업표</button></>}
    </div>
    {(error || catalog.error) && !request && !detail && <p className="std-error" role="alert">{error || catalog.error}</p>}
    {message && <div className="gov-success" role="status">{message}
      {batch && <WorkspaceLink className="text-button" to={{page:'candidates',batch}} onNavigate={onNavigate}>신청 #{batch} 보기</WorkspaceLink>}
      <button className="button-quiet" aria-label="알림 닫기" onClick={clear}><X size={15}/></button></div>}
    {stale && <div className="std-note is-warn">팀원이 이 작업표를 변경했습니다. <button className="text-button" disabled={locked} onClick={reload}>최신 값 불러오기</button></div>}
    {!data && !wanted && sheets.length>0 && <section className="design-recent" aria-label="최근 작업표">
      <strong>최근 작업표</strong>
      {sheets.slice(0,3).map(d=><button key={d.id} onClick={()=>switchTo(d.id)} title={d.label}>
        <FileSpreadsheet size={15}/><b>{d.label}</b><span>{d.total.toLocaleString()}행 · {savedAt(d.created).slice(5)}</span>
      </button>)}
    </section>}
    {(!data || importing) && (wanted && !importing ? <p role="status">{loading?'작업표 읽는 중…':'작업표를 열지 못했습니다.'}</p> :
      <DesignImport sources={catalog.sources} domains={catalog.domains} done={created} cancel={id?()=>setImporting(false):undefined}/>)}
    {data && sheet && !importing && <section className="panel design-sheet">
      <div className="design-filters">
        <label className="search-box"><Search size={16}/><input type="search" aria-label="컬럼 검색" value={filter.q}
          disabled={cell || busy} maxLength={200} placeholder="테이블, 컬럼, 용어, 설명 검색" onChange={e=>change({q:e.target.value})}/></label>
        <select aria-label="원천 시스템 필터" disabled={cell || busy} value={filter.system} onChange={e=>change({system:e.target.value})}>
          <option value="">전체 시스템</option>
          {Object.entries(data.systems).map(([key,n])=><option value={key} key={key}>{key} · {n.toLocaleString()}</option>)}
        </select>
        <select aria-label="처리 상태" disabled={cell || busy} value={filter.state} onChange={e=>change({state:e.target.value})}>
          <option value="">모든 상태</option>
          {Object.entries(api.states).map(([key,label])=><option key={key} value={key}>{label} · {(data.counts[key as Row['state']] ?? 0).toLocaleString()}</option>)}
        </select>
        <button className="button-quiet" aria-label="작업표 새로고침" disabled={locked} onClick={()=>{clear();reload();}}><RefreshCw size={15}/></button>
        <span className="std-spacer"/>
        {drafts.length>0 && <button className="button-secondary" disabled={locked} onClick={()=>accept(drafts)}><Check size={15}/>초안 {drafts.length}건 적용</button>}
        <button className="button-secondary" disabled={locked || !catalog.connected || (!sheet.area && !allow)}
          title={!catalog.connected ? setupHint : '미검토 행 중 용어, 약어 또는 설명이 비어 있는 행만 처리합니다.'} onClick={generate}>
          <Sparkles size={15}/>{selection.length?'선택 행':'검색 결과'} AI 제안</button>
        <button className="button-primary" disabled={locked || stale || (selection.length?(!ready.length || !!drafts.length):!data.ready)}
          onClick={()=>{clear();setRequest(selection.length?'selected':'filtered');}}>
          {selection.length?'선택 '+ready.length+'건':'신청 가능 '+data.ready.toLocaleString()+'건'} 용어 신청</button>
      </div>
      <div className="design-info">
        <strong>{loading?'조회 중…':data.matched.toLocaleString()+'행'}</strong>
        {cell ? 'Enter 저장 · Tab 다음 칸 · Esc 취소' : '두 번 클릭 또는 F2로 편집 · Excel 범위 붙여넣기 · 원천 컬럼을 눌러 근거 확인'}
        <span className="std-spacer"/>
        {!catalog.connected ? <span>{setupHint}</span> :
          <label><input type="checkbox" disabled={locked} checked={allow} onChange={e=>setAllow(e.target.checked)}/>
            원문이 없으면 {hasSamples?'컬럼명·표본 추정 허용':'컬럼명 추정 허용'}</label>}
      </div>
      {progress && <div className="design-progress"><Transfer value={{stage:progress.done+' / '+progress.total+'건 처리',percent:Math.floor(progress.done*100/progress.total)}}/>
        <button className="button-secondary" onClick={()=>{stop.current=true;}}>중지</button></div>}
      <FilterSummary rules={rules} labels={DESIGN_LABELS} show={(column,value)=>column==='state'?api.states[value as Row['state']] ?? value:value}
        change={next=>filters?.change(next)}/>
      {data.rows.length ? <DesignGrid key={[sheet.id,page,filter.q,filter.state,filter.system,filter.column_filter].join('|')} filters={filters} rows={data.rows} selected={selection}
        select={setSelection} disabled={loading || busy} editing={setCell} save={save} error={setError} detail={row=>{clear();setDetail(row);}}/> :
        <p className="std-none">조건에 맞는 컬럼이 없습니다. <button className="text-button" onClick={()=>change(api.emptyFilter)}>필터 지우기</button></p>}
      <div className="design-footer">
        {selection.length ? <button className="text-button" disabled={locked} onClick={()=>setSelection([])}>{selection.length}행 선택 해제</button> :
          <span>페이지당 {api.pageSize}행</span>}
        {(['missing','ai','pending','rejected'] as const).map(key=>!!data.counts[key] && <button className="text-button" key={key} disabled={locked}
          onClick={()=>change({state:filter.state===key?'':key})}>{api.states[key]} {data.counts[key]?.toLocaleString()}</button>)}
        <span className="std-spacer"/>
        <button className="button-secondary" disabled={locked || !page} onClick={()=>setPage(page-1)}>이전</button>
        <form key={page} onSubmit={e=>{e.preventDefault();const value=Number(new FormData(e.currentTarget).get('page'));if(value>=1 && value<=pages)setPage(value-1);}}>
          <input name="page" aria-label="페이지 이동" type="number" required min={1} max={pages} disabled={locked} defaultValue={page+1}/> / {pages.toLocaleString()}</form>
        <button className="button-secondary" disabled={locked || page+1>=pages} onClick={()=>setPage(page+1)}>다음</button>
      </div>
    </section>}
    {active && request && sheet && <Modal open title="용어 일괄 신청" onClose={()=>{if(!busy)setRequest(undefined);}}
      footer={<div className="std-dialog-foot"><button className="button-quiet" disabled={busy} onClick={()=>setRequest(undefined)}>취소</button>
        <button className="button-primary" disabled={busy || !by.trim() || stale} onClick={submit}>{count.toLocaleString()}행 신청하기</button></div>}>
      <div className="gov-form"><p className="wide">{sheet.label} · {request==='filtered'?'다른 페이지를 포함한 검색 결과 중 신청 가능':'직접 선택한'} {count.toLocaleString()}행입니다.
        같은 용어·약어·도메인의 원천을 묶어 거버넌스팀에 보냅니다. 기존 용어의 원천과 설명이 바뀔 수 있습니다.</p>
        <label className="wide">요청자<input maxLength={40} value={by} onChange={e=>setBy(e.target.value)}/></label>
        <label className="wide">신청 사유<input maxLength={120} value={note} onChange={e=>setNote(e.target.value)}/></label>
        {(error || stale) && <p className="std-error wide" role="alert">{error || '작업표가 변경됐습니다. 닫고 최신 값을 확인하세요.'}</p>}</div>
    </Modal>}
    {active && detail && sheet && <Modal open size="lg" title={detail.column+' · '+api.states[detail.state]} onClose={()=>{if(!busy)setDetail(undefined);}}>
      {error && <p className="std-error" role="alert">{error}</p>}
      {detail.note && <p className="std-note">검토 의견 · {detail.note}</p>}
      {detail.draft ? <div className={'gov-suggestion'+(detail.draft.target?'':' is-inferred')}>
        <strong>{detail.draft.basis}{!detail.draft.target && ' · 원문 없음 · 담당자 확인 필요'} · {detail.draft.name} / {detail.draft.abbr || '약어 확인 필요'}</strong>
        <p>{detail.draft.definition}</p><p>{detail.draft.reason}</p>
        <p>기존 값 · {detail.name} {detail.abbr} {detail.definition}</p>
        {detail.draft.target && <button className="text-button" onClick={()=>setReading(detail.draft?.target)}>{detail.draft.citation} · 원문 열기</button>}
        <div className="gov-bar"><button className="button-primary" disabled={busy} onClick={()=>accept([detail])}>초안 적용</button>
          <button className="button-secondary" disabled={busy} onClick={()=>save([{line:detail.line,version:detail.version,values:{name:detail.name}}])}>기존 값 유지</button></div>
      </div> : api.locked(detail) ? <div><h3>{detail.name} · {detail.abbr}</h3><p>{detail.definition}</p><p>{detail.citation}</p>
        <WorkspaceLink className="text-button" to={detail.state==='pending'?{page:'candidates',batch:detail.batch}:{page:'changes'}} onNavigate={route=>{setDetail(undefined);onNavigate(route);}}>신청 내역 보기</WorkspaceLink></div> :
        <ColumnInspector row={{...detail,source:sheet.source,sample:samples[detail.line] ?? ''}} domain={sheet.area} connected={catalog.connected}
          processing={busy} allowInference={allow} onNavigate={route=>{setDetail(undefined);onNavigate(route);}} save={applyInspector}/>}
    </Modal>}
    {active && reading && <DocumentReader target={reading} close={()=>setReading(undefined)}/>}
  </div>;
}
