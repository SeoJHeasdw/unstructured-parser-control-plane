import { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, Info, ListFilter, Pencil, RefreshCw, Send, Sparkles, X } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { practice, rememberedName, rememberName, savedAt } from './api';
import { canSubmit, locked, master, recentWork, stateHelp, states } from './designs';
import type { Work } from './designs';
import { AgentPanel, FoldAgent } from './AgentPanel';
import { useModels, setupHint } from './ai';
import RegistrationAgent, { useRegistrationAgent } from './RegistrationAgent';
import ContextDialog from './ContextDialog';
import RecommendationBoard, { RecentJobs } from './RecommendationBoard';
import TermReview from './TermReview';
import DocumentReader from './DocumentReader';
import type { SourceTarget } from './governance';
import { chooseRow, editRegistrationCell, getWork, submitWork } from './register';
import type { Candidate, Choice, RegistrationField, WorkRow, WorkView } from './register';
import { RegistrationCells } from './RegistrationCells';
import { CompareCell, TERM_COLUMNS } from './TermColumns';
import './standards.css';
import './designs.css';

type Props = {active: boolean; work?: number; onNavigate: (route: WorkspaceRoute) => void};

function dictionaryMatches(row:WorkRow) {
  return [row,...(row.proposal?.standard ?? []),...(row.proposal?.nonstandard ?? [])]
    .filter(item=>item.compare?.length);
}

function chosenOf(row: WorkRow): Candidate | undefined {
  if (!['AI 원문 인용','AI 비표준 추천'].includes(row.basis)) return;
  const list = row.basis === 'AI 원문 인용' ? row.proposal?.standard : row.proposal?.nonstandard;
  return list?.find(item => item.name === row.name && item.target?.passage === row.target?.passage &&
    item.target?.source === row.target?.source && item.target?.quote === row.target?.quote);
}

function EditDialog({row, candidate, close, save}: {row: WorkRow; candidate?: Candidate; close: () => void; save: (choice: Choice) => Promise<void>}) {
  const chosen = candidate ?? chosenOf(row);
  const source = candidate ?? row;
  const [values, setValues] = useState({name: source.name, english: source.english || candidate?.draft_fields?.english || '',
    abbr: source.abbr || candidate?.draft_fields?.abbr || '', definition: source.definition ?? '',
    domain: source.domain || candidate?.draft_fields?.domain || ''});
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const sameName = values.name.trim() === source.name;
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
      key === 'domain' && chosen?.domains.length ? <select value={values.domain} onChange={e => setValues({...values, domain: e.target.value})}>
        <option value="">선택 안 함</option>{chosen.domains.map(d => <option key={d}>{d}</option>)}</select> :
      <input value={values[key]} placeholder={hint} onChange={e => setValues({...values, [key]: e.target.value})}/>}</label>;
  return <Modal open submitOnEnter title={row.column + ' 용어 고치기'} onClose={() => { if (!busy) close(); }}
    subtitle={sameName && chosen ? (chosen.origin === 'standard' ? 'AI 추천(원문 인용)' : 'AI 비표준 추천') + ' 값을 고칩니다. 이름을 바꾸면 직접 수정으로 기록됩니다.' : '직접 수정으로 기록됩니다.'}
    footer={<div className="std-dialog-foot">{error && <p className="std-error" role="alert">{error}</p>}<span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy || !values.name.trim()} onClick={submit}>적용</button></div>}>
    <div className="gov-form">
      {candidate && (row.name || Object.values(row.origins ?? {}).includes('manual')) && <div className="wide prior-term"><b>현재 저장값</b>
        <p>{[row.name,row.english,row.abbr,row.domain].filter(Boolean).join(' · ')}</p>{row.definition}</div>}
      {candidate?.reason && <p className="wide std-note">추천 이유 · {candidate.reason}</p>}
      {candidate?.comparison && <p className="wide std-note">AI 의견 · {candidate.comparison}</p>}
      {candidate?.draft_fields && !!Object.keys(candidate.draft_fields).length && <p className="wide std-note is-warn">AI 추정 · {[
        candidate.draft_fields.english && '영문명', candidate.draft_fields.abbr && '영문 약어', candidate.draft_fields.domain && '도메인'
      ].filter(Boolean).join(' · ')}을 확인한 뒤 적용하세요. 표준 단어 등록은 별도입니다.</p>}
      {field('name', '용어')}{field('english', '영문명')}{field('abbr', '영문 약어', '비우면 단어 사전으로 계산')}{field('domain', '도메인', '예) 번호 V25')}{field('definition', '용어 설명')}
    </div>
  </Modal>;
}

/** 원천 매핑 현황에서 넘긴 행(100행까지)에 AI 추천 용어·비표준 용어를 받아 고르고 신청한다. */
export default function StandardsRegister({bulk,...props}: Props & {bulk?:number}) {
  if (bulk) return props.active ? <RecommendationBoard key={bulk} id={bulk} onNavigate={props.onNavigate}/> : null;
  return <Registration {...props}/>;
}

function Registration({active, work, onNavigate}: Props) {
  const [view, setView] = useState<WorkView>();
  const [recent, setRecent] = useState<Work[]>();
  const models=useModels(active);
  const configured=models.configured;
  const [context, setContext] = useState(false);
  const [cellOpen,setCellOpen]=useState(false);
  const [editing, setEditing] = useState<{row: WorkRow; candidate?: Candidate}>();
  const [reading, setReading] = useState<SourceTarget>();
  const [asking, setAsking] = useState(false);
  const [by, setBy] = useState(rememberedName), [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [folded,setFolded] = useState(false);
  const [duplicatesOnly,setDuplicatesOnly]=useState(false);
  const [toast,setToast]=useState<{text:string}>();
  useEffect(()=>{
    if(!toast)return;
    const timeout=window.setTimeout(()=>setToast(undefined),3000);
    return ()=>window.clearTimeout(timeout);
  },[toast]);
  const [error, setError] = useState(''), [message, setMessage] = useState(''), [batch, setBatch] = useState<number>();
  const agent = useRegistrationAgent(view,active,(line,proposal)=>setView(prev=>prev && prev.id===work ?
    {...prev,rows:prev.rows.map(r=>r.line===line?{...r,proposal}:r)}:prev));
  const running = !!agent.progress;
  const missingModel=agent.choice.connection && !models.connections?.some(m=>m.key===agent.choice.connection);
  useEffect(() => {
    if (!active) return;
    let live = true;
    setError(''); setMessage(''); setBatch(undefined); setAsking(false); setEditing(undefined); setCellOpen(false); setContext(false);
    setFolded(false); setReading(undefined); setView(undefined); setBy(rememberedName()); setNote('');
    if (!work) {
      master().then(m => recentWork(m.design)).then(rows => { if (live) setRecent(rows); }, e => { if (live) setError((e as Error).message); });
    } else getWork(work).then(next => { if (live) setView(next); }, e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [active, work]);
  const rows = useMemo(() => view?.rows ?? [], [view]);
  const scopedRows=agent.visible ? rows.filter(row=>agent.visible!.includes(row.line)) : rows;
  const duplicateRows=scopedRows.filter(row=>dictionaryMatches(row).length);
  const filtered=duplicatesOnly && duplicateRows.length>0;
  const shownRows=filtered?duplicateRows:scopedRows;
  useEffect(()=>{
    setDuplicatesOnly(false);
    setToast(undefined);
  },[work,active,agent.visible]);
  useEffect(()=>{
    if(duplicatesOnly && !duplicateRows.length)setDuplicatesOnly(false);
  },[duplicatesOnly,duplicateRows.length]);
  function toggleDuplicates() {
    setDuplicatesOnly(!filtered && duplicateRows.length>0);
    setToast({text:filtered?'사전 중복 필터를 해제했습니다.':duplicateRows.length
      ? '승인 용어와 이름 또는 약어가 같은 '+duplicateRows.length+'행을 표시합니다.'
      : '승인 용어와 이름 또는 약어가 일치하는 행이 없습니다.'});
  }
  const editable = shownRows.filter(row => !locked(row));
  function previousContext(row: WorkRow) {
    const proposal=row.proposal;
    if (!view || !proposal?.documents) return false;
    return proposal.documents.length !== view.documents.length || proposal.documents.some(id=>!view.documents.includes(id)) ||
      (proposal.prompt !== undefined && proposal.prompt !== view.prompt);
  }
  const pending = editable.filter(row => !row.proposal || previousContext(row) ||
    (!row.proposal.standard.length && !row.proposal.nonstandard.length && !!row.proposal.at));
  const ready = shownRows.filter(canSubmit);
  function replace(row: WorkRow) { setView(prev => prev && prev.id === work ? {...prev, rows: prev.rows.map(r => r.line === row.line ? row : r)} : prev); }
  async function save(choice: Choice) {
    if (!view) return;
    const row = await chooseRow(view.id, choice);
    const current = rows.find(r => r.line === choice.line);
    replace({...row, proposal: current?.proposal});
  }
  async function editCell(row:WorkRow,field:RegistrationField,value:string,preview?:Candidate) {
    if(!view)return;
    if(preview && field!=='standard' && field!=='nonstandard') {
      const item={...preview,[field]:value};
      if(field!=='definition' && item.draft_fields?.[field]) {
        item.draft_fields={...item.draft_fields};
        delete item.draft_fields[field];
      }
      if(Object.keys(preview.draft_fields ?? {}).length || preview.domains.length>1) {
        setEditing({row,candidate:item});
        return;
      }
      await applyCandidate(row,item);
      return;
    }
    const saved=await editRegistrationCell(view.id,row,field,value);
    replace({...saved,proposal:row.proposal});
  }
  function applyCandidate(row:WorkRow,item:Candidate) {
    return save({line:row.line,version:row.version,name:item.name,english:item.english,abbr:item.abbr,
      definition:item.definition,domain:item.domain,origin:item.origin,...(item.target?{target:item.target}:{})});
  }
  async function pick(row: WorkRow, item: Candidate) {
    setError('');
    if (row.name || Object.values(row.origins ?? {}).includes('manual') || Object.keys(item.draft_fields ?? {}).length || item.domains.length>1) {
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
      const receipt = await submitWork(view.id, by.trim(), note, selected);
      rememberName(by); setNote(''); setAsking(false); setBatch(receipt.batch);
      setMessage('용어 ' + receipt.count.toLocaleString() + '건을 신청했습니다.');
      setView(await getWork(view.id));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  if (!work) return <div className="std-page term-register">
    {error && <p className="std-error" role="alert">{error}</p>}
    <div className="gov-empty"><Sparkles size={26}/><h3>AI 용어 추천과 신청</h3>
      <p>원천 매핑 현황에서 최대 100행을 골라 넘기세요. 문서 인용 후보와 비표준 후보를 비교하고 영문명·약어·설명·도메인을 검토할 수 있습니다.</p>
      <p>{configured ? '작업을 열고 도우미에서 질문하거나 여러 행을 일괄 추천할 수 있습니다.' : setupHint}
        {!configured && !practice && <a className="text-button" href="/?view=models&tab=chat" target="_blank" rel="noreferrer">모델 연결</a>}</p>
      <WorkspaceLink className="button-secondary" to={{page: 'mapping'}} onNavigate={onNavigate}><ArrowLeft size={15}/>원천 매핑 현황</WorkspaceLink></div>
    {active && <RecentJobs onNavigate={onNavigate}/>}
    {!!recent?.length && <section className="design-recent" aria-label="최근 용어 등록 신청"><strong>최근 신청 작업</strong>
      {recent.slice(0, 6).map(item => <WorkspaceLink key={item.id} to={{page: 'register', work: item.id}} onNavigate={onNavigate}>
        <b>#{item.id}{item.origin && ' · ' + item.origin}{item.author && ' · ' + item.author}</b><span>{item.count.toLocaleString()}행 · {savedAt(item.created).slice(5)}</span></WorkspaceLink>)}
    </section>}
  </div>;
  return <div className="std-page term-register">
    <div className="gov-bar design-top">
      <h2>용어 등록 신청 #{work}</h2>
      {view && <span>{rows.length.toLocaleString()}행{view.author && ' · ' + view.author} · {savedAt(view.created)}</span>}
      <span className="std-spacer"/>
      <WorkspaceLink className="text-button" to={{page: 'mapping'}} onNavigate={onNavigate}><ArrowLeft size={14}/>원천 매핑 현황</WorkspaceLink>
    </div>
    {error && <p className="std-error" role="alert">{error}</p>}
    {message && <div className="gov-success" role="status">{message}
      {batch && <WorkspaceLink className="text-button" to={{page: 'candidates', batch}} onNavigate={onNavigate}>신청 #{batch} 보기</WorkspaceLink>}
      <button className="button-quiet" aria-label="알림 닫기" onClick={() => { setMessage(''); setBatch(undefined); }}><X size={15}/></button></div>}
    {!view ? !error && <p role="status">신청 작업을 읽는 중…</p> : <section className="panel design-sheet">
      <div className="term-toolbar">
        <FoldAgent folded={folded} toggle={()=>setFolded(!folded)}/>
        <strong>후보 비교</strong>
        <button type="button" className="plain-icon term-duplicates" disabled={busy || cellOpen || running}
          aria-label="사전 중복 후보만 보기" aria-pressed={filtered} onClick={toggleDuplicates}
          data-tip={filtered?'사전 중복 필터 해제':'저장값·추천 후보 중 승인 용어와 이름 또는 약어가 같은 행만 보기'}>
          <ListFilter size={16}/>{filtered && <span>사전 중복 {duplicateRows.length}행 <X size={13}/></span>}
        </button>
        <span className="term-hint">{running && folded ? (agent.progress?.stage || agent.progress?.done+'행 처리 중') :
          '후보 클릭으로 적용 · 두 번 클릭 또는 Enter로 편집 · Esc로 취소'}</span>
        {agent.visible && <button className="text-button" disabled={cellOpen} onClick={agent.reset}>{shownRows.length}행 표시 · 전체 보기</button>}
        <span className="std-spacer"/>
        <button className="button-primary" disabled={busy || cellOpen || running || !ready.length} onClick={() => { setError(''); setAsking(true); }}><Send size={15}/>{ready.length}행 신청 검토</button>
      </div>
      <AgentPanel folded={folded}>
      <RegistrationAgent key={view.id} agent={agent} view={view} models={models} targets={pending.length?pending:editable}
        again={!pending.length} editing={cellOpen} disabled={busy || cellOpen || !configured || !!missingModel} context={()=>setContext(true)} read={setReading}/>
      <div className="std-table-wrap term-table-wrap"><table className="std-table term-table">
        <thead><tr><th>원천 컬럼</th><th className="term-col is-standard">AI 추천 용어<small>문서 인용</small></th><th className="term-col is-nonstandard">비표준 용어<small>AI 추정</small></th>{TERM_COLUMNS.map((label,i) => i<3 ?
          <th key={label} className="term-detail">{label}<small>{i===2?'AI 추천 · 직접 입력':'사전 우선 · AI 보완'}</small></th> : <th key={label}>{label}</th>)}<th>상태</th></tr></thead>
        <tbody>{shownRows.map(row => {
          const processing=agent.progress?.active.includes(row.line);
          const waiting=agent.progress?.waiting.includes(row.line);
          const blocked=busy || cellOpen || !!editing || !!processing || !!waiting || locked(row);
          const chosen = chosenOf(row);
          const savedAfter = row.proposal?.version !== undefined && row.version > row.proposal.version;
          const stale=previousContext(row);
          const preview = locked(row) || row.name || stale || savedAfter || Object.values(row.origins ?? {}).includes('manual')
            ? undefined : row.proposal?.standard[0] ?? row.proposal?.nonstandard[0];
          const shown = preview || row;
          const draft = preview ? preview.draft_fields : undefined;
          const comparison = preview || chosen;
          const matches = preview ? preview.compare : row.compare ?? chosen?.compare;
          return <tr key={row.line}>
            <td>
              <div className="term-row-title">
                <small className="registration-line">{row.line}행{processing?' · '+(agent.progress?.steps[row.line] || '분석 중'):waiting?' · 대기 중':''}</small>
                {!locked(row) && <button className="plain-icon" disabled={blocked} aria-label={row.line+'행 '+(row.name?'고치기':'직접 입력')}
                  data-tip={row.name?'저장값 고치기':'용어 직접 입력'} onClick={() => setEditing({row})}><Pencil size={14}/></button>}
              </div>
              <div className="term-origin"><code>{row.column}</code><small>{[row.system,row.table].filter(Boolean).join('.')}</small>
                {row.korean && <small>기존 한글명 · {row.korean}</small>}</div>
              {previousContext(row) && <small className="std-code is-warn">이전 맥락 · 다시 추천 필요</small>}
              {preview && <small className="term-preview">미리보기 · {preview.name}</small>}
              {row.name && <details className="saved-term"><summary>저장값 · {row.name}</summary>
                {[row.english,row.abbr,row.domain,row.definition].filter(Boolean).join(' · ')}</details>}
              {row.proposal?.hits !== undefined && <details className="agent-trace"><summary>근거 {row.proposal.hits}곳 · 사전 {row.proposal.matches}건</summary>
                {row.proposal.instruction && <p>지시 · {row.proposal.instruction}</p>}
                {!!row.proposal.queries?.length && <p>검색어 · {row.proposal.queries.join(', ')}</p>}
                {row.proposal.review && <p>AI 검토 · {row.proposal.review}</p>}
                {row.proposal.errors.review && <p className="std-error">{row.proposal.errors.review}</p>}</details>}
            </td>
            <RegistrationCells row={row} chosen={chosen} preview={preview} stale={stale} blocked={blocked}
              editing={setCellOpen} save={(field,value)=>editCell(row,field,value,preview)}
              pick={item=>pick(row,item)} read={setReading}/>
            <td className="term-domain">{shown.domain || draft?.domain || (comparison?.domains.length ? <span className="std-code is-warn">{comparison.domains.length}개 중 선택</span> : '—')}{draft?.domain && <small>AI 추정</small>}</td>
            <td className="term-compare-cell">{filtered ? dictionaryMatches(row).map((item,i)=>
              <div className="term-match" key={i}><strong>{!('origin' in item)?'저장값':item.origin==='standard'?'문서 인용':'비표준'} · {item.name}</strong>
                <CompareCell items={item.compare}/></div>) : matches ? <>
              {comparison?.comparison && <p>AI 의견 · {comparison.comparison}</p>}
              <CompareCell items={matches}/></> : '—'}</td>
            <td><span className={'design-state is-' + row.state} data-tip={stateHelp[row.state]}>{states[row.state]}</span>
              {row.basis && <small>{row.basis}</small>}
              <div className="gov-row-actions">
                {configured && !missingModel && row.proposal && !locked(row) && <button className="button-quiet" aria-label={row.column + ' 다시 추천'}
                  data-tip="다시 추천" disabled={blocked || running} onClick={() => {setFolded(false);void agent.run([row]);}}><RefreshCw size={14}/></button>}
              </div></td>
          </tr>;
        })}</tbody>
      </table>
      {!shownRows.length && <p className="std-none">조건에 맞는 행이 없습니다. <button className="text-button" disabled={cellOpen} onClick={agent.reset}>전체 보기</button></p>}
      </div></AgentPanel>
    </section>}
    {active && toast && <div className="term-toast" role="status" aria-atomic="true">
      <Info size={16}/><span>{toast.text}</span>
      <button className="plain-icon" aria-label="토스트 닫기" onClick={()=>setToast(undefined)}><X size={14}/></button>
    </div>}
    {active && context && view && <ContextDialog view={view} close={() => setContext(false)} saved={next => { setView(next); setContext(false); }}/>}
    {active && editing && <EditDialog {...editing} close={() => setEditing(undefined)} save={save}/>}
    {active && asking && <TermReview rows={ready} by={by} setBy={setBy} note={note} setNote={setNote}
      busy={busy} error={error} close={() => setAsking(false)} confirm={submit}/>}
    {active && reading && <DocumentReader target={reading} close={() => setReading(undefined)}/>}
  </div>;
}
