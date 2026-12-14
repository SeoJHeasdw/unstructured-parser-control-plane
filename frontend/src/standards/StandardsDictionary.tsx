import { useCallback, useEffect, useRef, useState } from 'react';
import { History, Maximize2, Plus, ArrowRight, BookOpen, Pencil, Trash2, ChevronDown, ClipboardPaste, FileSpreadsheet, LoaderCircle, Search } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { dictionaryXlsx, getEntries, previewDictionary, rememberedName, rememberName, RequestError, savedAt } from './api';
import type { DictionarySummary, Entry, Kind, Preview } from './api';
import { PasteBox, useDictionary, useFileDrop } from './shared';
import type { Incoming, ShapeChoice } from './shared';
import StandardsReview from './StandardsReview';
import EntryEditor from './EntryEditor';
import type { Edit } from './EntryEditor';
import { propose, kinds, getBatches } from './governance';
import type { Receipt } from './governance';
import './standards.css';

const PAGE = 200;
const COLUMNS: Record<Kind, { key: keyof Entry; label: string; code?: boolean }[]> = {
  words: [{ key: 'id', label: '단어 ID' }, { key: 'name', label: '표준단어명' }, { key: 'abbr', label: '영문약어명', code: true }, { key: 'english', label: '영문명' },
    { key: 'synonyms', label: '이음동의어' }, { key: 'forbidden', label: '금칙어' }, { key: 'description', label: '단어 정의' }],
  terms: [{ key: 'id', label: '용어 ID' }, { key: 'name', label: '표준용어명' }, { key: 'words', label: '단어 조합' }, { key: 'abbr', label: '영문약어명', code: true },
    { key: 'english', label: '영문명' }, { key: 'domain', label: '도메인명' }, { key: 'description', label: '설명' }],
};
const PLACEHOLDER: Record<Kind, string> = {
  words: '단어 ID\t표준단어명\t영문약어명\t영문명\t이음동의어\t금칙어\t단어 정의\nW01\t고객\tCUST\tCustomer\t손님\t\t상품을 사는 사람\nW02\t번호\tNO\tNumber\t\t\t차례를 나타내는 수',
  terms: 'ID\t용어\t단어 조합\t영문명\t약어\t용어 설명\n1\t고객 번호\t고객+번호\tCustomer Number\tCUST_NO\t고객을 식별하는 번호',
};

function cell(entry: Entry, key: keyof Entry) {
  const value = entry[key];
  return Array.isArray(value) ? value.join(', ') : value === undefined || value === '' ? '' : String(value);
}

function EntryTable({ kind, entries, edit, history }: { history?: (value: string) => void; kind: Kind; entries: Entry[]; edit?: (entry: Entry, remove: boolean) => void }) {
  const columns = COLUMNS[kind].filter(column => column.key === 'name' || column.key === 'abbr' || entries.some(entry => cell(entry, column.key)));
  return <div className="std-table-wrap"><table className="std-table is-compact">
    <thead><tr>{edit ? <th scope="col">변경 요청</th> : <th scope="col">줄</th>}{columns.map(column => <th key={column.key} scope="col">{column.label}</th>)}</tr></thead>
    <tbody>{entries.map(entry => <tr key={`${entry.line}-${entry.name}`}>
      {edit ? <td><div className="gov-row-actions">
        <button aria-label={entry.name + ' 수정'} className="text-button" onClick={() => edit(entry, false)}><Pencil size={14}/> 수정</button>
        {history && <button className="text-button" data-tip="이 이름으로 변경 이력 검색" aria-label={entry.name + ' 이력'} onClick={() => history(entry.name)}><History size={15}/></button>}
        <button aria-label={entry.name + ' 삭제'} className="button-quiet" onClick={() => edit(entry, true)}><Trash2 size={15}/></button>
      </div></td> : <td className="std-line">{entry.line}</td>}
      {columns.map(column => <td key={column.key} className={column.key === 'description' ? 'std-wrap' : undefined}>
        {cell(entry, column.key) ? column.code ? <code>{cell(entry, column.key)}</code> : cell(entry, column.key) : <span className="std-blank">—</span>}</td>)}
    </tr>)}</tbody>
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
      if (mine === ticket.current) { setPreview(next); setRead(text); }
    } catch (e) {
      if (mine === ticket.current) { setError((e as Error).message); setPreview(null); }
    } finally {
      if (mine === ticket.current) setBusy(false);
    }
  }

  useEffect(() => {
    if (!text.trim()) { ticket.current++; setPreview(null); setRead(null); setBusy(false); return; }
    const timer = window.setTimeout(() => { look(); }, 250);
    return () => window.clearTimeout(timer);
  }, [text]); // eslint-disable-line react-hooks/exhaustive-deps
  async function save() {
    if (!preview) return;
    setBusy(true); setError('');
    rememberName(by);
    try {
      onSaved(await propose(kind, { mode: replace ? 'replace' : 'merge', text, has_header: preview.has_header, columns: preview.columns, label: name, saved_by: by.trim(), base: current?.fingerprint ?? null }));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
      if (e instanceof RequestError && e.status === 409) onConflict();
    }
  }

  return <Modal open size="lg" title={`${label} 넣기`} onClose={onClose}
    subtitle={current ? `현재 사전(${current.count.toLocaleString()}개, 판 ${current.fingerprint}${current.saved_by ? `, ${current.saved_by} 저장` : ''})과 비교해 바뀐 항목만 검토합니다.` : '항목을 검토 대기함에 보냅니다. 관리자가 승인한 뒤 사전에 반영됩니다.'}
    footer={<div className="std-dialog-foot">
      {error && <p className="std-error" role="alert">{error}</p>}
      {!error && <span className="std-dialog-status" role="status">{busy ? <><LoaderCircle size={15} className="ui-spin" aria-hidden="true" />읽는 중</>
        : fresh && preview ? `항목 ${preview.count.toLocaleString()}개를 비교합니다` : !text.trim() ? '파일을 올리거나 표를 붙여 넣으세요' : ''}</span>}
      <span className="std-spacer" />
      <button type="button" className="button-quiet" onClick={onClose}>취소</button>
      <button type="button" className="button-primary" disabled={busy || !fresh || !preview?.count || !by.trim()} onClick={save}>검토 요청</button>
    </div>}>
    <div className="std-import">
      <PasteBox label={`${label} 표`} value={text} onChange={setText} placeholder={PLACEHOLDER[kind]} disabled={busy && !preview}
        start="file" prefer={kind === 'words' ? '단어' : '용어'} incoming={incoming}
        hint="열은 머리글 이름으로 알아봅니다. 잘못 잡힌 열은 아래에서 고르세요."
        shape={fresh ? preview : null} onShape={choice => look(choice)} />
      {current && <div>
        <label className="std-check"><input type="checkbox" checked={replace} onChange={e => setReplace(e.target.checked)} />전체 교체 요청</label>
        <p className={replace ? 'std-note is-warn' : 'std-paste-hint'}>{replace ? '표에 빠진 항목은 삭제 후보가 되고 빈 칸은 기존 값을 지웁니다.' : '같은 한글명은 수정, 새 이름은 추가합니다. 표에 없는 항목과 빈 칸의 기존 값은 유지합니다.'}</p>
      </div>}
      <div className="std-fields">
        <label className="std-field"><span>판 이름</span>
          <input value={name} maxLength={80} placeholder="예: 받은 날짜나 판 번호" onChange={event => setName(event.target.value)} /></label>
        <label className="std-field"><span>요청자</span>
          <input value={by} maxLength={40} placeholder="이름" onChange={event => setBy(event.target.value)}
            data-tip="변경 이력에 함께 남습니다. 이 브라우저에 기억합니다." /></label>
      </div>
      {preview && <div className={'std-preview' + (fresh ? '' : ' is-stale')} aria-label="읽어 본 결과">
        <div className="std-preview-head">
          <b>항목 {preview.count.toLocaleString()}개</b>
          <span data-tip="같은 사전을 넣은 PC끼리 같은 값이 나옵니다">판 <code>{preview.fingerprint}</code></span>
          <IssueChips summary={preview} />
        </div>
        {preview.issues.length > 0 && <ul className="std-issues">{preview.issues.slice(0, 8).map((issue, index) =>
          <li key={index}><span className="std-line">{issue.line}줄</span><b>{issue.name || '(이름 없음)'}</b>{preview.issue_labels[issue.code]}{issue.detail && <small>{issue.detail}</small>}</li>)}
          {preview.issues.length > 8 && <li className="std-blank">외 {(preview.issues.length - 8).toLocaleString()}건이 더 있습니다.</li>}</ul>}
        {preview.sample.length > 0 && <><p className="std-sample-title">앞 {preview.sample.length}개</p><EntryTable kind={kind} entries={preview.sample} /></>}
      </div>}
    </div>
  </Modal>;
}

export default function StandardsDictionary({ active, onNavigate }: { active: boolean; onNavigate: (route: WorkspaceRoute) => void }) {
  const { state, error: loadError, reload } = useDictionary(active);
  const [error, setError] = useState('');
  const [edit, setEdit] = useState<Edit | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [history, setHistory] = useState<string>();
  const [pending, setPending] = useState(0);
  useEffect(() => {
    if (!active) return;
    let live = true;
    getBatches().then(rows => { if (live && Array.isArray(rows)) setPending(rows.reduce((sum, row) => sum + row.count, 0)); }, () => {});
    return () => { live = false; };
  }, [active, state, receipt]);
  function done(result: Receipt) {
    setImporting(false); setIncoming(null); setEdit(null); setReceipt(result);
  }
  const [kind, setKind] = useState<Kind>('words');
  const [importing, setImporting] = useState(false);
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(PAGE);
  const [list, setList] = useState<{ total: number; matched: number; entries: Entry[] } | null>(null);
  const [issuesOpen, setIssuesOpen] = useState(false);
  const [incoming, setIncoming] = useState<Incoming>(null);
  useFileDrop(active, useCallback((file: File) => { setIncoming({ file }); setImporting(true); }, []));
  const summary = state?.[kind] ?? null;
  const label = state?.labels[kind] ?? (kind === 'words' ? '표준 단어 사전' : '표준 용어 사전');

  useEffect(() => {
    if (!summary) { setList(null); return; }
    setList(null);
    let live = true;
    const timer = window.setTimeout(() => {
      getEntries(kind, query, limit - PAGE, PAGE).then(next => { if (live) setList(next); }, (e: Error) => { if (live) setError(e.message); });
    }, query ? 200 : 0);
    return () => { live = false; window.clearTimeout(timer); };
  }, [kind, query, limit, summary]);

  const changeKind = (next: Kind) => { setKind(next); setQuery(''); setLimit(PAGE); setIssuesOpen(false); };

  return <div className="std-page">
    {(loadError || error) && <p className="std-error" role="alert">{loadError || error}</p>}
    <div className="gov-home">
      <div className="gov-switch" role="group" aria-label="사전 선택">{(['words','terms'] as const).map(k =>
        <button key={k} aria-pressed={kind === k} onClick={() => changeKind(k)}>
          <strong>{kinds[k]} <small>{(state?.[k]?.count ?? 0).toLocaleString()}</small></strong>
          <span>{k === 'words' ? '단어 하나와 약어' : '단어를 조합한 컬럼명'}</span>
          <code>{k === 'words' ? '고객 → CUST' : '고객 + 번호 → CUST_NO'}</code>
        </button>)}</div>
      <WorkspaceLink className="gov-inbox" to={{page:'candidates'}} onNavigate={onNavigate}>
        <span>검토 대기</span><strong>{pending.toLocaleString()}건</strong><ArrowRight size={18}/></WorkspaceLink>
    </div>
    {receipt && <div className="gov-success" role="status">요청 #{receipt.batch} · {receipt.count}건을 검토 대기함에 보냈습니다.
      <WorkspaceLink className="text-button" to={{page:'candidates'}} onNavigate={onNavigate}>후보 검토 열기</WorkspaceLink>
      <button className="button-quiet" onClick={() => setReceipt(null)}>닫기</button></div>}
    <section className="panel std-dictionary" aria-label={label}>
      <div className="std-dict-head">
        <h2>{kinds[kind]}</h2>
        <div className="std-dict-meta">{summary ? <>
          <b>{summary.count.toLocaleString()}개</b>
          {summary.label && <span>{summary.label}</span>}
          <span data-tip="같은 사전을 넣은 PC끼리 같은 값이 나옵니다">판 <code>{summary.fingerprint}</code></span>
          {summary.saved_at && <span>{[summary.saved_by, `${savedAt(summary.saved_at)} 저장`].filter(Boolean).join(' · ')}</span>}
        </> : <span>승인된 항목 없음</span>}</div>
        <button className="button-quiet" onClick={() => setHistory('')}><History size={15}/>변경 이력</button>
        {summary && <a className="button-secondary" href={dictionaryXlsx(kind)} download data-tip="사전 전체와 사전 자체 점검을 시트로 나눠 담습니다">
          <FileSpreadsheet size={15} aria-hidden="true" />Excel 내려받기</a>}
        <button type="button" className="button-secondary" disabled={!state} onClick={() => setEdit({mode:'add', base:summary?.fingerprint ?? null})}>
          <Plus size={15}/>한 건 추가</button>
        <button type="button" disabled={!state} className={summary ? 'button-secondary' : 'button-primary'} onClick={() => setImporting(true)}>
          <ClipboardPaste size={15} aria-hidden="true" />{summary ? 'Excel 일괄 요청' : 'Excel 사전 넣기'}</button>
      </div>
      {!summary?.count ? <div className="gov-empty">
        <BookOpen size={28} aria-hidden="true"/>
        <h3>{kind === 'words' ? '이름을 만들 때 쓰는 단어부터 등록하세요' : '이미 정한 컬럼명을 등록하세요'}</h3>
        <p>{kind === 'words' ? 'Excel에서 단어명과 영문 약어 열을 선택하세요. ID나 정의가 있으면 함께 가져옵니다.' :
          '한글명과 영문 약어를 함께 넣으면 원천 컬럼을 해석할 때 일치하는 용어를 찾습니다.'}</p>
        <p>한 건씩 입력하거나 Excel 파일을 끌어 놓으세요. 관리자가 승인하면 이곳에 표시됩니다.</p>
      </div> : <>
        <div className="std-dict-issues">
          <button type="button" className="std-disclose" aria-expanded={issuesOpen} disabled={!summary.issues.length} onClick={() => setIssuesOpen(!issuesOpen)}>
            <ChevronDown size={15} aria-hidden="true" />사전 자체 점검</button>
          <IssueChips summary={summary} />
        </div>
        {issuesOpen && <ul className="std-issues is-panel">{summary.issues.map((issue, index) =>
          <li key={index}><span className="std-line">{issue.line}줄</span><b>{issue.name || '(이름 없음)'}</b>{summary.issue_labels[issue.code]}{issue.detail && <small>{issue.detail}</small>}</li>)}
          {Object.values(summary.issue_counts).reduce((a, b) => a + b, 0) > summary.issues.length && <li className="std-blank">앞 {summary.issues.length}건만 보입니다.</li>}</ul>}
        <div className="std-dict-search">
          <label className="search-box"><Search size={15} aria-hidden="true" /><input type="search" value={query} aria-label={`${label} 검색`}
            placeholder="이름·약어·영문명으로 찾기" onChange={event => { setQuery(event.target.value); setLimit(PAGE); }} /></label>
          {list && <span>{query ? `${list.matched.toLocaleString()} / ${list.total.toLocaleString()}개` : `${list.total.toLocaleString()}개`}</span>}
        </div>
        {list && (list.entries.length ? <EntryTable kind={kind} entries={list.entries} history={setHistory} edit={(entry, remove) =>
          setEdit({entry, mode:remove ? 'delete':'edit', base:summary.fingerprint})} /> : <p className="std-none">맞는 항목이 없습니다.</p>)}
        {list && list.matched > PAGE && <div className="std-more">
          <button className="button-secondary" disabled={limit <= PAGE} onClick={() => setLimit(limit - PAGE)}>이전</button>
          <span>{Math.min(limit, list.matched).toLocaleString()} / {list.matched.toLocaleString()}개</span>
          <button className="button-secondary" disabled={limit >= list.matched} onClick={() => setLimit(limit + PAGE)}>다음</button></div>}
      </>}
    </section>
    {active && history !== undefined && <Modal open size="xl" title="변경 이력" onClose={() => setHistory(undefined)}
      extra={<WorkspaceLink className="button-secondary" to={{page:'changes'}} onNavigate={route => {setHistory(undefined);onNavigate(route);}}>
        <Maximize2 size={15}/>전체 화면</WorkspaceLink>}>
      <StandardsReview history initialQuery={history} onNavigate={onNavigate}/>
    </Modal>}
    {edit && <EntryEditor kind={kind} edit={edit} close={() => setEdit(null)} done={done}/>}
    {importing && <ImportDialog kind={kind} label={label} current={summary} incoming={incoming} onClose={() => { setImporting(false); setIncoming(null); }}
      onSaved={done}
      onConflict={() => { reload(); }} />}
  </div>;
}
