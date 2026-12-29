import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ClipboardCheck, CopyCheck, RefreshCw, Trash2, X } from 'lucide-react';
import { dismissToast, LoadBar, toast, useConfirm } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import { workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import { rememberedName, rememberName, savedAt } from './api';
import { canSubmit, locked, stateHelp, states } from './designs';
import { AgentPanel, OpenAgent } from './AgentPanel';
import { useModels } from './ai';
import RegistrationAgent from './RegistrationAgent';
import { existing, useRegistrationAgent } from './useRegistrationAgent';
import ContextDialog from './ContextDialog';
import RecommendationBoard from './RecommendationBoard';
import RegisterHome, { WorkMeter } from './RegisterHome';
import type { States } from './RegisterHome';
import { closeWork, restoreWork, tableNames } from './works';
import { WorkTitle } from './WorkTitle';
import FinalReview from './FinalReview';
import EntryEditor from './EntryEditor';
import DocumentReader from './DocumentReader';
import type { Receipt, SourceTarget } from './governance';
import { useUpdates } from './sync';
import { chooseRow, editRegistrationCell, getWork, submitWork } from './register';
import type { Candidate, Choice, RegistrationField, WorkRow, WorkView } from './register';
import { recommendations, RegistrationCells } from './RegistrationCells';
import { CompareCell } from './TermColumns';
import { nonstandard } from './TermPieces';
import './standards.css';
import './designs.css';
import './register.css';

type Props = {active: boolean; work?: number; onNavigate: (route: WorkspaceRoute) => void};

const PICKED = ['용어 사전','단어 조합','AI 표준 용어 추천','AI 원문 인용','AI 비표준 추천'];

function dictionaryMatches(row:WorkRow) {
  return [row,...Object.values(recommendations(row.proposal)).flat().filter(item=>!existing(item))].filter(item=>item.compare?.length);
}

function chosenOf(row: WorkRow): Candidate | undefined {
  return PICKED.includes(row.basis) ? Object.values(recommendations(row.proposal)).flat().find(item => item.name === row.name) : undefined;
}

/** 확정 용어가 있고 표준 단어로만 이루어진 행. 영문 약어는 신청 검토에서 만들므로 여기서 묻지 않는다. */
const reviewable = (row:WorkRow) => !nonstandard(row.pieces).length && (canSubmit(row) || row.state==='missing' && !!row.name && !!row.table);

function eligibility(row:WorkRow, waiting:string[]) {
  if(row.state==='linked')return '매핑됨 · 수정 후 신청';
  if(row.state==='rejected')return '반려 · 수정 필요';
  if(row.state==='ai')return '초안 확인';
  if(!row.name)return '확정 용어 필요';
  if(!row.table)return '테이블 필요';
  const words=nonstandard(row.pieces);
  if(words.some(word=>word.uncertain))return '단어 경계 확인';
  if(words.length)return words.every(word=>waiting.includes(word.text)) ? '단어 승인 대기' : '비표준 단어 신청 필요';
  return row.state==='ready' ? '사전값 확인' : '신청 가능';
}

/** 원천 마스터에서 넘긴 행(100행까지)에 표준·비표준 용어 추천을 받아 확정 용어를 정하고 신청한다. */
export default function StandardsRegister({bulk,...props}: Props & {bulk?:number}) {
  if (bulk) return props.active ? <RecommendationBoard key={bulk} id={bulk} onNavigate={props.onNavigate}/> : null;
  return <Registration {...props}/>;
}

function Registration({active, work, onNavigate}: Props) {
  const [data, setView] = useState<WorkView>();
  const view=useMemo(()=>data && {...data,rows:data.rows.filter(row=>!locked(row) && (row.state!=='linked' || row.revisit))},[data]);
  const models=useModels(active);
  const configured=models.configured;
  const [context, setContext] = useState(false);
  const [cellOpen,setCellOpen]=useState(false);
  const [word, setWord] = useState<{text: string; from: string}>();
  const [confirmDialog, askPick] = useConfirm();
  const [reading, setReading] = useState<SourceTarget>();
  const [asking, setAsking] = useState<number[]>();
  const [behind, setBehind] = useState(false);
  const [choices,setChoices]=useState<Record<number,boolean>>({});
  const [by, setBy] = useState(rememberedName), [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [folded,setFolded] = useState(false);
  const [duplicatesOnly,setDuplicatesOnly]=useState(false);
  const filterNote=useRef<number>(undefined);
  const [error, setError] = useState('');
  const agent = useRegistrationAgent(view,active,models,(line,proposal)=>setView(prev=>prev && prev.id===work ?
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
    setError(''); setAsking(undefined); setChoices({}); setWord(undefined); setBehind(false); setCellOpen(false); setContext(false);
    setFolded(false); setReading(undefined); setView(undefined); setBy(rememberedName()); setNote('');
    if (work) getWork(work).then(next => { if (live) setView(next); }, e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [active, work]);
  const rows = useMemo(() => view?.rows ?? [], [view]);
  const scopedRows=useMemo(()=>{
    if (!agent.visible) return rows;
    const visible=new Set(agent.visible);
    return rows.filter(row=>visible.has(row.line));
  },[rows,agent.visible]);
  const duplicateRows=useMemo(()=>scopedRows.filter(row=>dictionaryMatches(row).length),[scopedRows]);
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
      ? '승인 용어와 용어명·영문명·약어 중 하나가 같은 '+duplicateRows.length+'행을 표시합니다.'
      : '승인 용어와 용어명·영문명·약어 중 하나가 일치하는 행이 없습니다.',{tone:'info'});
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
  const pending = shownRows.filter(row => !row.proposal || previousContext(row) || (!!row.proposal.errors.model && !row.proposal.format_error));
  const ready = shownRows.filter(reviewable);
  const selected=ready.filter(row=>choices[row.line] ?? row.state==='reviewed');
  const checked=new Set(selected.map(r=>r.line));
  const reviewed=ready.filter(r=>r.state==='reviewed');
  const selectionLocked=busy || cellOpen || running;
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
  function applyCandidate(row:WorkRow,item:Candidate,replace:boolean) {
    return save({...(replace ? {confirm_replace:true} : {}),line:row.line,version:row.version,name:item.name,english:item.english,abbr:item.abbr,
      definition:item.definition,domain:item.domain,origin:item.origin,...(item.target?{target:item.target}:{})});
  }
  async function pick(row: WorkRow, item: Candidate) {
    setError('');
    const replace = (['name','english','abbr','definition','domain'] as const).some(key =>
      row.origins?.[key] === 'manual' && (row[key] ?? '') !== (item[key] ?? ''));
    if (replace && !await askPick({
      title:'직접 적은 확정 용어 바꾸기', confirm:'‘' + item.name + '’로 바꾸기', body:'이 행에서 직접 입력한 용어·영문명·약어·설명·도메인 중 추천과 다른 값이 바뀝니다.'})) return;
    setBusy(true);
    try {
      await applyCandidate(row,item,replace);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  /** 다른 화면에서 사전이 바뀌었거나 단어를 신청하면 조각의 색과 승인 대기를 다시 읽는다. 쓰는 중에는 미룬다. */
  const idle = active && !!work && !busy && !cellOpen && !running && !asking && !word;
  useUpdates(active && !!work, 'dictionary', () => setBehind(true));
  useEffect(() => {
    if (!behind || !idle) return;
    let live = true;
    getWork(work!).then(next => { if (live) { setView(prev => prev?.id === next.id ? next : prev); setBehind(false); } }, () => { if (live) setBehind(false); });
    return () => { live = false; };
  }, [behind, idle, work]);
  function requested(receipt: Receipt) {
    const route: WorkspaceRoute = {page:'candidates', batch:receipt.batch};
    toast('단어 ‘' + word!.text + '’ 신청을 승인 관리로 보냈습니다. 승인되면 이 말을 넣은 용어를 신청할 수 있습니다.',
      {action:{label:'신청 #' + receipt.batch + ' 보기', href:workspaceHref(route), run:() => onNavigate(route)}});
    setWord(undefined); setBehind(true);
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
    {data?.closed && <p className="std-note">목록에서 지운 작업입니다. 저장한 용어는 원천 마스터에 그대로 있습니다. <button className="text-button" disabled={busy} onClick={bringBack}>목록에 되돌리기</button></p>}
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
          data-tip={filtered?'사전 중복 필터 해제':'저장값·추천 후보 중 승인 용어와 용어명·영문명·약어 중 하나가 같은 행만 보기'}>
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
          data-tip="체크한 행의 영문명·영문 약어·용어 설명을 만들어 검토창에서 보여 줍니다. 신청은 검토창에서 제출할 때 진행됩니다."
          onClick={() => { setError(''); setAsking(selected.map(row=>row.line)); }}><ClipboardCheck size={16}/>{selected.length}행 신청 검토</button>
      </div>
      <div className="std-table-wrap term-table-wrap" ref={sheet}><table className="std-table term-table">
        <thead><tr><th><label className="term-select"><input type="checkbox" aria-label="표시된 신청 가능 행 전체 선택"
          disabled={selectionLocked || !ready.length} checked={!!selected.length && selected.length===ready.length}
          ref={node=>{if(node)node.indeterminate=selected.length>0 && selected.length<ready.length;}}
          onChange={e=>select(ready,e.target.checked?ready:[])}/>원천 컬럼</label></th>
          <th className="term-col is-standard">표준 용어 추천<small>기존 용어 사전에서 고름</small></th>
          <th className="term-col is-nonstandard">비표준 용어 추천<small><span className="term-word is-standard">표준 단어</span>와 <span className="term-word is-nonstandard">비표준 단어</span>를 조합</small></th>
          <th className="term-col term-final">확정 용어<small>두 번 클릭 또는 F2로 편집 · Esc 취소</small></th><th>도메인</th><th>비교</th><th>상태</th></tr></thead>
        <tbody>{shownRows.map(row => {
          const run=runs.get(row.line);
          const processing=run?.state==='active', waiting=run?.state==='waiting';
          const blocked=busy || cellOpen || !!processing || !!waiting || locked(row);
          const chosen = chosenOf(row);
          const stale=previousContext(row);
          const matches=row.compare ?? chosen?.compare;
          return <tr key={row.line} data-line={row.line} className={[checked.has(row.line) && 'is-selected',processing && 'is-live',
            run && !processing && !waiting && 'is-fresh',spot?.line===row.line && 'is-spot'].filter(Boolean).join(' ')}>
            <td>
              <div className="term-row-title">
                <label className="term-select" title={stateHelp[row.state]}>
                  <input type="checkbox" aria-label={row.line+'행 신청 선택'} checked={checked.has(row.line)}
                    disabled={selectionLocked || !reviewable(row)} onChange={e=>select([row],e.target.checked?[row]:[])}/>
                  <small className="registration-line">{row.line}행 · <span className={processing?'is-busy':'is-'+row.state}>{processing?run.step:waiting?'대기 중':eligibility(row,view.pending_words ?? [])}</span></small>
                </label>
              </div>
              <div className="term-origin"><code>{row.column}</code><small>{[row.system,row.schema,row.table].filter(Boolean).join('.')}</small>
                {row.korean && <small>기존 한글명 · {row.korean}</small>}</div>
              {previousContext(row) && <small className="std-code is-warn">이전 맥락 · 다시 추천 필요</small>}
              {row.recommendation_context && row.recommendation_context!==view.context &&
                <small className="std-code is-warn">확정 용어의 근거 변경</small>}
              {row.proposal?.hits !== undefined && <details className="agent-trace"><summary>근거 {row.proposal.hits}곳 · 사전 {row.proposal.matches}건</summary>
                {row.proposal.instruction && <p>지시 · {row.proposal.instruction}</p>}
                {!!row.proposal.queries?.length && <p>검색어 · {row.proposal.queries.join(', ')}</p>}
                {row.proposal.review && <p>AI 검토 · {row.proposal.review}</p>}
                {row.proposal.errors.model && <p className="std-error">{row.proposal.errors.model}</p>}
                {row.proposal.errors.review && <p className="std-error">{row.proposal.errors.review}</p>}</details>}
            </td>
            <RegistrationCells row={row} run={run} chosen={chosen} stale={stale} blocked={blocked}
              editing={setCellOpen} save={(field,value)=>editCell(row,field,value)}
              pick={item=>pick(row,item)} read={setReading} waiting={view.pending_words ?? []}
              request={text=>setWord({text,from:[row.table,row.column].filter(Boolean).join('.')})}/>
            <td className="term-domain">{row.domain || (chosen?.domains.length ? <span className="std-code is-warn">{chosen.domains.length}개 중 검토에서 선택</span> : '—')}</td>
            <td className="term-compare-cell">{filtered ? dictionaryMatches(row).map((item,i)=>
              <div className="term-match" key={i}><strong>{!('origin' in item)?'저장값':item.origin==='dictionary'?'단어 조합':'비표준 추천'} · {item.name}</strong>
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
    {confirmDialog}
    {active && word && view && <EntryEditor kind="words" edit={{mode:'add', seed:{name:word.text}, base:view.words ?? null, label:word.from.slice(0,120),
      note:'표준 단어가 아닌 말입니다. 뜻과 영문 약어를 적어 신청하세요. 승인되면 이 말을 넣은 용어를 신청할 수 있습니다.'}}
      close={() => setWord(undefined)} done={requested}/>}
    {active && asking && view && <FinalReview work={view.id} context={view.context} choice={missingModel ? {} : agent.choice}
      rows={rows.filter(row=>asking.includes(row.line))} replace={row=>replace({...row,proposal:rows.find(r=>r.line===row.line)?.proposal})}
      by={by} setBy={setBy} note={note} setNote={setNote}
      selectionChanged={remaining=>select(rows.filter(row=>asking.includes(row.line)),remaining)}
      checks={rows.some(r=>asking.includes(r.line) && r.recommendation_context && r.recommendation_context!==view.context) ?
        <p className="std-note is-warn" role="alert">업무 자료·지시·사전 변경 전에 선택한 용어가 있습니다. 근거를 다시 확인하세요.</p> : undefined}
      busy={busy} error={error} close={() => setAsking(undefined)} confirm={submit}/>}
    {active && reading && <DocumentReader target={reading} close={() => setReading(undefined)}/>}
  </div>;
}
