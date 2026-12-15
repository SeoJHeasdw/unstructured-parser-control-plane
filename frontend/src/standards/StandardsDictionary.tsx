import { useUpdates } from './sync';
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import RelationExplorer from './RelationExplorer';
import type { Point } from './RelationExplorer';
import { Network, History, Maximize2, Plus, ArrowRight, BookOpen, Pencil, Trash2, ChevronDown, ClipboardPaste, FileSpreadsheet, LoaderCircle, Search } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import DefinitionCleanup from './DefinitionCleanup';
import { TermDetails } from './TermControls';
import { send, sourcePathText, dictionaryXlsx, getEntries, getEntryChoices, previewDictionary, rememberedName, rememberName, RequestError, savedAt } from './api';
import type { DictionarySummary, Entry, Kind, Preview } from './api';
import { PasteBox, useDictionary, useFileDrop } from './shared';
import type { Incoming, ShapeChoice } from './shared';
import StandardsReview from './StandardsReview';
import ColumnFilter, { FilterSummary } from './ColumnFilter';
import { encodeRules } from './columnFilters';
import type { ColumnRules, FilterSource } from './columnFilters';
import { DictionaryCell, EditBar, useCellEdits, cell } from './DictionaryCells';
import EntryEditor from './EntryEditor';
import type { Edit } from './EntryEditor';
import { propose, kinds, getBatches } from './governance';
import type { Receipt } from './governance';
import './standards.css';
import './catalog.css';

const PAGE = 200;
const COLUMNS: Record<Kind, { key: keyof Entry; label: string; code?: boolean }[]> = {
  domains: [{ key:'name',label:'분류어' }, { key:'domain',label:'표준도메인',code:true }],
  words: [{ key: 'id', label: '단어 ID' }, { key: 'name', label: '단어명' }, { key: 'abbr', label: '영문 약어', code: true }, { key: 'english', label: '영문명' },
    {key:'classifier',label:'분류어 여부'}, { key: 'synonyms', label: '이음동의어' }, { key: 'forbidden', label: '금칙어' }, { key: 'description', label: '단어 정의' }],
  terms: [{key:'name',label:'용어명'}, {key:'sources',label:'원천 매핑'}, {key:'domain',label:'도메인'},
    {key:'description',label:'용어 설명'}, {key:'words',label:'단어 조합'}, {key:'abbr',label:'영문 약어',code:true}, {key:'english',label:'영문명'}],
};
const PLACEHOLDER: Record<Kind, string> = {
  domains: '분류어\t표준도메인\n명\tV10\n명\tV50',
  words: '삭제여부\t단어 ID\t표준단어명\t영문약어명\t영문명\t이음동의어\t금칙어\t단어 정의\t분류어 여부\nN\tW01\t고객\tCUST\tCustomer\t손님\t\t상품을 사는 사람\tN\nN\tW02\t번호\tNO\tNumber\t\t\t차례를 나타내는 수\tY',
  terms: 'ID\t용어\t단어 조합\t영문명\t약어\t도메인\t원천 매핑\t용어 설명\n1\t고객 번호\t고객+번호\tCustomer Number\tCUST_NO\t번호 V10\tSHOP.ORD.CUSTOMER_NO\t고객을 식별하는 번호',
};

function EntryTable({ kind, entries, edit, history, duplicate, explore, edits, filters }: { filters?: FilterSource; edits?:ReturnType<typeof useCellEdits>; explore?: (row:Entry, path?:string)=>void; duplicate?: (entry:Entry) => void; history?: (value: string) => void; kind: Kind; entries: Entry[]; edit?: (entry: Entry, remove: boolean) => void }) {
  const [expanded,setExpanded] = useState<number[]>([]);
  const term = kind === 'terms';
  const detailLabel = term ? '사용처·근거' : '사용 용어';
  const rowName = (entry:Entry) => {
    const context = kind === 'domains' ? entry.domain : entry.id || entry.sources?.map(sourcePathText).join(', ');
    return [entry.name,context].filter(Boolean).join(' ');
  };
  const columns = COLUMNS[kind].filter(column => !!edits || term || column.key === 'classifier' || column.key === 'name' || column.key === 'abbr' || entries.some(entry => cell(entry, column.key)));
  return <div className="std-table-wrap"><table className="std-table is-compact">
    <thead><tr>{!edit && <th scope="col">줄</th>}{columns.map(column => <th key={column.key} scope="col">{column.label}<ColumnFilter column={column.key} label={column.label} source={filters}/></th>)}
      {edit && <th scope="col">탐색 · 변경 요청</th>}</tr></thead>
    <tbody>{entries.map(entry => <Fragment key={entry.line}><tr>
      {!edit && <td className="std-line">{entry.line}</td>}
      {columns.map(column => <DictionaryCell key={column.key} entry={entry} column={column} edits={edits}>
        {term && column.key === 'name' ? <>
          <button className="text-button gov-expand" aria-expanded={expanded.includes(entry.line)}
            onClick={() => setExpanded(prev => prev.includes(entry.line) ? prev.filter(n => n !== entry.line) : [...prev,entry.line])}>
            <ChevronDown size={15}/>{entry.name}</button>
          {(entry.id || !!entry.checks?.length) && <small className="catalog-id">{entry.id}
            {!!entry.checks?.length && <span data-tip={entry.checks.join(' · ')}>확인 {entry.checks.length}건</span>}</small>}</>
        : column.key === 'sources' ? entry.sources?.length ? <div className="gov-paths">
          {entry.sources.slice(0,2).map(row => <code key={sourcePathText(row)}>{!row.system && <span className="std-code is-warn">시스템 미상</span>} {sourcePathText(row)} {explore && <button className="rel-path" aria-label={sourcePathText(row)+' 관계 보기'} onClick={() => explore(entry,sourcePathText(row))}><Network size={13}/></button>}</code>)}
          {entry.sources.length > 2 && <small>외 {entry.sources.length-2}건</small>}</div> : <span className="std-blank">미연결</span>
        : cell(entry, column.key) ? column.code ? <code>{cell(entry, column.key)}</code> : cell(entry, column.key) : <span className="std-blank">—</span>}</DictionaryCell>)}
      {edit && <td><div className="gov-row-actions">
        {explore && <button className="rel-launch" aria-label={rowName(entry)+' '+detailLabel} onClick={() => explore(entry)}><Network size={16}/>{detailLabel}</button>}
        <button disabled={!!edits?.draft?.rows[entry.line]} aria-label={rowName(entry) + ' 수정'} className="text-button" onClick={() => edit(entry, false)}><Pencil size={14}/> 수정</button>
        {history && <button className="text-button" data-tip="이 이름으로 변경 이력 검색" aria-label={rowName(entry) + ' 이력'} onClick={() => history(entry.name)}><History size={15}/></button>}
        <button disabled={!!edits?.draft?.rows[entry.line]} aria-label={rowName(entry) + ' 삭제'} className="button-quiet" onClick={() => edit(entry, true)}><Trash2 size={15}/></button>
      </div></td>}
    </tr>{term && expanded.includes(entry.line) && <tr><td colSpan={columns.length + 1}><TermDetails entry={entry}/>
      {edit && duplicate && <div className="catalog-related">
        <button className="text-button" onClick={() => edit({...entry,sources:[...(entry.sources ?? []),{system:'',table:'',column:''}]},false)}>이 용어에 원천 추가</button>
        <button className="text-button" onClick={() => duplicate(entry)}>같은 이름으로 새 용어 신청</button>
      </div>}</td></tr>}</Fragment>)}</tbody>
  </table></div>;
}

function IssueChips({ summary }: { summary: Pick<DictionarySummary, 'issue_counts' | 'issue_labels'> }) {
  const codes = Object.keys(summary.issue_counts);
  if (!codes.length) return <span className="std-code is-ok">사전 자체의 문제 없음</span>;
  return <span className="std-codes">{codes.map(code => <span key={code} className={`std-code is-${code === 'repeated' ? 'info' : 'warn'}`}>
    {summary.issue_labels[code] ?? code} <b>{summary.issue_counts[code].toLocaleString()}</b></span>)}</span>;
}

function ImportDialog({ kind, label, current, incoming, onClose, onSaved, onConflict }: {
  kind: Kind; label: string; current: DictionarySummary | null; incoming: Incoming; onClose: () => void; onSaved: (summary: Receipt) => void; onConflict: () => void;
}) {
  const [text, setText] = useState('');
  const [prefixes,setPrefixes] = useState<Record<number,string>>({});
  const [replace, setReplace] = useState(false);
  const [name, setName] = useState('');
  const [by, setBy] = useState(rememberedName);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [read, setRead] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const ticket = useRef(0);
  const fresh = preview && read === text;

  async function look(choice?: ShapeChoice) {
    if (!text.trim()) return;
    const mine = ++ticket.current;
    setBusy(true); setError('');
    try {
      const next = await previewDictionary(kind, { text, ...choice });
      if (mine === ticket.current) { setPreview(next); setPrefixes({}); setRead(text); }
    } catch (e) {
      if (mine === ticket.current) { setError((e as Error).message); setPreview(null); }
    } finally {
      if (mine === ticket.current) setBusy(false);
    }
  }

  useEffect(() => {
    if (!text.trim()) { ticket.current++; setPreview(null); setRead(null); setBusy(false); return; }
    const timer = window.setTimeout(() => { look(); }, 250);
    return () => { ticket.current++; window.clearTimeout(timer); };
  }, [text]); // eslint-disable-line react-hooks/exhaustive-deps
  async function save() {
    if (!preview) return;
    setBusy(true); setError('');
    rememberName(by);
    try {
      onSaved(await propose(kind, { mode: replace ? 'replace' : 'merge', prefixes, text, has_header: preview.has_header, columns: preview.columns, label: name, saved_by: by.trim(), base: current?.fingerprint ?? null }));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
      if (e instanceof RequestError && e.status === 409) onConflict();
    }
  }

  return <Modal open submitOnEnter size="lg" title={`${label} 넣기`} onClose={onClose}
    subtitle={current ? `현재 사전(${current.count.toLocaleString()}개, 판 ${current.fingerprint}${current.saved_by ? `, ${current.saved_by} 저장` : ''})과 비교해 바뀐 항목만 검토합니다.` : '승인 관리에서 처리한 뒤 사전에 반영됩니다.'}
    footer={<div className="std-dialog-foot">
      {error && <p className="std-error" role="alert">{error}</p>}
      {!error && <span className="std-dialog-status" role="status">{busy ? <><LoaderCircle size={15} className="ui-spin" aria-hidden="true" />읽는 중</>
        : fresh && preview ? `항목 ${preview.count.toLocaleString()}개를 비교합니다` : !text.trim() ? '파일을 올리거나 표를 붙여 넣으세요' : ''}</span>}
      <span className="std-spacer" />
      <button type="button" className="button-quiet" onClick={onClose}>취소</button>
      <button type="button" className="button-primary" disabled={busy || !fresh || !preview?.count || !by.trim()} onClick={save}>검토 요청</button>
    </div>}>
    <div className="std-import">
      {kind === 'words' && <p className="std-note">단어 사전 전용 · A열 머리글이 ‘삭제여부’이면 Y인 행은 가져오지 않습니다. 전체 교체에서도 해당 단어는 삭제하지 않습니다.</p>}
      {kind === 'terms' && <p className="std-note">원천 매핑은 시스템.테이블.컬럼을 쉼표나 줄바꿈으로 구분합니다. 용어 ID가 없으면 이름과 원천 목록이 모두 같을 때만 같은 용어로 봅니다.</p>}
      <PasteBox label={`${label} 표`} value={text} onChange={setText} placeholder={PLACEHOLDER[kind]} disabled={busy && !preview}
        start="file" prefer={kind === 'words' ? '단어' : kind === 'domains' ? '도메인' : '용어'} incoming={incoming}
        hint="열은 머리글 이름으로 알아봅니다. 잘못 잡힌 열은 아래에서 고르세요."
        shape={fresh ? preview : null} onShape={choice => look(choice)} />
      {current && <div>
        <label className="std-check"><input type="checkbox" checked={replace} onChange={e => setReplace(e.target.checked)} />전체 교체 요청</label>
        <p className={replace ? 'std-note is-warn' : 'std-paste-hint'}>{replace ? '표에 빠진 항목은 삭제 후보가 되고 빈 칸은 기존 값을 지웁니다.' : '일치하는 항목은 수정하고 나머지는 추가합니다. 표에 없는 항목과 빈 칸의 기존 값은 유지합니다.'}</p>
      </div>}
      <div className="std-fields">
        <label className="std-field"><span>판 이름</span>
          <input value={name} maxLength={80} placeholder="예: 받은 날짜나 판 번호" onChange={event => setName(event.target.value)} /></label>
        <label className="std-field"><span>요청자</span>
          <input required value={by} maxLength={40} placeholder="이름" onChange={event => setBy(event.target.value)}
            data-tip="변경 이력에 함께 남습니다. 이 브라우저에 기억합니다." /></label>
      </div>
      {preview && <div className={'std-preview' + (fresh ? '' : ' is-stale')} aria-label="읽어 본 결과">
        <div className="std-preview-head">
          <b>항목 {preview.count.toLocaleString()}개</b>
          <span data-tip="같은 사전을 넣은 PC끼리 같은 값이 나옵니다">판 <code>{preview.fingerprint}</code></span>
          {kind === 'words' && <span>삭제여부 Y · {preview.excluded ?? 0}행 제외</span>}
          <IssueChips summary={preview} />
        </div>
        {fresh && preview.columns?.description != null && <DefinitionCleanup key={ticket.current} kind={kind} text={text} preview={preview} picked={prefixes} change={setPrefixes}/>}
        {preview.issues.length > 0 && <ul className="std-issues">{preview.issues.slice(0, 8).map((issue, index) =>
          <li key={index}><span className="std-line">{issue.line}줄</span><b>{issue.name || '(이름 없음)'}</b>{preview.issue_labels[issue.code]}{issue.detail && <small>{issue.detail}</small>}</li>)}
          {preview.issues.length > 8 && <li className="std-blank">외 {(preview.issues.length - 8).toLocaleString()}건이 더 있습니다.</li>}</ul>}
        {preview.sample.length > 0 && <><p className="std-sample-title">앞 {preview.sample.length}개</p><EntryTable kind={kind} entries={preview.sample} /></>}
      </div>}
    </div>
  </Modal>;
}

export default function StandardsDictionary({ active, onNavigate }: { active: boolean; onNavigate: (route: WorkspaceRoute) => void }) {
  const [trace,setTrace] = useState<Point>();
  const [editing,setEditing]=useState(false);
  const { state, error: loadError, reload } = useDictionary(active && !editing);
  const [error, setError] = useState('');
  const [edit, setEdit] = useState<Edit | null>(null);
  const [opening, setOpening] = useState(false);
  async function openPractice() {
    setOpening(true); setError('');
    try {
      await send('/api/standards/practice/start', {method:'POST'});
      window.location.assign((import.meta.env.DEV ? '/standards.html' : '/') + '?view=dictionary&practice=1');
    } catch (e) { setOpening(false); setError((e as Error).message); }
  }
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [history, setHistory] = useState<string>();
  const [pending, setPending] = useState(0);
  useEffect(() => {
    if (!active) return;
    let live = true;
    getBatches().then(rows => { if (live && Array.isArray(rows)) setPending(rows.reduce((sum, row) => sum + row.count, 0)); }, () => {});
    return () => { live = false; };
  }, [active, state, receipt, trace]);
  function done(result: Receipt) {
    setImporting(false); setIncoming(null); setEdit(null); setReceipt(result);
  }
  const [kind, setKind] = useState<Kind>('terms');
  const [importing, setImporting] = useState(false);
  const [system,setSystem] = useState('');
  const [systems,setSystems] = useState<Record<string,number>>({});
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(PAGE);
  const [rules, setRules] = useState<ColumnRules>({});
  const columnFilter = encodeRules(rules);
  const [list, setList] = useState<{ total: number; matched: number; entries: Entry[] } | null>(null);
  const [issuesOpen, setIssuesOpen] = useState(false);
  const [incoming, setIncoming] = useState<Incoming>(null);
  useFileDrop(active, useCallback((file: File) => { setIncoming({ file }); setImporting(true); }, []));
  useUpdates(active && !editing && !edit && !importing && !trace, 'dictionary', reload);
  useUpdates(active && !editing, 'requests', reload);
  const summary = state?.[kind] ?? null;
  const label = state?.labels?.[kind] ?? (kind === 'words' ? '표준 단어 사전' : kind === 'domains' ? '도메인 사전' : '표준 용어 사전');

  const version = summary?.fingerprint;
  const edits=useCellEdits(kind,version);
  useEffect(() => {
    if (!version) { setList(null); return; }
    setList(null);
    let live = true;
    const timer = window.setTimeout(() => {
      getEntries(kind, query, limit - PAGE, PAGE, system, columnFilter).then(next => {
        if (!live) return;
        setError(''); setList(next);
        setSystems({...next.systems,'?':next.incomplete ?? 0});
      }, (e: Error) => { if (live) setError(e.message); });
    }, query ? 200 : 0);
    return () => { live = false; window.clearTimeout(timer); };
  }, [kind, query, limit, version, system, columnFilter]);

  const changeKind = (next: Kind) => { setKind(next); setQuery(''); setSystem(''); setLimit(PAGE); setIssuesOpen(false); setRules({}); };
  const filters = useMemo<FilterSource>(() => ({
    rules, change: next => { setRules(next); setLimit(PAGE); },
    choices: (column, valueQuery) => getEntryChoices(kind, query, system, columnFilter, column, valueQuery),
  }), [rules, kind, query, system, columnFilter]);

  return <div className="std-page">
    {(loadError || error) && <p className="std-error" role="alert">{loadError || error}</p>}
    {receipt && <div className="gov-success" role="status">요청 #{receipt.batch} · {receipt.count}건을 승인 관리로 보냈습니다.
      <WorkspaceLink className="text-button" to={{page:'candidates',batch:receipt.batch}} onNavigate={route => {setReceipt(null);onNavigate(route);}}>내 신청 보기</WorkspaceLink>
      <button className="button-quiet" onClick={() => setReceipt(null)}>닫기</button></div>}
    <section className="panel std-dictionary" aria-label={label}
      onFocusCapture={e=>{if(e.target.closest('.dict-editing'))setEditing(true);}}
      onBlurCapture={e=>{if(e.target.closest('.dict-editing'))setEditing(false);}}>
      <div className="catalog-tabs">
        <div role="group" aria-label="사전 선택">{(['terms','words','domains'] as const).map(k =>
          <button key={k} aria-pressed={kind === k} aria-label={kinds[k]} onClick={() => changeKind(k)}>
            {kinds[k]} <span>{(state?.[k]?.count ?? 0).toLocaleString()}</span>
            {!!edits.counts(k) && <em className="dict-count">수정 {edits.counts(k)}</em>}
          </button>)}</div>
        <span className="std-spacer"/>
        {state?.practice_available && <button className="text-button" disabled={opening} onClick={openPractice}
          data-tip="이 PC에서 합성 Excel을 별도 사전에 불러옵니다. 기존 데이터는 유지됩니다.">{opening ? '준비 중…' : '실습 사전 열기'}</button>}
        {kind === 'terms' && <WorkspaceLink className="text-button" to={{page:'termcheck'}} onNavigate={onNavigate}>용어 점검</WorkspaceLink>}
        <WorkspaceLink className="text-button" to={{page:'candidates'}} onNavigate={onNavigate}>
          승인 대기 {pending.toLocaleString()}건 <ArrowRight size={14}/></WorkspaceLink>
      </div>
      <div className="std-dict-search">
        {summary && <>
          <label className="search-box"><Search size={15} aria-hidden="true"/><input type="search" value={query} aria-label={label + ' 검색'}
            placeholder={kind === 'terms' ? '용어, 약어, 시스템.테이블.컬럼' : kind === 'domains' ? '분류어, 규격' : '단어, 약어, 영문명'}
            onChange={e => {setQuery(e.target.value);setLimit(PAGE);}}/></label>
          {kind === 'terms' && <select aria-label="원천 시스템 필터" value={system} onChange={e => {setSystem(e.target.value);setLimit(PAGE);}}>
            <option value="">전체 시스템</option>
            {Object.keys(systems).filter(k => k !== '?').sort().map(k => <option key={k} value={k}>{k} · {systems[k]}</option>)}
            <option value="?">미연결·시스템 누락 · {systems['?'] ?? 0}</option>
          </select>}
          {list && (query || system || columnFilter) && <span>{list.matched.toLocaleString()} / {list.total.toLocaleString()}개</span>}
        </>}
        <span className="std-spacer"/>
        {summary && <a className="button-quiet" href={dictionaryXlsx(kind)} download aria-label="Excel 내려받기" data-tip="승인된 사전 Excel 내려받기"><FileSpreadsheet size={16}/></a>}
        <button type="button" disabled={!state} className="button-secondary" onClick={() => setImporting(true)}>
          <ClipboardPaste size={15}/>{summary ? 'Excel 일괄 요청' : 'Excel 사전 넣기'}</button>
        <button type="button" className="button-primary" disabled={!state} onClick={() => setEdit({mode:'add', base:summary?.fingerprint ?? null})}>
          <Plus size={15}/>{kinds[kind]} 신청</button>
      </div>
      {kind === 'words' && <p className="std-note">Excel 가져오기 · A열 ‘삭제여부’가 Y인 행은 제외됩니다. 분류어는 용어의 마지막에 붙어 규격을 정하는 단어입니다.</p>}
      {edits.draft && <EditBar key={'edit-'+kind} kind={kind} columns={COLUMNS[kind]} edits={edits} done={done} active={active}/>}
      {!summary?.count ? <div className="gov-empty">
        <BookOpen size={28} aria-hidden="true"/>
        <h3>{kind === 'words' ? '이름을 만들 때 쓰는 단어부터 등록하세요' : kind === 'domains' ? '분류어별로 규격을 등록하세요' : '용어를 신청하거나 기존 용어 사전을 가져오세요'}</h3>
        <p>{kind === 'words' ? 'Excel에서 단어명과 영문 약어 열을 선택하세요. ID나 정의가 있으면 함께 가져옵니다.' :
          kind === 'domains' ? '분류어와 표준도메인 두 열을 가져옵니다. 같은 분류어에 여러 길이를 등록할 수 있습니다.' : '용어명이 같아도 원천별로 구분합니다. 하나의 용어에 여러 원천 컬럼을 연결할 수 있습니다.'}</p>
        <p>한 건씩 입력하거나 Excel 파일을 끌어 놓으세요. 관리자가 승인하면 이곳에 표시됩니다.</p>
      </div> : <>
        {!!summary.issues.length && <div className="std-dict-issues">
          <button type="button" className="std-disclose" aria-expanded={issuesOpen} disabled={!summary.issues.length} onClick={() => setIssuesOpen(!issuesOpen)}>
            <ChevronDown size={15} aria-hidden="true" />사전 자체 점검</button>
          <IssueChips summary={summary} />
        </div>}
        {issuesOpen && <ul className="std-issues is-panel">{summary.issues.map((issue, index) =>
          <li key={index}><span className="std-line">{issue.line}줄</span><b>{issue.name || '(이름 없음)'}</b>{summary.issue_labels[issue.code]}{issue.detail && <small>{issue.detail}</small>}</li>)}
          {Object.values(summary.issue_counts).reduce((a, b) => a + b, 0) > summary.issues.length && <li className="std-blank">앞 {summary.issues.length}건만 보입니다.</li>}</ul>}
        {!edits.draft && <div className="dict-hint">셀을 두 번 클릭하거나 F2로 편집하세요. Enter로 확정하고 Tab으로 이동합니다. 수정한 셀은 모아서 신청할 수 있습니다.</div>}
        <FilterSummary rules={rules} labels={Object.fromEntries(COLUMNS[kind].map(column => [column.key, column.label]))} change={next => filters.change(next)}/>
        {list && (list.entries.length ? <EntryTable key={kind} filters={filters} edits={edits} kind={kind} entries={list.entries} history={setHistory}
          explore={(entry,path) => setTrace({kind:path ? 'origin' : kind, line:path ? 0 : entry.line, path, version:summary.fingerprint})}
          duplicate={({name,words,abbr,english}) => setEdit({mode:'add',seed:{name,words,abbr,english},base:summary.fingerprint})}
          edit={(entry, remove) =>
          setEdit({entry, mode:remove ? 'delete':'edit', base:summary.fingerprint})} /> : <p className="std-none">맞는 항목이 없습니다.</p>)}
        {list && list.matched > PAGE && <div className="std-more">
          <button className="button-secondary" disabled={limit <= PAGE} onClick={() => setLimit(limit - PAGE)}>이전</button>
          <span>{Math.min(limit, list.matched).toLocaleString()} / {list.matched.toLocaleString()}개</span>
          <button className="button-secondary" disabled={limit >= list.matched} onClick={() => setLimit(limit + PAGE)}>다음</button></div>}
      </>}
      {summary && <div className="catalog-footer">
        <span>{[summary.label,summary.saved_by,summary.saved_at && savedAt(summary.saved_at)].filter(Boolean).join(' · ')}</span>
        <span>판 {summary.fingerprint}</span>
        <button className="text-button" onClick={() => setHistory('')}><History size={14}/> 변경 이력</button>
      </div>}
    </section>
    {active && history !== undefined && <Modal open size="xl" title="변경 이력" onClose={() => setHistory(undefined)}
      extra={<WorkspaceLink className="button-secondary" to={{page:'changes'}} onNavigate={route => {setHistory(undefined);onNavigate(route);}}>
        <Maximize2 size={15}/>전체 화면</WorkspaceLink>}>
      <StandardsReview history initialQuery={history} onNavigate={onNavigate}/>
    </Modal>}
    {active && trace && <RelationExplorer start={trace} close={() => setTrace(undefined)}/>}
    {active && edit && <EntryEditor kind={kind} edit={edit} close={() => setEdit(null)} done={done}/>}
    {active && importing && <ImportDialog kind={kind} label={label} current={summary} incoming={incoming} onClose={() => { setImporting(false); setIncoming(null); }}
      onSaved={done}
      onConflict={() => { reload(); }} />}
  </div>;
}
