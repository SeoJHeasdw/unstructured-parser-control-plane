import { useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import { ArrowRight, Check, FileSpreadsheet, Keyboard, Plus, RefreshCw, Search, Trash2, Undo2 } from 'lucide-react';
import { HelpTip, LoadBar, Modal, toast } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import { workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import { practice, rememberedName, rememberName, savedAt } from './api';
import type { Column, SourceTarget } from './governance';
import ColumnInspector from './ColumnInspector';
import DocumentReader from './DocumentReader';
import DesignGrid from './DesignGrid';
import { mappingLabels, mappingViews } from './TermColumns';
import { FilterSummary } from './ColumnFilter';
import { decodeRules, encodeRules, withRule } from './columnFilters';
import type { FilterSource } from './columnFilters';
import DesignImport from './DesignImport';
import * as api from './designs';
import type { Edit, Filter, Page, Row } from './designs';
import SyncControl from './SyncControl';
import { useSources } from './useSources';
import TermReview from './TermReview';
import RequestConflicts from './RequestConflicts';
import { RecommendationDialog } from './RecommendationDialog';
import type { Scope } from './recommendations';
import { Transfer } from './Transfer';
import './standards.css';
import './designs.css';

type Props = {ref?: React.Ref<{offerSelection: () => boolean}>; active:boolean; onNavigate:(route: WorkspaceRoute)=>void};
const LIMIT = 100;
const VIEW_KEY = 'docops.standards.mapping.view';
type Ask = {kind:'request'|'delete'|'restore'; scope:'selected'|'filtered'};
const TITLES: Record<Ask['kind'], string> = {request:'용어 일괄 신청', delete:'원천 행 삭제', restore:'삭제한 행 복원'};
const VERBS: Record<Ask['kind'], string> = {request:'신청하기', delete:'삭제', restore:'복원'};

/** 모델링팀의 원천 마스터: 원천 컬럼 한 목록을 시스템별로 보고 사전으로 맞춘다. AI 추천은 용어 등록 신청에서 한다. */
export default function StandardsMapping({active,onNavigate,ref}:Props) {
  const catalog = useSources(active);
  const [id,setId] = useState<number>();
  const [data,setData] = useState<Page & {query:string}>();
  const [samples,setSamples] = useState<Record<number,string>>({});
  const [adding,setAdding] = useState<'add'|'remove'>();
  const [filter,setFilter] = useState<Filter>(api.emptyFilter);
  const [page,setPage] = useState(0);
  const [refresh,setRefresh] = useState(0);
  const [selection,setSelection] = useState<number[]>([]);
  const [bulk,setBulk] = useState<{all:boolean; ids:number[]; revision:number}>();
  const [preview,setPreview] = useState<Scope>();
  const [loading,setLoading] = useState(false), [busy,setBusy] = useState(false);
  const [cell,setCell] = useState(false);
  const [error,setError] = useState('');
  const [detail,setDetail] = useState<Row>();
  const [reading,setReading] = useState<SourceTarget>();
  const [by,setBy] = useState(rememberedName), [note,setNote] = useState(''), [key,setKey] = useState('');
  const [view,setView] = useState(()=>{const saved=localStorage.getItem(VIEW_KEY) ?? '';return saved in mappingViews ? saved : 'all';});
  const [ask,setAsk] = useState<Ask>();
  const [screen,setScreen] = useState<{result?:api.RequestCheck; error?:string}>({});
  const [hold,setHold] = useState(false);
  const [left,setLeft] = useState<number[]>();
  const [stale,setStale] = useState(false);
  const sheet=data?.design;
  const [loadFailed,setLoadFailed] = useState(false);
  const locked = busy || cell || loading || !!preview;
  const versions = useMemo(()=>new Map(data?.rows.map(r=>[r.line,r.version])),[data]);
  const current = useRef({sheet,locked,detail,ask,adding,selection,bulk,versions});
  current.current = {sheet,locked,detail,ask,adding,selection,bulk,versions};
  const selected = (data?.rows ?? []).filter(r=>selection.includes(r.line));
  const drafts = selected.filter(r=>r.draft);
  const ready = selected.filter(api.canSubmit);
  const removable = selected.filter(r=>r.state!=='pending' && r.state!=='deleted');
  const open = selected.filter(r=>!api.locked(r));
  useImperativeHandle(ref, () => ({
    offerSelection() {
      if (bulk || !open.length || stale || locked && !moving.current) return false;
      void handover();
      return true;
    },
  }));
  const deletedView = filter.state==='deleted';
  useEffect(()=>{
    if (!active || id) return;
    let live=true;
    api.master().then(result=>{if(live)setId(result.design);},e=>{if(live)setError((e as Error).message);});
    return ()=>{live=false;};
  },[active,id]);
  useEffect(()=>{
    if (!active || !id) return;
    let live=true, running=false;
    async function poll() {
      if (running || document.hidden) return;
      running=true;
      try {
        const list=await api.list();
        const next=Array.isArray(list) ? list.find(d=>d.id===id) : undefined;
        const now=current.current;
        if (!live || !next || !now.sheet || next.revision <= now.sheet.revision) return;
        if (now.locked || now.detail || now.ask || now.adding || now.bulk || now.selection.length) setStale(true);
        else setRefresh(n=>n+1);
      } catch(e) {if(live)setError((e as Error).message);}
      finally {running=false;}
    }
    const timer=window.setInterval(poll,10000);
    document.addEventListener('visibilitychange',poll);
    return ()=>{live=false;window.clearInterval(timer);document.removeEventListener('visibilitychange',poll);};
  },[active,id]);
  useEffect(()=>{
    if (!id || !active) return;
    const request=new AbortController();
    setLoading(true);
    api.load(id,filter,page,false,request.signal).then(result=>{
      if (request.signal.aborted) return;
      if (page && !result.rows.length) {setPage(0);return;}
      const {bulk:held,versions}=current.current;
      if(held && held.revision!==result.design.revision) {
        if(held.all) {
          setBulk(undefined); toast('목록 판이 바뀌어 대량 선택을 해제했습니다. 최신 목록에서 다시 선택하세요.',{tone:'warn'});
        } else setBulk({...held,revision:result.design.revision});
      }
      setData({...result,query:filter.q});setStale(false);setLoadFailed(false);setError('');
      setSelection(lines=>lines.filter(line=>result.rows.some(r=>r.line===line && r.version===versions.get(line))));
    },e=>{
      if (!request.signal.aborted) {setError(e.message);setLoadFailed(true);}
    }).finally(()=>{if(!request.signal.aborted)setLoading(false);});
    return ()=>request.abort();
  },[active,id,filter,page,refresh]);
  function clear() { setError(''); }
  function linkTo(route: WorkspaceRoute, label: string) { return {label, href:workspaceHref(route), run:() => onNavigate(route)}; }
  function reload() {setRefresh(n=>n+1);}
  function change(patch:Partial<Filter>) {setLoading(true);setPage(0);setSelection([]);setFilter({...filter,...patch});}
  useEffect(()=>{
    setBulk(current=>current?.all ? {...current,all:false,ids:[]} : current);
  },[filter]);
  const picked = useMemo(()=>new Set(bulk?.ids),[bulk]);
  const checked = bulk ? (data?.rows ?? []).filter(r=>picked.has(r.line)!==bulk.all).map(r=>r.line) : selection;
  const bulkCount = bulk?.all ? (data?.matched ?? 0)-bulk.ids.length : picked.size;
  function selectPage(ids:number[]) {
    if(!bulk) {setSelection(ids); return;}
    const next = new Set(picked);
    for(const row of data?.rows ?? []) {
      if(ids.includes(row.line)!==bulk.all) next.add(row.line);
      else next.delete(row.line);
    }
    setBulk({...bulk,ids:[...next]});
  }
  const rules = useMemo(()=>decodeRules(filter.column_filter),[filter.column_filter]);
  const systemRule = rules.system;
  const unassigned = systemRule?.mode==='values' && systemRule.values.length===1 && systemRule.values[0]==='';
  const systemValue = systemRule ? unassigned ? 'empty' : 'filtered' : filter.system ? 'name:'+filter.system : '';
  function changeSystem(value:string) {
    change({system:value.startsWith('name:')?value.slice(5):'',
      column_filter:encodeRules(withRule(rules,'system',value==='empty'?{mode:'values',values:['']}:undefined))});
  }
  const filters = useMemo<FilterSource|undefined>(()=>id ? {rules,
    change:next=>{setPage(0);setSelection([]);setFilter(now=>({...now,system:next.system?'':now.system,column_filter:encodeRules(next)}));},
    choices:(column,valueQuery)=>api.choices(id,column==='system'?{...filter,system:''}:filter,column,valueQuery)} : undefined,[id,rules,filter]);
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
      target:item.target,clear_target:!item.target}]);
  }
  function accept(rows:Row[]) {
    save(rows.map(r=>({line:r.line,version:r.version,accept:true})));
  }
  const available = data?.available ?? data?.matched ?? 0;
  const scope: Ask['scope'] = selection.length ? 'selected' : 'filtered';
  const counts: Record<Ask['kind'], number> = {
    request: ask?.scope==='selected' ? ready.length : data?.ready ?? 0,
    delete: removable.length,
    restore: selected.length,
  };
  const moving = useRef(false);
  const visible = useRef(active);
  visible.current = active;
  const canMove = !locked && !loadFailed && !stale && (selection.length ? open.length > 0 && open.length <= LIMIT : available > 0);
  async function handover() {
    if (!sheet || !canMove || moving.current) return;
    moving.current = true;
    setBusy(true); clear();
    try {
      const result = await api.handover(sheet.id, {...(selection.length ? {lines:open.map(row=>row.line)} : {filters:filter}),
        ...(rememberedName() ? {author:rememberedName()} : {})});
      setSelection([]);
      if (visible.current) {
        onNavigate({page:'register', work:result.id});
        if (result.reused) toast('같은 행으로 하던 작업 #'+result.id+'이 있어 이어서 엽니다.', {tone:'info'});
      }
    } catch (e) { setError((e as Error).message); }
    finally { moving.current = false; setBusy(false); }
  }
  const asking = ask?.kind==='request' ? ask.scope : undefined;
  const wanted = asking==='selected' ? (left ?? ready.map(r=>r.line)).join() : '';
  useEffect(()=>{
    setScreen({});setHold(false);
    if (!asking || !sheet || asking==='selected' && !wanted) return;
    let live=true;
    const timer=window.setTimeout(()=>api.checkRequest(sheet.id,sheet.revision,asking==='selected' ? {lines:wanted.split(',').map(Number)} : {filters:filter,count:data?.ready ?? 0})
      .then(result=>{if(live)setScreen({result});},e=>{if(live)setScreen({error:(e as Error).message});}),left ? 250 : 0);
    return ()=>{live=false;window.clearTimeout(timer);};
  },[asking,wanted,sheet?.id,sheet?.revision]);
  const conflicts = screen.result?.held ?? 0;
  async function confirm(reviewed:Row[] = []) {
    if (!sheet || !data || !ask || busy) return;
    setBusy(true);clear();
    try {
      const filtered={filters:filter,count:counts[ask.kind]};
      if (ask.kind==='request') {
        const result=await api.apply(sheet.id,sheet.revision,by,note,ask.scope==='selected' ? {lines:reviewed.map(r=>r.line)} : filtered,screen.result);
        toast('용어 '+result.count.toLocaleString()+'건을 신청했습니다.'+(hold ? ' 확인이 필요한 '+conflicts.toLocaleString()+'행은 보류했습니다.' : ''),{action:linkTo({page:'candidates',batch:result.batch},'신청 #'+result.batch+' 보기')});
      } else if (ask.kind==='delete') {
        const result=await api.remove(sheet.id,sheet.revision,by,{lines:removable.map(r=>r.line)});
        toast(result.count.toLocaleString()+'행을 삭제(DEL_YN=Y)했습니다. 상태 ‘삭제’로 거르면 볼 수 있습니다.');
      } else if (ask.kind==='restore') {
        const result=await api.restore(sheet.id,practice ? 'practice' : key,selected.map(r=>r.line));
        toast(result.count.toLocaleString()+'행을 복원했습니다.');
      }
      rememberName(by);setNote('');setKey('');setAsk(undefined);setSelection([]);reload();
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  const pages=Math.max(1,Math.ceil((data?.matched ?? 0)/api.pageSize));
  const empty = !!data && !data.design.total;
  return <div className="std-page design-page">
    {(error || catalog.error) && !ask && !detail && <p className="std-error" role="alert">{error || catalog.error}</p>}
    {stale && <div className="std-note is-warn">팀원이 원천 마스터를 변경했습니다. 불러와도 바뀌지 않은 행의 선택은 유지됩니다. <button className="text-button" disabled={locked} onClick={reload}>최신 값 불러오기</button></div>}
    {!data && !error && <LoadBar label="원천 마스터를 읽는 중…"/>}
    {active && id && adding && <Modal open size="lg" title={adding==='remove' ? '원천 행 삭제' : '원천 컬럼 더하기'} onClose={()=>setAdding(undefined)}>
      <DesignImport key={adding} design={id} mode={adding} sources={catalog.sources} domains={catalog.domains} cancel={()=>setAdding(undefined)}
        done={(text,values)=>{setAdding(undefined);toast(text);if(values)setSamples(prev=>({...prev,...values}));reload();}}/></Modal>}
    {data && sheet && empty && <section className="panel design-sheet design-empty-state">
      <h3>원천 컬럼이 아직 없습니다</h3>
      <p>원천 마스터는 원천 DB의 컬럼 한 줄마다 시스템·테이블·컬럼과 매핑된 용어를 담는 목록입니다. 처음에는 고정 열 양식에 원천 목록을 채워 한 번 올리고, 그 뒤로는 바뀐 행만 더하거나 지웁니다. 용어 사전에 적힌 원천은 동기화하면 이 목록에 더해집니다.</p>
      <div className="design-empty-actions">
        <button className="button-primary" disabled={locked} onClick={()=>{clear();setAdding('add');}}><Plus size={15}/>행 추가</button>
        <a className="button-secondary" href={api.template('add')} download><FileSpreadsheet size={15}/>추가 양식 내려받기</a>
        {!practice && <span className="std-note">합성 원천 약 4만 행은 표준 사전 › 실습 사전 열기에서 볼 수 있습니다.</span>}
      </div>
    </section>}
    {data && sheet && !empty && <section className="panel design-sheet">
      <div className="design-filters">
        <select aria-label="원천 시스템 필터" className="ui-select design-system" disabled={cell || busy} value={systemValue} onChange={e=>changeSystem(e.target.value)}>
          <option value="">전체 시스템 · {Object.values(data.systems).reduce((a,b)=>a+b,0).toLocaleString()}</option>
          {systemRule && !unassigned && <option value="filtered" disabled>시스템 열 필터 적용 중</option>}
          {(!!data.systems[''] || unassigned) && <option value="empty">미지정 · {(data.systems[''] ?? 0).toLocaleString()}</option>}
          {Object.entries(data.systems).filter(([name])=>name).sort().map(([name,n])=><option value={'name:'+name} key={name}>{name} · {n.toLocaleString()}</option>)}
        </select>
        <label className={'std-check design-empty'+(filter.empty?' is-on':'')}><input type="checkbox" checked={filter.empty} disabled={cell || busy} onChange={e=>change({empty:e.target.checked})}/>
          용어가 빈 행만 <b>{(data.empty ?? 0).toLocaleString()}</b></label>
        <label className="search-box"><Search size={16}/><input type="search" aria-label="컬럼 검색" value={filter.q}
          disabled={cell || busy} maxLength={200} placeholder="테이블, 컬럼, 용어, 설명 검색" onChange={e=>change({q:e.target.value})}/></label>
        <select className="ui-select" aria-label="처리 상태" disabled={cell || busy} value={filter.state} onChange={e=>change({state:e.target.value})}>
          <option value="">모든 상태</option>
          {Object.entries(api.states).map(([state,label])=><option key={state} value={state}>{label} · {(data.counts[state as Row['state']] ?? 0).toLocaleString()}</option>)}
        </select>
        {(filter.q || filter.system || filter.empty || filter.state || filter.column_filter) &&
          <button className="text-button" disabled={cell || busy} onClick={()=>change(api.emptyFilter)}>전체 필터 해제</button>}
        <span className="std-spacer"/>
        <div className="design-tools">
          <select className="ui-select" aria-label="보이는 열" data-tip="필요한 열만 봅니다. 값과 필터는 그대로입니다." disabled={cell || busy} value={view}
            onChange={e=>{setView(e.target.value);localStorage.setItem(VIEW_KEY,e.target.value);}}>
            {Object.entries(mappingViews).map(([key,item])=><option key={key} value={key}>{item.label}</option>)}</select>
          <button className="button-quiet" aria-label="목록 새로고침" data-tip="목록 새로고침" disabled={locked} onClick={()=>{clear();reload();}}><RefreshCw size={15}/></button>
          {id && <a className="button-quiet" href={api.excel(id)} aria-label="Excel 내려받기" data-tip="현재 원천 마스터 전체를 Excel로 내려받기"><FileSpreadsheet size={15}/></a>}
          <button className="button-quiet" disabled={locked || !!adding || !!bulk} onClick={()=>{clear();setAdding('remove');}}
            data-tip="표에서 행을 체크하면 바로 지울 수 있습니다. 많으면 지울 목록을 Excel로 올립니다."><Trash2 size={15}/>행 삭제</button>
          <button className="button-secondary" disabled={locked || !!adding || !!bulk} onClick={()=>{clear();setAdding('add');}}><Plus size={15}/>행 추가</button>
        </div>
      </div>
      {bulk ? <div className="design-actions bulk-actions">
        <strong role="status">{bulk.all ? '필터 전체 '+data.matched.toLocaleString()+'행 · 제외 '+picked.size+'행' :
          '누적 선택 '+picked.size.toLocaleString()+'행 · 이 페이지 '+checked.length+'행'}</strong>
        <button className="text-button" disabled={locked || loadFailed || stale || !data.matched}
          onClick={()=>setBulk({...bulk,all:true,ids:[]})}>필터 전체 선택</button>
        <button className="text-button" disabled={locked} onClick={()=>setBulk({...bulk,all:false,ids:[]})}>전체 선택 해제</button>
        <span className="std-spacer"/>
        <button className="button-quiet" disabled={locked} onClick={()=>setBulk(undefined)}>대량 선택 종료</button>
        <button className="button-primary" disabled={locked || loadFailed || stale || bulkCount<=0}
          onClick={()=>setPreview(bulk.all ? {revision:bulk.revision,filters:filter,exclude_lines:bulk.ids} :
            {revision:bulk.revision,lines:bulk.ids})}>{bulkCount.toLocaleString()}행 미리보기<ArrowRight size={15}/></button>
      </div> : <div className={'design-actions'+(selection.length ? ' is-selecting' : '')}>
        <strong>{loading?'조회 중…':loadFailed?'조회 실패 · 이전 결과':data.matched.toLocaleString()+'행'}</strong>
        {selection.length>0 ? <><span className="design-picked">{selection.length}행 선택</span>
          <button className="text-button" disabled={locked} onClick={()=>setSelection([])}>선택 해제</button></> :
          (['missing','pending','rejected','deleted'] as const).map(state=>!!data.counts[state] && <button className="design-quick" key={state} disabled={locked}
            aria-pressed={filter.state===state} onClick={()=>change({state:filter.state===state?'':state})}>{api.states[state]} <b>{data.counts[state]?.toLocaleString()}</b></button>)}
        {!selection.length && <SyncControl active={active} disabled={locked} watch={refresh} done={reload} failed={setError}/>}
        <span className="std-spacer"/>
        {deletedView ? <button className="button-secondary" disabled={locked || !selected.length} onClick={()=>{clear();setAsk({kind:'restore',scope:'selected'});}}>
          <Undo2 size={15}/>선택 {selected.length}행 복원</button> : <>
          {drafts.length>0 && <button className="button-secondary" disabled={locked} onClick={()=>accept(drafts)}><Check size={15}/>초안 {drafts.length}건 적용</button>}
          {removable.length>0 && <button className="button-secondary" disabled={locked || loadFailed || stale}
            onClick={()=>{clear();setAsk({kind:'delete',scope:'selected'});}}>
            <Trash2 size={15}/>선택 {removable.length}행 삭제</button>}
          {(selection.length ? ready.length>0 : data.ready>0) && <button className="button-secondary" disabled={locked || loadFailed || stale}
            data-tip="사전으로 채워 바로 신청할 수 있는 행을 검토하고 승인 관리로 보냅니다."
            onClick={()=>{clear();setLeft(undefined);setAsk({kind:'request',scope});}}>
            {selection.length?'선택 '+ready.length+'건':'신청 가능 '+data.ready.toLocaleString()+'건'} 용어 신청 검토</button>}
          <button className="button-secondary" disabled={locked || loadFailed || stale || !data.matched}
            data-tip="100행이 넘는 원천을 페이지를 넘나들며 골라 대량 추천 초안을 만듭니다."
            onClick={()=>{
            clear(); setBulk({all:false,ids:selection,revision:sheet.revision}); setSelection([]);
          }}>대량 추천 준비</button>
          <button className="button-primary" disabled={!canMove}
            data-tip={(selection.length ? '고른 행을' : '검색 결과에서 아직 매핑되지 않은 행을 앞에서부터 최대 '+LIMIT+'행까지')+' 용어 등록 신청으로 옮겨 AI 추천을 받거나 직접 입력합니다.'}
            onClick={handover}>
            {moving.current ? '등록 작업 여는 중…' : (selection.length ? '선택 '+open.length+'행' : available > LIMIT ? '앞 '+LIMIT+'행' : available+'행')+' 용어 등록 신청'}<ArrowRight size={15}/></button></>}
      </div>}
      {bulk && <div className="design-info">{bulk.all ? '체크를 해제한 행은 제외됩니다. 필터를 바꾸면 전체 선택이 해제됩니다.' :
        '페이지와 필터를 바꿔도 선택을 유지합니다. 필터 전체 선택은 누적 선택을 대체합니다.'}</div>}
      <FilterSummary rules={rules} labels={mappingLabels} show={(column,value)=>column==='state'?api.states[value as Row['state']] ?? value:value}
        change={next=>filters?.change(next)}/>
      <DesignGrid key={sheet.id} query={data.query} hide={mappingViews[view].hide} filters={filters} rows={data.rows} selected={checked} selecting={!!bulk}
        select={selectPage} disabled={loading || busy || loadFailed} editing={setCell} save={save} error={setError} detail={row=>{clear();setDetail(row);}}/>
      {!data.rows.length &&
        <p className="std-none">조건에 맞는 컬럼이 없습니다. <button className="text-button" onClick={()=>change(api.emptyFilter)}>필터 지우기</button></p>}
      <div className="design-footer">
        <span className="mapping-legend" role="group" aria-label="값의 출처">{(['term','words','domain','manual','ai'] as const).map(key=>
          <span className="mapping-value" key={key} data-origin={key}>{api.originLabels[key]}</span>)}</span>
        <HelpTip icon={<Keyboard size={15} aria-hidden="true"/>} text="셀 위에 마우스를 올리면 값의 출처가 보입니다. 두 번 클릭하거나 F2로 편집하고 Esc로 취소합니다. Excel에서 여러 칸을 복사해 붙여 넣을 수 있습니다.">셀 편집</HelpTip>
        <WorkspaceLink className="text-button" to={{page:'rules',rule:'state-missing'}} onNavigate={onNavigate}>상태 뜻</WorkspaceLink>
        <span className="std-spacer"/>
        <span>페이지당 {api.pageSize}행</span>
        <button className="button-secondary" disabled={locked || !page} onClick={()=>setPage(page-1)}>이전</button>
        <form key={page} onSubmit={e=>{e.preventDefault();const value=Number(new FormData(e.currentTarget).get('page'));if(value>=1 && value<=pages)setPage(value-1);}}>
          <input name="page" aria-label="페이지 이동" type="number" required min={1} max={pages} disabled={locked} defaultValue={page+1}/> / {pages.toLocaleString()}</form>
        <button className="button-secondary" disabled={locked || page+1>=pages} onClick={()=>setPage(page+1)}>다음</button>
      </div>
    </section>}
    {active && id && preview && <RecommendationDialog design={id} catalog={catalog} scope={preview} stale={stale}
      close={()=>setPreview(undefined)} saved={job=>{
        setPreview(undefined); setBulk(undefined);
        toast('대량 추천 초안 #'+job.id+'에 '+job.target.toLocaleString()+'행을 저장했습니다.',{action:linkTo({page:'register',bulk:job.id},'작업표 열기')});
      }}/>}
    {active && ask?.kind==='request' && sheet && <TermReview rows={ready}
      filtered={ask.scope==='filtered' ? {id:sheet.id,revision:sheet.revision,filter,count:counts.request} : undefined}
      held={hold ? screen.result?.held_lines : undefined} selectionChanged={rows=>setLeft(rows.map(r=>r.line))}
      notice={(screen.result || screen.error || asking==='filtered' || !!wanted) && <RequestConflicts {...screen} hold={hold} setHold={setHold} busy={busy}
        find={name=>{setAsk(undefined);setSelection([]);setPage(0);setFilter({...api.emptyFilter,q:name});}}/>}
      by={by} setBy={setBy} note={note} setNote={setNote} busy={busy} blocked={stale || !screen.result || !!conflicts && !hold}
      error={stale ? '목록이 변경됐습니다. 최신 값을 확인하세요.' : error}
      close={()=>setAsk(undefined)} confirm={confirm}/>}
    {active && ask && ask.kind!=='request' && sheet && <Modal open submitOnEnter title={TITLES[ask.kind]} onClose={()=>{if(!busy)setAsk(undefined);}}
      footer={<div className="std-dialog-foot"><span className="std-spacer"/><button className="button-quiet" disabled={busy} onClick={()=>setAsk(undefined)}>취소</button>
        <button className={'button-primary'+(ask.kind==='delete' ? ' gov-danger' : '')} onClick={()=>confirm()}
          disabled={busy || stale || !counts[ask.kind] || (ask.kind==='restore' ? !practice && !key.trim() : !by.trim())}>
          {counts[ask.kind].toLocaleString()}행 {VERBS[ask.kind]}</button></div>}>
      <div className="gov-form">
        <p className="wide">{ask.scope==='filtered' ? '다른 페이지를 포함한 검색 결과' : '직접 선택한 행'} {counts[ask.kind].toLocaleString()}행입니다.{' '}
          {ask.kind==='delete' && '지운 행은 DEL_YN=Y로 남아 상태 ‘삭제’로 볼 수 있고, 관리자가 복원합니다. 승인 대기 행은 지우지 않습니다.'}
          {ask.kind==='restore' && '관리자 키로 DEL_YN을 해제합니다. 승인됐던 행은 승인 상태로 돌아갑니다.'}</p>
        {ask.kind==='restore' ? practice ? <p>실습 사전에만 반영됩니다.</p> : <label className="wide">관리자 키<input type="password" autoComplete="off" value={key}
          placeholder="사전 PC의 .admin-key 또는 지정한 키" onChange={e=>setKey(e.target.value)}/></label> :
          <label className="wide">요청자<input maxLength={40} value={by} onChange={e=>setBy(e.target.value)}/></label>}
        {(error || stale) && <p className="std-error wide" role="alert">{error || '목록이 변경됐습니다. 닫고 최신 값을 확인하세요.'}</p>}</div>
    </Modal>}
    <Transfer title={ask ? TITLES[ask.kind] : '처리 중'} value={busy && ask ? {stage:'서버에서 처리하는 중'} : undefined}/>
    {active && detail && sheet && <Modal open size="lg" title={detail.column+' · '+api.states[detail.state]} onClose={()=>{if(!busy)setDetail(undefined);}}>
      {error && <p className="std-error" role="alert">{error}</p>}
      {detail.note && <p className="std-note">검토 의견 · {detail.note}</p>}
      {detail.synced && <p className="std-note">용어 사전의 원천 매핑을 {savedAt(detail.synced)}에 동기화하며 더한 행입니다.{!detail.datatype && ' 자료형은 행 추가에 원천 목록을 올리면 채워집니다.'}</p>}
      {detail.draft ? <div className={'gov-suggestion'+(detail.draft.target?'':' is-inferred')}>
        <strong>{detail.draft.basis}{!detail.draft.target && ' · 원문 없음 · 담당자 확인 필요'} · {detail.draft.name} / {detail.draft.abbr || '약어 확인 필요'}</strong>
        <p>{detail.draft.definition}</p><p>{detail.draft.reason}</p>
        <p>기존 값 · {detail.name} {detail.abbr} {detail.definition}</p>
        {detail.draft.target && <button className="text-button" onClick={()=>setReading(detail.draft?.target)}>{detail.draft.citation} · 원문 열기</button>}
        <div className="gov-bar"><button className="button-primary" disabled={busy} onClick={()=>accept([detail])}>초안 적용</button>
          <button className="button-secondary" disabled={busy} onClick={()=>save([{line:detail.line,version:detail.version,values:{name:detail.name}}])}>기존 값 유지</button></div>
      </div> : api.locked(detail) || detail.state==='deleted' ? <div><h3>{detail.name} · {detail.abbr}</h3><p>{detail.definition}</p><p>{detail.citation}</p>
        {detail.state==='deleted' ? <p className="std-note">{detail.deleted_by} · {detail.deleted_at} 삭제(DEL_YN=Y)</p> :
        <WorkspaceLink className="text-button" to={detail.state==='pending'?{page:'candidates',batch:detail.batch}:{page:'changes'}} onNavigate={route=>{setDetail(undefined);onNavigate(route);}}>신청 내역 보기</WorkspaceLink>}</div> :
        <ColumnInspector row={{...detail,source:undefined,sample:samples[detail.line] ?? ''}} domain={detail.area ?? ''} connected={false}
          processing={busy} allowInference={false} onNavigate={route=>{setDetail(undefined);onNavigate(route);}} save={applyInspector}/>}
    </Modal>}
    {active && reading && <DocumentReader target={reading} close={()=>setReading(undefined)}/>}
  </div>;
}
