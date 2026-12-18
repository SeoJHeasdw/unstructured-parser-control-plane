import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, FileText, Quote, RefreshCw, Search, Send, Sparkles, X } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { RequestError, rememberedName, rememberName, savedAt } from './api';
import { master, recentWork, stateHelp, states } from './designs';
import type { Work } from './designs';
import { modelStatus, setupHint } from './ai';
import { useSources } from './useSources';
import { Transfer } from './Transfer';
import DocumentReader from './DocumentReader';
import type { SourceTarget } from './governance';
import { chooseRow, configureWork, getWork, submitWork, suggestRow } from './register';
import type { Candidate, Choice, WorkRow, WorkView } from './register';
import { CompareCell, Description, OriginCell, SHARED_TERM_COLUMNS } from './TermColumns';
import './standards.css';
import './designs.css';

type Props = {active: boolean; work?: number; onNavigate: (route: WorkspaceRoute) => void};

function chosenOf(row: WorkRow): Candidate | undefined {
  const all = [...row.proposal?.standard ?? [], ...row.proposal?.nonstandard ?? []];
  return all.find(item => item.name === row.name && (row.basis === 'AI 원문 인용' ? item.origin === 'standard' : row.basis === 'AI 비표준 추천' ? item.origin === 'nonstandard' : true));
}

function Choices({row, items, error, kind, busy, pick, read}: {
  row: WorkRow; items: Candidate[]; error?: string; kind: 'standard' | 'nonstandard'; busy: boolean;
  pick: (item: Candidate) => void; read: (target: SourceTarget) => void;
}) {
  if (!row.proposal) return <span className="std-blank">추천 전</span>;
  if (!items.length) return <span className="std-blank" title={error}>{kind === 'standard' ? '근거 있는 후보 없음' : '후보 없음'}</span>;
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

function EditDialog({row, close, save}: {row: WorkRow; close: () => void; save: (choice: Choice) => Promise<void>}) {
  const chosen = chosenOf(row);
  const [values, setValues] = useState({name: row.name, english: row.english ?? chosen?.english ?? '', abbr: row.abbr,
    definition: row.definition ?? '', domain: row.domain});
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const sameName = values.name.trim() === row.name;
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
      {field('name', '용어')}{field('english', '영문명')}{field('abbr', '영문 약어', '비우면 단어 사전으로 계산')}{field('domain', '도메인', '예) 번호 V25')}{field('definition', '용어 설명')}
    </div>
  </Modal>;
}

/** 원천 매핑 현황에서 넘긴 행(100행까지)에 AI 추천 용어·비표준 용어를 받아 고르고 신청한다. */
export default function StandardsRegister({active, work, onNavigate}: Props) {
  const [view, setView] = useState<WorkView>();
  const [recent, setRecent] = useState<Work[]>();
  const [configured, setConfigured] = useState(false);
  const [context, setContext] = useState(false);
  const [editing, setEditing] = useState<WorkRow>();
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
    modelStatus().then(s => { if (live) setConfigured(s.configured); }, () => { if (live) setConfigured(false); });
    return () => { live = false; };
  }, [active]);
  useEffect(() => {
    if (!active) return;
    let live = true;
    setError('');
    if (!work) {
      setView(undefined);
      master().then(m => recentWork(m.design)).then(rows => { if (live) setRecent(rows); }, e => { if (live) setError((e as Error).message); });
    } else getWork(work).then(next => { if (live) setView(next); }, e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [active, work]);
  const rows = useMemo(() => view?.rows ?? [], [view]);
  const pending = rows.filter(row => !row.proposal);
  const ready = rows.filter(row => row.state === 'ready' || row.state === 'reviewed');
  function replace(row: WorkRow) { setView(prev => prev && {...prev, rows: prev.rows.map(r => r.line === row.line ? row : r)}); }
  async function run(targets: WorkRow[]) {
    if (!view || !targets.length) return;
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
    try {
      await save({line: row.line, version: row.version, name: item.name, english: item.english, abbr: item.abbr, definition: item.definition,
        domain: item.domain, origin: item.origin, ...(item.target ? {target: item.target} : {})});
    } catch (e) { setError((e as Error).message); }
  }
  async function submit() {
    if (!view) return;
    setBusy(true); setError('');
    try {
      const receipt = await submitWork(view.id, by.trim(), note);
      rememberName(by); setAsking(false); setBatch(receipt.batch);
      setMessage('용어 ' + receipt.count.toLocaleString() + '건을 신청했습니다.');
      setView(await getWork(view.id));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  if (!work) return <div className="std-page term-register">
    {error && <p className="std-error" role="alert">{error}</p>}
    <div className="gov-empty"><Sparkles size={26}/><h3>원천 매핑 현황에서 행을 골라 넘기세요</h3>
      <p>용어가 빈 행을 거르고 고른 뒤 ‘용어 등록 신청으로’를 누르면 한 번에 100행까지 이곳으로 넘어옵니다.</p>
      <WorkspaceLink className="button-secondary" to={{page: 'mapping'}} onNavigate={onNavigate}><ArrowLeft size={15}/>원천 매핑 현황</WorkspaceLink></div>
    {!!recent?.length && <section className="design-recent" aria-label="최근 용어 등록 신청"><strong>최근 신청 작업</strong>
      {recent.slice(0, 6).map(item => <WorkspaceLink key={item.id} to={{page: 'register', work: item.id}} onNavigate={onNavigate}>
        <b>#{item.id} · {item.author}</b><span>{item.count.toLocaleString()}행 · {savedAt(item.created).slice(5)}</span></WorkspaceLink>)}
    </section>}
  </div>;
  return <div className="std-page term-register">
    <div className="gov-bar design-top">
      <h2>용어 등록 신청 #{work}</h2>
      {view && <span>{rows.length.toLocaleString()}행 · {view.author} · {savedAt(view.created)}</span>}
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
        <li><button className="button-secondary" disabled={busy || !configured || !rows.length} data-tip={configured ? undefined : setupHint}
          onClick={() => run(pending.length ? pending : rows)}><Sparkles size={15}/>{pending.length ? '추천 전 ' + pending.length + '행' : '전체 ' + rows.length + '행 다시'} AI 추천</button></li>
        <li><span>후보를 눌러 고르고, 필요하면 ‘고치기’로 설명·도메인을 다듬습니다.</span></li>
        <li><button className="button-primary" disabled={busy || !ready.length} onClick={() => setAsking(true)}><Send size={15}/>{ready.length}행 신청</button></li>
      </ol>
      {!configured && <p className="std-note">{setupHint}</p>}
      <p className="std-note term-legend"><span><i className="term-swatch is-standard"/><b>AI 추천 용어</b> 고른 문서를 인용한 후보</span>
        <span><i className="term-swatch is-nonstandard"/><b>비표준 용어</b> 문서·지시 없이 컬럼 정보만으로 모델이 낸 후보 · 원문 없음</span>
        <span>영문명·영문 약어·도메인·비교는 사전으로 계산합니다.</span></p>
      <div className="std-table-wrap term-table-wrap"><table className="std-table term-table">
        <thead><tr><th>원천 컬럼</th><th className="term-col is-standard">AI 추천 용어<small>문서 인용</small></th><th className="term-col is-nonstandard">비표준 용어<small>원문 없음</small></th>{SHARED_TERM_COLUMNS.map(label => <th key={label}>{label}</th>)}<th>상태</th></tr></thead>
        <tbody>{rows.map(row => {
          const chosen = chosenOf(row);
          return <Fragment key={row.line}><tr>
            <td><OriginCell sources={[{system: row.system ?? '', table: row.table, column: row.column}]} korean={row.korean}/></td>
            <td className="term-col is-standard"><Choices row={row} kind="standard" items={row.proposal?.standard ?? []} error={row.proposal?.errors.standard} busy={busy} pick={item => pick(row, item)} read={setReading}/></td>
            <td className="term-col is-nonstandard"><Choices row={row} kind="nonstandard" items={row.proposal?.nonstandard ?? []} error={row.proposal?.errors.nonstandard} busy={busy} pick={item => pick(row, item)} read={setReading}/></td>
            <td className="term-english">{row.english || chosen?.english || <span className="std-blank">—</span>}</td>
            <td>{row.abbr ? <code>{row.abbr}</code> : row.name ? <span className="std-code is-warn">약어 확인 필요</span> : <span className="std-blank">—</span>}</td>
            <td className="std-desc"><Description text={row.definition}/></td>
            <td className="term-domain">{row.domain || (chosen?.domains.length ? <span className="std-code is-warn">{chosen.domains.length}개 중 선택</span> : <span className="std-blank">—</span>)}</td>
            <td className="term-compare-cell"><CompareCell items={chosen?.compare}/></td>
            <td><span className={'design-state is-' + row.state} data-tip={stateHelp[row.state]}>{states[row.state]}</span>
              {row.name && <small>{row.name}{row.basis && ' · ' + row.basis}</small>}
              <div className="gov-row-actions">
                {row.name && !['pending', 'approved'].includes(row.state) && <button className="text-button" disabled={busy} onClick={() => setEditing(row)}>고치기</button>}
                {configured && row.proposal && !['pending', 'approved'].includes(row.state) && <button className="button-quiet" aria-label={row.column + ' 다시 추천'}
                  data-tip="다시 추천" disabled={busy} onClick={() => run([row])}><RefreshCw size={14}/></button>}
              </div></td>
          </tr></Fragment>;
        })}</tbody>
      </table></div>
    </section>}
    {active && context && view && <ContextDialog view={view} close={() => setContext(false)} saved={next => { setView(next); setContext(false); }}/>}
    {active && editing && <EditDialog row={editing} close={() => setEditing(undefined)} save={save}/>}
    {active && asking && <Modal open submitOnEnter title="용어 등록 신청" onClose={() => { if (!busy) setAsking(false); }}
      footer={<div className="std-dialog-foot"><span className="std-spacer"/><button className="button-quiet" disabled={busy} onClick={() => setAsking(false)}>취소</button>
        <button className="button-primary" disabled={busy || !by.trim()} onClick={submit}>{ready.length}행 신청하기</button></div>}>
      <div className="gov-form"><p className="wide">용어와 영문 약어를 갖춘 {ready.length}행을 거버넌스팀 승인 관리의 용어 신청으로 보냅니다.
        {rows.length - ready.length > 0 && ' 나머지 ' + (rows.length - ready.length) + '행(약어 확인 필요·추천 전)은 보내지 않습니다.'}</p>
        <label className="wide">요청자<input maxLength={40} value={by} onChange={e => setBy(e.target.value)}/></label>
        <label className="wide">신청 사유<input maxLength={120} value={note} onChange={e => setNote(e.target.value)}/></label>
        {error && <p className="std-error wide" role="alert">{error}</p>}</div>
    </Modal>}
    <Transfer title="AI 추천 중" value={progress && {stage: progress.done + ' / ' + progress.total + '행', percent: Math.floor(progress.done * 100 / progress.total)}}
      onStop={() => { stop.current = true; setStopping(true); }} stopping={stopping}/>
    {active && reading && <DocumentReader target={reading} close={() => setReading(undefined)}/>}
  </div>;
}
