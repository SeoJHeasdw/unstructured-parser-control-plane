import { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, Quote, RefreshCw, Send, Sparkles, X } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { practice, rememberedName, rememberName, savedAt } from './api';
import { canSubmit, locked, master, recentWork, stateHelp, states } from './designs';
import type { Work } from './designs';
import { useModelConfigured, setupHint } from './ai';
import RegistrationAgent, { useRegistrationAgent } from './RegistrationAgent';
import ContextDialog from './ContextDialog';
import RecommendationBoard, { RecentJobs } from './RecommendationBoard';
import TermReview from './TermReview';
import DocumentReader from './DocumentReader';
import type { SourceTarget } from './governance';
import { chooseRow, getWork, submitWork } from './register';
import type { Candidate, Choice, WorkRow, WorkView } from './register';
import { CompareCell, Description, OriginCell, TERM_COLUMNS } from './TermColumns';
import './standards.css';
import './designs.css';

type Props = {active: boolean; work?: number; onNavigate: (route: WorkspaceRoute) => void};

function chosenOf(row: WorkRow): Candidate | undefined {
  if (!['AI 원문 인용','AI 비표준 추천'].includes(row.basis)) return;
  const list = row.basis === 'AI 원문 인용' ? row.proposal?.standard : row.proposal?.nonstandard;
  return list?.find(item => item.name === row.name && item.definition === row.definition &&
    (item.abbr || item.draft_fields?.abbr || '') === row.abbr && (item.domain || item.draft_fields?.domain || '') === row.domain &&
    (item.english || item.draft_fields?.english || '') === (row.english ?? '') && item.target?.passage === row.target?.passage);
}

function Choices({row, items, error, kind, busy, pick, read}: {
  row: WorkRow; items: Candidate[]; error?: string; kind: 'standard' | 'nonstandard'; busy: boolean;
  pick: (item: Candidate) => void; read: (target: SourceTarget) => void;
}) {
  if (!row.proposal) return <span className="std-blank">추천 전</span>;
  if (!items.length) return <span className="std-blank">{error || (kind === 'standard' ? '근거 있는 후보 없음' : '후보 없음')}</span>;
  return <div className="term-choices">{items.map(item => {
    const on = chosenOf(row) === item;
    return <div key={item.name} className={'term-choice' + (on ? ' is-on' : '') + (kind === 'nonstandard' ? ' is-inferred' : '')}>
      <button type="button" aria-pressed={on} disabled={busy} title={item.definition + (item.reason ? '\n' + item.reason : '')}
        onClick={() => pick(item)}>{item.name}</button>
      {item.target && <button type="button" className="button-quiet" aria-label={item.name + ' 인용 원문'} data-tip={item.citation}
        onClick={() => read(item.target!)}><Quote size={13}/></button>}
      {!!item.unknown.length && <small className="std-code is-warn" data-tip="단어 사전에 없는 말이라 약어를 계산하지 못했습니다">미등록 {item.unknown.join(', ')}</small>}
    </div>;
  })}</div>;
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
      {candidate && row.name && <div className="wide prior-term"><b>현재 저장값</b>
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
  const configured = useModelConfigured(active);
  const [context, setContext] = useState(false);
  const [editing, setEditing] = useState<{row: WorkRow; candidate?: Candidate}>();
  const [reading, setReading] = useState<SourceTarget>();
  const [asking, setAsking] = useState(false);
  const [by, setBy] = useState(rememberedName), [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [folded,setFolded] = useState(false);
  const [error, setError] = useState(''), [message, setMessage] = useState(''), [batch, setBatch] = useState<number>();
  const agent = useRegistrationAgent(view,active,(line,proposal)=>setView(prev=>prev && prev.id===work ?
    {...prev,rows:prev.rows.map(r=>r.line===line?{...r,proposal}:r)}:prev));
  const running = !!agent.progress;
  useEffect(() => {
    if (!active) return;
    let live = true;
    setError(''); setMessage(''); setBatch(undefined); setAsking(false); setEditing(undefined); setContext(false);
    setFolded(false); setReading(undefined); setView(undefined); setBy(rememberedName()); setNote('');
    if (!work) {
      master().then(m => recentWork(m.design)).then(rows => { if (live) setRecent(rows); }, e => { if (live) setError((e as Error).message); });
    } else getWork(work).then(next => { if (live) setView(next); }, e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [active, work]);
  const rows = useMemo(() => view?.rows ?? [], [view]);
  const shownRows = agent.visible ? rows.filter(row=>agent.visible!.includes(row.line)) : rows;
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
  async function pick(row: WorkRow, item: Candidate) {
    setError('');
    if (row.name || Object.keys(item.draft_fields ?? {}).length || item.domains.length>1) {
      setEditing({row, candidate: item});
      return;
    }
    setBusy(true);
    try {
      await save({line: row.line, version: row.version, name: item.name, english: item.english, abbr: item.abbr, definition: item.definition,
        domain: item.domain, origin: item.origin, ...(item.target ? {target: item.target} : {})});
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
      <p>{configured ? '생성 모델 설정됨 · 작업을 열고 AI 추천을 누르면 실행합니다.' : setupHint}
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
        <button className="text-button" onClick={()=>setFolded(!folded)}>{folded?'도우미 열기':'도우미 접기'}</button>
        <button className="button-secondary std-ai-action" disabled={busy || running || !configured || !editable.length} data-tip={configured ? undefined : setupHint}
          onClick={() => {setFolded(false);void agent.run(pending.length ? pending : editable);}}><Sparkles size={15}/>{pending.length ? (pending.some(previousContext)?'맥락 변경·미완료 ':'추천 전 ') + pending.length + '행' : '전체 ' + editable.length + '행 다시'} AI 추천</button>
        {agent.visible && <button className="text-button" onClick={agent.reset}>{shownRows.length}행 표시 · 전체 보기</button>}
        <span className="std-spacer"/>
        <button className="button-primary" disabled={busy || running || !ready.length} onClick={() => { setError(''); setAsking(true); }}><Send size={15}/>{ready.length}행 신청 검토</button>
      </div>
      {!configured && <p className="std-note">{setupHint} {!practice && <a className="text-button" href="/?view=models&tab=chat" target="_blank" rel="noreferrer">모델 연결</a>}</p>}
      {configured && !view.documents.length && <p className="std-note is-warn">선택한 문서가 없어 비표준 후보만 추천합니다. 원문 인용 후보가 필요하면 맥락 문서를 선택하세요.</p>}
      <p className="std-note term-legend"><span><i className="term-swatch is-standard"/><b>AI 추천 용어</b> 고른 문서를 인용한 후보</span>
        <span><i className="term-swatch is-nonstandard"/><b>비표준 용어</b> 같은 맥락에서 표준 규칙을 풀어 제안한 업무 표현 · AI 추정</span>
        <span>후보를 눌러 적용하세요. 신청 검토에는 저장값이 들어갑니다.</span></p>
      <div className={'registration-layout'+(folded?' is-folded':'')}>
      <RegistrationAgent key={view.id} agent={agent} view={view} disabled={busy || !configured} context={()=>setContext(true)} read={setReading}/>
      <div className="std-table-wrap term-table-wrap"><table className="std-table term-table">
        <thead><tr><th>원천 컬럼</th><th className="term-col is-standard">AI 추천 용어<small>문서 인용</small></th><th className="term-col is-nonstandard">비표준 용어<small>AI 추정</small></th>{TERM_COLUMNS.map(label => <th key={label}>{label}</th>)}<th>상태</th></tr></thead>
        <tbody>{shownRows.map(row => {
          const processing=agent.progress?.active.includes(row.line);
          const waiting=agent.progress?.waiting.includes(row.line);
          const blocked=busy || !!processing || !!waiting || locked(row);
          const chosen = chosenOf(row);
          const savedAfter = row.proposal?.version !== undefined && row.version > row.proposal.version;
          const preview = !locked(row) && !chosen && !savedAfter && (row.proposal?.standard[0] ?? row.proposal?.nonstandard[0]);
          const shown = preview || row;
          const draft = preview ? preview.draft_fields : undefined;
          const comparison = preview || chosen;
          const matches = preview ? preview.compare : row.compare ?? chosen?.compare;
          return <tr key={row.line}>
            <td><small className="registration-line">{row.line}행{processing?' · 분석 중':waiting?' · 대기 중':''}</small><OriginCell sources={[{system: row.system ?? '', table: row.table, column: row.column}]} korean={row.korean}/>
              {previousContext(row) && <small className="std-code is-warn">이전 맥락 · 다시 추천 필요</small>}
              {preview && <small className="term-preview">미리보기 · {preview.name}</small>}
              {row.name && <details className="saved-term"><summary>저장값 · {row.name}</summary>
                {[row.english,row.abbr,row.domain,row.definition].filter(Boolean).join(' · ')}</details>}
              {row.proposal?.hits !== undefined && <details className="agent-trace"><summary>근거 {row.proposal.hits}곳 · 사전 {row.proposal.matches}건</summary>
                {row.proposal.instruction && <p>지시 · {row.proposal.instruction}</p>}
                {!!row.proposal.queries?.length && <p>검색어 · {row.proposal.queries.join(', ')}</p>}
                {row.proposal.review && <p>AI 검토 · {row.proposal.review}</p>}
                {row.proposal.errors.review && <p className="std-error">{row.proposal.errors.review}</p>}</details>}
              {!locked(row) && <button className="text-button" disabled={blocked} onClick={() => setEditing({row})}>{row.name ? '고치기' : '직접 입력'}</button>}
            </td>
            <td className="term-col is-standard"><Choices row={row} kind="standard" items={row.proposal?.standard ?? []} error={row.proposal?.errors.standard} busy={blocked || previousContext(row)} pick={item => pick(row, item)} read={setReading}/></td>
            <td className="term-col is-nonstandard"><Choices row={row} kind="nonstandard" items={row.proposal?.nonstandard ?? []} error={row.proposal?.errors.nonstandard} busy={blocked || previousContext(row)} pick={item => pick(row, item)} read={setReading}/></td>
            <td className="term-english">{shown.english || draft?.english || '—'}{draft?.english && <small>AI 추정</small>}</td>
            <td>{shown.abbr || draft?.abbr ? <code>{shown.abbr || draft?.abbr}</code> : shown.name ? <span className="std-code is-warn">약어 확인 필요</span> : '—'}{draft?.abbr && <small>AI 추정</small>}</td>
            <td className="std-desc"><Description text={shown.definition}/></td>
            <td className="term-domain">{shown.domain || draft?.domain || (comparison?.domains.length ? <span className="std-code is-warn">{comparison.domains.length}개 중 선택</span> : '—')}{draft?.domain && <small>AI 추정</small>}</td>
            <td className="term-compare-cell">{matches ? <>
              {comparison?.comparison && <p>AI 의견 · {comparison.comparison}</p>}
              <CompareCell items={matches}/></> : '—'}</td>
            <td><span className={'design-state is-' + row.state} data-tip={stateHelp[row.state]}>{states[row.state]}</span>
              {row.basis && <small>{row.basis}</small>}
              <div className="gov-row-actions">
                {configured && row.proposal && !locked(row) && <button className="button-quiet" aria-label={row.column + ' 다시 추천'}
                  data-tip="다시 추천" disabled={busy || running} onClick={() => {setFolded(false);void agent.run([row]);}}><RefreshCw size={14}/></button>}
              </div></td>
          </tr>;
        })}</tbody>
      </table>
      {!shownRows.length && <p className="std-none">조건에 맞는 행이 없습니다. <button className="text-button" onClick={agent.reset}>전체 보기</button></p>}
      </div></div>
    </section>}
    {active && context && view && <ContextDialog view={view} close={() => setContext(false)} saved={next => { setView(next); setContext(false); }}/>}
    {active && editing && <EditDialog {...editing} close={() => setEditing(undefined)} save={save}/>}
    {active && asking && <TermReview rows={ready} by={by} setBy={setBy} note={note} setNote={setNote}
      busy={busy} error={error} close={() => setAsking(false)} confirm={submit}/>}
    {active && reading && <DocumentReader target={reading} close={() => setReading(undefined)}/>}
  </div>;
}
