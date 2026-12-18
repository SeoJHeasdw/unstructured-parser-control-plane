import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, FileText, Quote, RefreshCw, Search, Send, Sparkles, X } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { practice, RequestError, rememberedName, rememberName, savedAt } from './api';
import { canSubmit, locked, master, recentWork, stateHelp, states } from './designs';
import type { Work } from './designs';
import { useModelConfigured, setupHint } from './ai';
import { useSources } from './useSources';
import TermReview from './TermReview';
import { Transfer } from './Transfer';
import DocumentReader from './DocumentReader';
import type { SourceTarget } from './governance';
import { chooseRow, configureWork, getWork, submitWork, suggestRow } from './register';
import type { Candidate, Choice, WorkRow, WorkView } from './register';
import { CompareCell, Description, OriginCell, TERM_COLUMNS } from './TermColumns';
import './standards.css';
import './designs.css';

type Props = {active: boolean; work?: number; onNavigate: (route: WorkspaceRoute) => void};

function chosenOf(row: WorkRow): Candidate | undefined {
  if (!['AI 원문 인용','AI 비표준 추천'].includes(row.basis)) return;
  const list = row.basis === 'AI 원문 인용' ? row.proposal?.standard : row.proposal?.nonstandard;
  return list?.find(item => item.name === row.name);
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

function ContextDialog({view, close, saved}: {view: WorkView; close: () => void; saved: (next: WorkView) => void}) {
  const catalog = useSources(true);
  const [picked, setPicked] = useState<number[]>(view.documents);
  const [prompt, setPrompt] = useState(view.prompt);
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const linked = new Map(view.linked.map(doc => [doc.id, doc]));
  const others = catalog.sources.filter(s => !linked.has(s.id) && (!query.trim() ||
    [s.domain, s.folder, s.title].join(' ').toLowerCase().includes(query.trim().toLowerCase()))).slice(0, 80);
  const toggle = (id: number) => setPicked(prev => prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]);
  async function save() {
    setBusy(true); setError('');
    try { saved(await configureWork(view.id, prompt, picked)); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  }
  return <Modal open size="lg" title="맥락 문서와 지시" onClose={() => { if (!busy) close(); }}
    subtitle="표준 추천은 고른 문서에서 이 컬럼과 맞는 구간을 찾아 인용합니다. 비표준 추천은 문서와 지시 없이 컬럼 정보만 보냅니다."
    footer={<div className="std-dialog-foot">{error && <p className="std-error" role="alert">{error}</p>}<span className="std-spacer"/>
      <span>문서 {picked.length.toLocaleString()}개</span>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy} onClick={save}>저장</button></div>}>
    <div className="term-context">
      <section>
        <h3>연결된 문서 <small>테이블·컬럼 이름이 나오는 자료 · 기본으로 골라 둠</small></h3>
        {view.linked.length ? <ul>{view.linked.map(doc => <li key={doc.id}><label className="std-check">
          <input type="checkbox" checked={picked.includes(doc.id)} onChange={() => toggle(doc.id)}/>
          <FileText size={14}/>{doc.자료 ?? view.names[doc.id] ?? '#' + doc.id}
          <small>{doc.tokens.join(', ')} · {doc.rows.toLocaleString()}행과 연결</small></label></li>)}</ul> :
          <p className="std-blank">이 행들의 테이블·컬럼 이름이 나오는 업무 자료가 없습니다. 아래에서 직접 고르세요.</p>}
      </section>
      <section>
        <h3>다른 업무 자료 더하기 <small>빠뜨린 자료를 직접 고릅니다</small></h3>
        <label className="search-box"><Search size={15}/><input type="search" aria-label="업무 자료 검색" value={query}
          placeholder="영역, 폴더, 파일 이름" onChange={e => setQuery(e.target.value)}/></label>
        <ul>{others.map(s => <li key={s.id}><label className="std-check">
          <input type="checkbox" checked={picked.includes(s.id)} onChange={() => toggle(s.id)}/>
          <FileText size={14}/>{[s.domain, s.folder, s.title].filter(Boolean).join(' / ')}</label></li>)}</ul>
        {!catalog.sources.length && <p className="std-blank">등록한 업무 자료가 없습니다.</p>}
      </section>
      <label className="wide"><span>AI에게 줄 지시 <small>표준 추천에만 붙입니다</small></span>
        <textarea rows={3} maxLength={2000} value={prompt} placeholder="예) 정비팀이 쓰는 표현을 우선한다. 코드값 컬럼은 ‘코드’로 끝낸다."
          onChange={e => setPrompt(e.target.value)}/></label>
    </div>
  </Modal>;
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
      {candidate?.draft_fields && <p className="wide std-note is-warn">AI 추정 · {[
        candidate.draft_fields.english && '영문명', candidate.draft_fields.abbr && '영문 약어', candidate.draft_fields.domain && '도메인'
      ].filter(Boolean).join(' · ')}을 확인한 뒤 적용하세요. 표준 단어 등록은 별도입니다.</p>}
      {field('name', '용어')}{field('english', '영문명')}{field('abbr', '영문 약어', '비우면 단어 사전으로 계산')}{field('domain', '도메인', '예) 번호 V25')}{field('definition', '용어 설명')}
    </div>
  </Modal>;
}

/** 원천 매핑 현황에서 넘긴 행(100행까지)에 AI 추천 용어·비표준 용어를 받아 고르고 신청한다. */
export default function StandardsRegister({active, work, onNavigate}: Props) {
  const [view, setView] = useState<WorkView>();
  const [recent, setRecent] = useState<Work[]>();
  const configured = useModelConfigured(active);
  const [context, setContext] = useState(false);
  const [editing, setEditing] = useState<{row: WorkRow; candidate?: Candidate}>();
  const [reading, setReading] = useState<SourceTarget>();
  const [asking, setAsking] = useState(false);
  const [by, setBy] = useState(rememberedName), [note, setNote] = useState('');
  const [busy, setBusy] = useState(false), [progress, setProgress] = useState<{done: number; total: number}>();
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState(''), [message, setMessage] = useState(''), [batch, setBatch] = useState<number>();
  const stop = useRef(false);
  useEffect(() => {
    if (!active) return;
    let live = true;
    setError(''); setMessage(''); setBatch(undefined); setAsking(false); setEditing(undefined); setContext(false);
    setView(undefined); setBy(rememberedName()); setNote('');
    if (!work) {
      master().then(m => recentWork(m.design)).then(rows => { if (live) setRecent(rows); }, e => { if (live) setError((e as Error).message); });
    } else getWork(work).then(next => { if (live) setView(next); }, e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [active, work]);
  const rows = useMemo(() => view?.rows ?? [], [view]);
  const editable = rows.filter(row => !locked(row));
  const pending = editable.filter(row => !row.proposal);
  const ready = rows.filter(canSubmit);
  function replace(row: WorkRow) { setView(prev => prev && prev.id === work ? {...prev, rows: prev.rows.map(r => r.line === row.line ? row : r)} : prev); }
  async function run(targets: WorkRow[]) {
    if (!view || !targets.length || !configured) return;
    stop.current = false; setStopping(false); setBusy(true); setError(''); setMessage('');
    let done = 0, failed = 0, first = '', index = 0;
    setProgress({done, total: targets.length});
    async function worker() {
      while (!stop.current && index < targets.length) {
        const row = targets[index++];
        try { replace({...row, proposal: await suggestRow(view!.id, row.line)}); }
        catch (e) {
          failed++; first ||= row.column + ' · ' + (e as Error).message;
          if (!(e instanceof RequestError) || e.status !== 422) stop.current = true;
        }
        setProgress({done: ++done, total: targets.length});
      }
    }
    await Promise.all([worker(), worker()]);
    setProgress(undefined); setBusy(false);
    setMessage((stop.current ? '중지 · ' : '') + 'AI 추천 ' + (done - failed) + '행' + (failed ? ' · 실패 ' + failed + '행 · ' + first : ''));
  }
  async function save(choice: Choice) {
    if (!view) return;
    const row = await chooseRow(view.id, choice);
    const current = rows.find(r => r.line === choice.line);
    replace({...row, proposal: current?.proposal});
  }
  async function pick(row: WorkRow, item: Candidate) {
    setError('');
    if (Object.keys(item.draft_fields ?? {}).length) {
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
      <ol className="term-steps">
        <li><button className="button-secondary" disabled={busy} onClick={() => setContext(true)}><FileText size={15}/>맥락 문서 {view.documents.length}개 · 지시 {view.prompt ? '있음' : '없음'}</button></li>
        <li><button className="button-secondary std-ai-action" disabled={busy || !configured || !editable.length} data-tip={configured ? undefined : setupHint}
          onClick={() => run(pending.length ? pending : editable)}><Sparkles size={15}/>{pending.length ? '추천 전 ' + pending.length + '행' : '전체 ' + editable.length + '행 다시'} AI 추천</button></li>
        <li><span>후보 선택 또는 직접 입력</span></li>
        <li><button className="button-primary" disabled={busy || !ready.length} onClick={() => { setError(''); setAsking(true); }}><Send size={15}/>{ready.length}행 신청 검토</button></li>
      </ol>
      {!configured && <p className="std-note">{setupHint} {!practice && <a className="text-button" href="/?view=models&tab=chat" target="_blank" rel="noreferrer">모델 연결</a>}</p>}
      {configured && !view.documents.length && <p className="std-note is-warn">선택한 문서가 없어 비표준 후보만 추천합니다. 원문 인용 후보가 필요하면 맥락 문서를 선택하세요.</p>}
      <p className="std-note term-legend"><span><i className="term-swatch is-standard"/><b>AI 추천 용어</b> 고른 문서를 인용한 후보</span>
        <span><i className="term-swatch is-nonstandard"/><b>비표준 용어</b> 문서·지시 없이 컬럼 정보만으로 모델이 낸 후보 · 원문 없음</span>
        <span>사전값을 우선합니다. AI 추정값은 확인 후 적용하세요. 후보를 고르면 원천 행에 저장됩니다.</span></p>
      <div className="std-table-wrap term-table-wrap"><table className="std-table term-table">
        <thead><tr><th>원천 컬럼</th><th className="term-col is-standard">AI 추천 용어<small>문서 인용</small></th><th className="term-col is-nonstandard">비표준 용어<small>원문 없음</small></th>{TERM_COLUMNS.map(label => <th key={label}>{label}</th>)}<th>상태</th></tr></thead>
        <tbody>{rows.map(row => {
          const chosen = chosenOf(row);
          const preview = !locked(row) && !row.name && (row.proposal?.standard[0] ?? row.proposal?.nonstandard[0]);
          const shown = preview || row;
          const draft = preview ? preview.draft_fields : undefined;
          const comparison = preview || chosen;
          const matches = preview ? preview.compare : row.compare ?? chosen?.compare;
          return <tr key={row.line}>
            <td><OriginCell sources={[{system: row.system ?? '', table: row.table, column: row.column}]} korean={row.korean}/>
              {preview && <small className="term-preview">미리보기 · {preview.name}</small>}
              {row.name && <small>저장값 · {row.name}</small>}
              {!locked(row) && <button className="text-button" disabled={busy} onClick={() => setEditing({row})}>{row.name ? '고치기' : '직접 입력'}</button>}
            </td>
            <td className="term-col is-standard"><Choices row={row} kind="standard" items={row.proposal?.standard ?? []} error={row.proposal?.errors.standard} busy={busy || locked(row)} pick={item => pick(row, item)} read={setReading}/></td>
            <td className="term-col is-nonstandard"><Choices row={row} kind="nonstandard" items={row.proposal?.nonstandard ?? []} error={row.proposal?.errors.nonstandard} busy={busy || locked(row)} pick={item => pick(row, item)} read={setReading}/></td>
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
                  data-tip="다시 추천" disabled={busy} onClick={() => run([row])}><RefreshCw size={14}/></button>}
              </div></td>
          </tr>;
        })}</tbody>
      </table></div>
    </section>}
    {active && context && view && <ContextDialog view={view} close={() => setContext(false)} saved={next => { setView(next); setContext(false); }}/>}
    {active && editing && <EditDialog {...editing} close={() => setEditing(undefined)} save={save}/>}
    {active && asking && <TermReview rows={ready} by={by} setBy={setBy} note={note} setNote={setNote}
      busy={busy} error={error} close={() => setAsking(false)} confirm={submit}/>}
    <Transfer title="AI 추천 중" value={progress && {stage: progress.done + ' / ' + progress.total + '행', percent: Math.floor(progress.done * 100 / progress.total)}}
      onStop={() => { stop.current = true; setStopping(true); }} stopping={stopping}/>
    {active && reading && <DocumentReader target={reading} close={() => setReading(undefined)}/>}
  </div>;
}
