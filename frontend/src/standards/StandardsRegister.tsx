import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ClipboardCheck, CopyCheck, Pencil, RefreshCw, Trash2, X } from 'lucide-react';
import { dismissToast, LoadBar, Modal, toast } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import { workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import { rememberedName, rememberName, savedAt } from './api';
import { canSubmit, locked, stateHelp, states } from './designs';
import { AgentPanel, OpenAgent } from './AgentPanel';
import { useModels } from './ai';
import RegistrationAgent from './RegistrationAgent';
import { useRegistrationAgent } from './useRegistrationAgent';
import ContextDialog from './ContextDialog';
import RecommendationBoard from './RecommendationBoard';
import RegisterHome, { WorkMeter } from './RegisterHome';
import type { States } from './RegisterHome';
import { closeWork, restoreWork, tableNames } from './works';
import { WorkTitle } from './WorkTitle';
import TermReview from './TermReview';
import DocumentReader from './DocumentReader';
import type { SourceTarget } from './governance';
import { chooseRow, editRegistrationCell, englishDraft, getWork, submitWork } from './register';
import type { Candidate, Choice, RegistrationField, WorkRow, WorkView } from './register';
import { RegistrationCells } from './RegistrationCells';
import { CompareCell, TERM_COLUMNS } from './TermColumns';
import './standards.css';
import './designs.css';
import './register.css';

type Props = {active: boolean; work?: number; onNavigate: (route: WorkspaceRoute) => void};

function dictionaryMatches(row:WorkRow) {
  return [row,...(row.proposal?.standard ?? []),...(row.proposal?.dictionary ?? []),...(row.proposal?.nonstandard ?? [])]
    .filter(item=>item.compare?.length);
}

function chosenOf(row: WorkRow): Candidate | undefined {
  if (['용어 사전','단어 조합'].includes(row.basis)) return row.proposal?.dictionary?.find(item=>item.name===row.name);
  if (!['AI 원문 인용','AI 비표준 추천'].includes(row.basis)) return;
  const list = row.basis === 'AI 원문 인용' ? row.proposal?.standard : row.proposal?.nonstandard;
  return list?.find(item => item.name === row.name && item.target?.passage === row.target?.passage &&
    item.target?.source === row.target?.source && item.target?.quote === row.target?.quote);
}

function eligibility(row:WorkRow) {
  if(row.state==='reviewed')return '검토 완료';
  if(row.state==='ready')return '사전값 확인';
  if(row.state==='rejected')return '반려 · 수정 필요';
  if(row.state==='ai')return '초안 확인';
  if(!row.name)return '용어 필요';
  if(!row.table)return '테이블 필요';
  return '약어 확인';
}

function EditDialog({row, candidate, close, save, supplement}: {
  row: WorkRow; candidate?: Candidate; supplement?:(item:Candidate)=>Promise<Candidate>; close: () => void; save: (choice: Choice) => Promise<void>}) {
  const chosen = candidate ?? chosenOf(row);
  const [draft,setDraft]=useState(candidate?.draft_fields);
  const source = candidate ?? row;
  const [values, setValues] = useState({name: source.name, english: source.english || candidate?.draft_fields?.english || '',
    abbr: source.abbr || candidate?.draft_fields?.abbr || '', definition: source.definition ?? '',
    domain: source.domain || candidate?.draft_fields?.domain || ''});
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const sameName = values.name.trim() === source.name;
  async function complete() {
    if(!chosen || !supplement || busy)return;
    setBusy(true);setError('');
    try {
      const item=await supplement(chosen);
      const fields=item.draft_fields;
      setDraft(fields);
      setValues(prev=>({...prev,english:prev.english || fields?.english || '',abbr:prev.abbr || fields?.abbr || ''}));
    } catch(e){setError((e as Error).message);}
    finally {setBusy(false);}
  }
  async function submit() {
    setBusy(true); setError('');
    try {
      await save({line: row.line, version: row.version, ...values, origin: sameName && chosen ? chosen.origin : 'manual',
        ...(sameName && chosen?.target ? {target: chosen.target} : {})});
      close();
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  const field = (key: keyof typeof values, label: string, hint = '') => <label className={key === 'definition' ? 'wide' : ''}>
    <span>{label}</span>{key === 'definition' ? <textarea rows={3} value={values[key]} onChange={e => setValues({...values, [key]: e.target.value})}/> :
      key === 'domain' && sameName && chosen?.domains.length ? <select className="ui-select" value={values.domain} onChange={e => setValues({...values, domain: e.target.value})}>
        <option value="">선택 안 함</option>{chosen.domains.map(d => <option key={d}>{d}</option>)}</select> :
      <input value={values[key]} placeholder={hint} onChange={e => setValues(key==='name' && e.target.value.trim()!==source.name ?
        {...values,name:e.target.value,english:'',abbr:'',domain:''} : {...values,[key]:e.target.value})}/>}</label>;
  return <Modal open submitOnEnter title={row.column + ' 용어 고치기'} onClose={() => { if (!busy) close(); }}
    subtitle={sameName && chosen ? (chosen.origin==='dictionary'?chosen.basis:chosen.origin === 'standard' ? 'AI 추천(원문 인용)' : 'AI 비표준 추천') + ' 값을 고칩니다. 이름을 바꾸면 직접 수정으로 기록됩니다.' : '직접 수정으로 기록됩니다.'}
    footer={<div className="std-dialog-foot">{error && <p className="std-error" role="alert">{error}</p>}<span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy || !values.name.trim()} onClick={submit}>적용</button></div>}>
    <div className="gov-form">
      {candidate && (row.name || Object.values(row.origins ?? {}).includes('manual')) && <div className="wide prior-term"><b>현재 저장값</b>
        <p>{[row.name,row.english,row.abbr,row.domain].filter(Boolean).join(' · ')}</p>{row.definition}</div>}
      {candidate?.reason && <p className="wide std-note">추천 이유 · {candidate.reason}</p>}
      {candidate?.comparison && <p className="wide std-note">AI 의견 · {candidate.comparison}</p>}
      {sameName && draft && !!Object.keys(draft).length && <p className="wide std-note is-warn">AI 추정 항목({[
        draft.english && '영문명', draft.abbr && '영문 약어', draft.domain && '도메인'
      ].filter(Boolean).join(' · ')})을 확인한 뒤 적용하세요. 표준 단어 등록은 별도입니다.</p>}
      {sameName && chosen && supplement && ((!values.english && !chosen.english) || (!values.abbr && !chosen.abbr)) &&
        <button type="button" disabled={busy} className="button-secondary wide" onClick={complete}>영문명·약어 빈칸만 AI로 보완</button>}
      {!sameName && <p className="wide std-note">새 이름에 맞춰 빈 영문명·약어·도메인을 사전으로 계산합니다. 설명도 확인하세요.</p>}
      {field('name', '신청 용어')}{field('english', '영문명','비우면 사전으로 계산')}{field('abbr', '영문 약어', '비우면 단어 사전으로 계산')}{field('domain', '도메인', '예) 번호 V25')}{field('definition', '용어 설명')}
    </div>
  </Modal>;
}

/** 원천 매핑 현황에서 넘긴 행(100행까지)에 AI 추천 용어·비표준 용어를 받아 고르고 신청한다. */
export default function StandardsRegister({bulk,...props}: Props & {bulk?:number}) {
  if (bulk) return props.active ? <RecommendationBoard key={bulk} id={bulk} onNavigate={props.onNavigate}/> : null;
  return <Registration {...props}/>;
}

function Registration({active, work, onNavigate}: Props) {
  const [data, setView] = useState<WorkView>();
  const view=useMemo(()=>data && {...data,rows:data.rows.filter(row=>!locked(row) && row.state!=='linked')},[data]);
  const models=useModels(active);
  const configured=models.configured;
  const [context, setContext] = useState(false);
  const [cellOpen,setCellOpen]=useState(false);
  const [editing, setEditing] = useState<{row: WorkRow; candidate?: Candidate}>();
  const [reading, setReading] = useState<SourceTarget>();
  const [asking, setAsking] = useState<WorkRow[]>();
  const [choices,setChoices]=useState<Record<number,boolean>>({});
  const [by, setBy] = useState(rememberedName), [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [folded,setFolded] = useState(false);
  const [duplicatesOnly,setDuplicatesOnly]=useState(false);
  const filterNote=useRef<number>(undefined);
  const [error, setError] = useState('');
  const agent = useRegistrationAgent(view,active,(line,proposal)=>setView(prev=>prev && prev.id===work ?
    {...prev,rows:prev.rows.map(r=>r.line===line?{...r,proposal}:r)}:prev));
  const running = !!agent.progress;
  const runs=new Map(agent.progress?.rows.map(row=>[row.line,row]));
  const sheet=useRef<HTMLDivElement>(null);
  const [spot,setSpot]=useState<{line:number}>();
  useEffect(()=>{
    if(!spot)return;
    const wrap=sheet.current, row=wrap?.querySelector<HTMLElement>('tr[data-line="'+spot.line+'"]');
    if(row)wrap!.scrollTo?.({top:row.offsetTop-wrap!.clientHeight/3,behavior:'smooth'});
    const timer=window.setTimeout(()=>setSpot(undefined),1800);
    return ()=>window.clearTimeout(timer);
  },[spot]);
  const missingModel=agent.choice.connection && !models.connections?.some(m=>m.key===agent.choice.connection);
  useEffect(() => {
    if (!active) return;
    let live = true;
    setError(''); setAsking(undefined); setChoices({}); setEditing(undefined); setCellOpen(false); setContext(false);
    setFolded(false); setReading(undefined); setView(undefined); setBy(rememberedName()); setNote('');
    if (work) getWork(work).then(next => { if (live) setView(next); }, e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [active, work]);
  const rows = useMemo(() => view?.rows ?? [], [view]);
  const scopedRows=agent.visible ? rows.filter(row=>agent.visible!.includes(row.line)) : rows;
  const duplicateRows=scopedRows.filter(row=>dictionaryMatches(row).length);
  const filtered=duplicatesOnly && duplicateRows.length>0;
  const shownRows=filtered?duplicateRows:scopedRows;
  useEffect(()=>{
    setDuplicatesOnly(false);
    if(filterNote.current)dismissToast(filterNote.current);
  },[work,active,agent.visible]);
  useEffect(()=>{
    if(duplicatesOnly && !duplicateRows.length)setDuplicatesOnly(false);
  },[duplicatesOnly,duplicateRows.length]);
  function toggleDuplicates() {
    setDuplicatesOnly(!filtered && duplicateRows.length>0);
    if(filterNote.current)dismissToast(filterNote.current);
    filterNote.current=toast(filtered?'사전 중복 필터를 해제했습니다.':duplicateRows.length
      ? '승인 용어와 이름 또는 약어가 같은 '+duplicateRows.length+'행을 표시합니다.'
      : '승인 용어와 이름 또는 약어가 일치하는 행이 없습니다.',{tone:'info'});
  }
  /** 도우미의 기록에서 고른 행을 작업표에서 보인다. 거르고 있어 안 보이면 전체로 푼다. */
  function reveal(line:number) {
    if(!shownRows.some(row=>row.line===line)){agent.reset();setDuplicatesOnly(false);}
    setSpot({line});
  }
  function previousContext(row: WorkRow) {
    const proposal=row.proposal;
    if (!view || !proposal?.documents) return false;
    return (!!proposal.context && proposal.context!==view.context) || proposal.documents.length !== view.documents.length || proposal.documents.some(id=>!view.documents.includes(id)) ||
      (proposal.prompt !== undefined && proposal.prompt !== view.prompt);
  }
  const pending = shownRows.filter(row => !row.proposal || previousContext(row) ||
    (!row.proposal.dictionary?.length && !row.proposal.standard.length && !row.proposal.nonstandard.length && !!row.proposal.at));
  const ready = shownRows.filter(canSubmit);
  const selected=ready.filter(row=>choices[row.line] ?? row.state==='reviewed');
  const checked=new Set(selected.map(r=>r.line));
  const reviewed=ready.filter(r=>r.state==='reviewed');
  const selectionLocked=busy || cellOpen || running || !!editing;
  function select(scope:WorkRow[], picked:WorkRow[]) {
    const lines=new Set(picked.map(r=>r.line));
    setChoices(prev=>({...prev,...Object.fromEntries(scope.map(r=>[r.line,lines.has(r.line)]))}));
    setError('');
  }
  function replace(row: WorkRow) { setView(prev => prev && prev.id === work ? {...prev, rows: prev.rows.map(r => r.line === row.line ? row : r)} : prev); }
  async function save(choice: Choice) {
    if (!view) return;
    const current = rows.find(r => r.line === choice.line);
    const row = await chooseRow(view.id, {...choice,context:current?.proposal?.context});
    replace({...row, proposal: current?.proposal});
  }
  async function editCell(row:WorkRow,field:RegistrationField,value:string) {
    if(!view)return;
    const saved=await editRegistrationCell(view.id,row,field,value);
    replace({...saved,proposal:row.proposal});
  }
  function applyCandidate(row:WorkRow,item:Candidate) {
    return save({line:row.line,version:row.version,name:item.name,english:item.english,abbr:item.abbr,
      definition:item.definition,domain:item.domain,origin:item.origin,...(item.target?{target:item.target}:{})});
  }
  async function pick(row: WorkRow, item: Candidate) {
    setError('');
    if (!item.english || !item.abbr || row.name || Object.values(row.origins ?? {}).includes('manual') || Object.keys(item.draft_fields ?? {}).length || item.domains.length>1) {
      setEditing({row, candidate: item});
      return;
    }
    setBusy(true);
    try {
      await applyCandidate(row,item);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function submit(selected: WorkRow[]) {
    if (!view || !selected.length) return;
    setBusy(true); setError('');
    try {
      const receipt = await submitWork(view.id, by.trim(), note, selected, view.context);
      rememberName(by); setNote(''); setAsking(undefined);
      const submitted=new Set(selected.map(r=>r.line));
      const left=view.rows.filter(r=>!submitted.has(r.line));
      agent.reset();setDuplicatesOnly(false);
      setView(prev=>prev && prev.id===view.id ? {...prev,rows:prev.rows.map(row=>
        submitted.has(row.line)?{...row,state:'pending',batch:receipt.batch}:row)}:prev);
      const route: WorkspaceRoute = {page: 'candidates', batch: receipt.batch};
      toast('원천 '+selected.length+'행 · 용어 '+receipt.count.toLocaleString()+'건 신청 완료 · '+(left.length?'남은 '+left.length+'행':'모두 처리했습니다.'),
        {action: {label: '신청 #' + receipt.batch + ' 보기', href: workspaceHref(route), run: () => onNavigate(route)}});
      const next=await getWork(view.id);
      setView(prev=>prev?.id===view.id ? next : prev);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function remove() {
    if (!work || busy) return;
    setBusy(true); setError('');
    try {
      await closeWork('work', work, () => onNavigate({page:'register', work}));
      onNavigate({page:'register'});
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function bringBack() {
    if (!work || busy) return;
    setBusy(true); setError('');
    try { await restoreWork('work', work); setView(prev => prev?.id === work ? {...prev, closed:false} : prev); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  if (!work) return active ? <RegisterHome active={active} configured={models.configured} onNavigate={onNavigate}/> : null;
  const tally = (data?.rows ?? []).reduce<States>((all, row) => ({...all, [row.state]:(all[row.state] ?? 0)+1}), {});
  const tables = [...new Set((data?.rows ?? []).map(row => [row.system, row.table].filter(Boolean).join('.')).filter(Boolean))];
  return <div className="std-page term-register">
    <header className="work-head">
      <WorkspaceLink className="work-back" to={{page:'register'}} onNavigate={onNavigate} aria-label="최근 신청 작업" data-tip="최근 신청 작업"><ArrowLeft size={16}/></WorkspaceLink>
      <div className="work-title">{data ? <WorkTitle key={work} kind="work" id={work} name={data.name} fallback={tableNames(tables) || '용어 등록 신청'} tag={<span className="work-state">#{work}</span>}
        renamed={name=>setView(prev=>prev?.id===work ? {...prev,name} : prev)}/> : <h2>용어 등록 신청 #{work}</h2>}
        {data && <p>남은 {rows.length} / {data.rows.length}행{!!data.name && !!tables.length && ', '+tableNames(tables)}{data.author && ', '+data.author}, {savedAt(data.created)}</p>}</div>
      {data && <WorkMeter states={tally} legend/>}
      {data && !data.closed && <button type="button" className="button-quiet work-action is-icon is-remove" aria-label="이 작업 지우기" disabled={busy || running || cellOpen}
        data-tip="신청하지 않고 목록에서 지웁니다. 저장한 용어는 남습니다." onClick={remove}><Trash2 size={15}/></button>}
    </header>
    {data?.closed && <p className="std-note">목록에서 지운 작업입니다. 저장한 용어는 원천 매핑 현황에 그대로 있습니다. <button className="text-button" disabled={busy} onClick={bringBack}>목록에 되돌리기</button></p>}
    {error && <p className="std-error" role="alert">{error}</p>}
    {!view ? !error && <LoadBar label="신청 작업을 읽는 중…"/> : !rows.length && !!data?.rows.length ?
      <div className="gov-empty"><ClipboardCheck size={26}/><h3>남은 행이 없습니다</h3>
        <p>이미 매핑됐거나 신청한 행은 여기 표시하지 않습니다. 신청 내역은 승인 관리에서 확인하며, 반려된 행은 이 작업에 다시 표시됩니다.</p>
        <WorkspaceLink className="button-secondary" to={{page:'candidates'}} onNavigate={onNavigate}>승인 관리</WorkspaceLink>
      </div> : <AgentPanel folded={folded} toggle={()=>setFolded(!folded)}>
      <RegistrationAgent key={view.id} agent={agent} view={view} models={models} targets={pending.length?pending:shownRows}
        again={!pending.length} editing={cellOpen} disabled={busy || cellOpen || !configured || !!missingModel} context={()=>setContext(true)} saved={setView} read={setReading} reveal={reveal}/>
      <section className="term-sheet" aria-label="후보 비교">
      <div className={'term-toolbar'+(selected.length?' is-selecting':'')}>
        {folded && <OpenAgent busy={running} open={()=>setFolded(false)} state={agent.progress && (agent.progress.rows.length ?
          agent.progress.rows.filter(r=>!['waiting','active'].includes(r.state)).length+' / '+agent.progress.rows.length+'행 추천 중' : agent.progress.step)}/>}
        <button type="button" className="term-duplicates" disabled={busy || cellOpen || running}
          aria-label="사전 중복 후보만 보기" aria-pressed={filtered} onClick={toggleDuplicates}
          data-tip={filtered?'사전 중복 필터 해제':'저장값·추천 후보 중 승인 용어와 이름 또는 약어가 같은 행만 보기'}>
          <CopyCheck size={15}/>{filtered ? <>사전 중복 {duplicateRows.length}행 <X size={13}/></> : '사전 중복'}
        </button>
        {agent.visible && <button className="text-button" disabled={cellOpen} onClick={agent.reset}>{shownRows.length}행 표시 · 전체 보기</button>}
        <span className="std-spacer"/>
        <div className="review-selection" role="group" aria-label="신청할 행 선택">
          <strong>신청 가능 {ready.length}행</strong>
          <button className="text-button" disabled={selectionLocked || selected.length===ready.length}
            onClick={()=>select(ready,ready)}>전체 선택</button>
          {!!reviewed.length && reviewed.length!==ready.length && <button className="text-button" disabled={selectionLocked}
            onClick={()=>select(ready,reviewed)}>검토 완료만</button>}
          <button className="text-button" disabled={selectionLocked || !selected.length} onClick={()=>select(ready,[])}>전체 해제</button>
        </div>
        <button className="button-primary" disabled={selectionLocked || !selected.length}
          data-tip="체크한 행만 최종 검토합니다. 신청은 검토창에서 제출할 때 진행됩니다."
          onClick={() => { setError(''); setAsking(selected); }}><ClipboardCheck size={16}/>{selected.length}행 신청 검토</button>
      </div>
      <div className="std-table-wrap term-table-wrap" ref={sheet}><table className="std-table term-table">
        <thead><tr><th><label className="term-select"><input type="checkbox" aria-label="표시된 신청 가능 행 전체 선택"
          disabled={selectionLocked || !ready.length} checked={!!selected.length && selected.length===ready.length}
          ref={node=>{if(node)node.indeterminate=selected.length>0 && selected.length<ready.length;}}
          onChange={e=>select(ready,e.target.checked?ready:[])}/>원천 컬럼</label></th>
          <th className="term-col is-standard">AI 추천 용어<small>문서 인용, 사전 일치</small></th><th className="term-col is-nonstandard">비표준 용어<small>AI 추정</small></th>
          <th className="term-col term-final">신청 용어<small>승인 요청에 사용</small></th>{TERM_COLUMNS.map((label,i) => i<3 ?
          <th key={label} className="term-detail">{label}<small>{i===2?'선택한 용어의 설명':'신청 용어 기준'}</small></th> : <th key={label}>{label}</th>)}<th>상태</th></tr></thead>
        <tbody>{shownRows.map(row => {
          const run=runs.get(row.line);
          const processing=run?.state==='active', waiting=run?.state==='waiting';
          const blocked=busy || cellOpen || !!editing || !!processing || !!waiting || locked(row);
          const chosen = chosenOf(row);
          const stale=previousContext(row);
          const matches=row.compare ?? chosen?.compare;
          return <tr key={row.line} data-line={row.line} className={[checked.has(row.line) && 'is-selected',processing && 'is-live',
            run && !processing && !waiting && 'is-fresh',spot?.line===row.line && 'is-spot'].filter(Boolean).join(' ')}>
            <td>
              <div className="term-row-title">
                <label className="term-select" title={stateHelp[row.state]}>
                  <input type="checkbox" aria-label={row.line+'행 신청 선택'} checked={checked.has(row.line)}
                    disabled={selectionLocked || !canSubmit(row)} onChange={e=>select([row],e.target.checked?[row]:[])}/>
                  <small className="registration-line">{row.line}행 · <span className={processing?'is-busy':'is-'+row.state}>{processing?run.step:waiting?'대기 중':eligibility(row)}</span></small>
                </label>
                {!locked(row) && <button className="plain-icon" disabled={blocked} aria-label={row.line+'행 '+(row.name?'고치기':'직접 입력')}
                  data-tip={row.name?'저장값 고치기':'용어 직접 입력'} onClick={() => setEditing({row})}><Pencil size={14}/></button>}
              </div>
              <div className="term-origin"><code>{row.column}</code><small>{[row.system,row.table].filter(Boolean).join('.')}</small>
                {row.korean && <small>기존 한글명 · {row.korean}</small>}</div>
              {previousContext(row) && <small className="std-code is-warn">이전 맥락 · 다시 추천 필요</small>}
              {row.recommendation_context && row.recommendation_context!==view.context &&
                <small className="std-code is-warn">신청 용어의 근거 변경</small>}
              {row.proposal?.hits !== undefined && <details className="agent-trace"><summary>근거 {row.proposal.hits}곳 · 사전 {row.proposal.matches}건</summary>
                {row.proposal.instruction && <p>지시 · {row.proposal.instruction}</p>}
                {!!row.proposal.queries?.length && <p>검색어 · {row.proposal.queries.join(', ')}</p>}
                {row.proposal.review && <p>AI 검토 · {row.proposal.review}</p>}
                {row.proposal.errors.review && <p className="std-error">{row.proposal.errors.review}</p>}</details>}
            </td>
            <RegistrationCells row={row} run={run} chosen={chosen} stale={stale} blocked={blocked}
              editing={setCellOpen} save={(field,value)=>editCell(row,field,value)}
              pick={item=>pick(row,item)} read={setReading}/>
            <td className="term-domain">{row.domain || (chosen?.domains.length ? <span className="std-code is-warn">{chosen.domains.length}개 중 선택</span> : '—')}</td>
            <td className="term-compare-cell">{filtered ? dictionaryMatches(row).map((item,i)=>
              <div className="term-match" key={i}><strong>{!('origin' in item)?'저장값':item.origin==='dictionary'?'사전':item.origin==='standard'?'문서 인용':'비표준'} · {item.name}</strong>
                <CompareCell items={item.compare}/></div>) : matches ? <>
              {chosen?.comparison && <p>AI 의견 · {chosen.comparison}</p>}
              <CompareCell items={matches}/></> : '—'}</td>
            <td><span className={'design-state is-' + row.state} data-tip={stateHelp[row.state]}>{states[row.state]}</span>
              <div className="gov-row-actions">
                {configured && !missingModel && row.proposal && !locked(row) && <button className="button-quiet" aria-label={row.column + ' 다시 추천'}
                  data-tip="다시 추천" disabled={blocked || running} onClick={() => {setFolded(false);void agent.run([row]);}}><RefreshCw size={14}/></button>}
              </div></td>
          </tr>;
        })}</tbody>
      </table>
      {!shownRows.length && <p className="std-none">조건에 맞는 행이 없습니다. <button className="text-button" disabled={cellOpen} onClick={agent.reset}>전체 보기</button></p>}
      </div></section></AgentPanel>}
    {active && context && view && <ContextDialog view={view} close={() => setContext(false)} saved={next => { setView(next); setContext(false); }}/>}
    {active && editing && view && <EditDialog {...editing} close={() => setEditing(undefined)} save={save}
      supplement={configured && !missingModel && editing.row.proposal?.context && !previousContext(editing.row) ? async item=>{
        const updated=await englishDraft(view.id,editing.row,item,agent.choice);
        const proposal=editing.row.proposal!;
        const items=(proposal[item.origin] ?? []).map(c=>c.name===updated.name?updated:c);
        replace({...editing.row,proposal:{...proposal,[item.origin]:items}});
        return updated;
      } : undefined}/>}
    {active && asking && <TermReview rows={asking} by={by} setBy={setBy} note={note} setNote={setNote}
      selectionChanged={remaining=>select(asking,remaining)}
      checks={selected.some(r=>r.recommendation_context && r.recommendation_context!==view?.context) ?
        <p className="std-note is-warn" role="alert">업무 자료·지시·사전 변경 전에 선택한 용어가 있습니다. 근거를 다시 확인하세요.</p> : undefined}
      busy={busy} error={error} close={() => setAsking(undefined)} confirm={submit}/>}
    {active && reading && <DocumentReader target={reading} close={() => setReading(undefined)}/>}
  </div>;
}
