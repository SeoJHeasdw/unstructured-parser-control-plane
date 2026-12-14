import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, ClipboardPaste, FileSpreadsheet, LoaderCircle, Search } from 'lucide-react';
import { Modal, Segmented } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { dictionaryXlsx, getEntries, previewDictionary, rememberedName, rememberName, RequestError, saveDictionary, savedAt } from './api';
import type { DictionarySummary, Entry, Kind, Preview } from './api';
import { DictionaryStrip, Guide, PasteBox, useDictionary, useFileDrop } from './shared';
import type { Incoming, ShapeChoice } from './shared';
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

function EntryTable({ kind, entries }: { kind: Kind; entries: Entry[] }) {
  const columns = COLUMNS[kind].filter(column => column.key === 'name' || column.key === 'abbr' || entries.some(entry => cell(entry, column.key)));
  return <div className="std-table-wrap"><table className="std-table is-compact">
    <thead><tr><th scope="col">줄</th>{columns.map(column => <th key={column.key} scope="col">{column.label}</th>)}</tr></thead>
    <tbody>{entries.map(entry => <tr key={`${entry.line}-${entry.name}`}>
      <td className="std-line">{entry.line}</td>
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
  kind: Kind; label: string; current: DictionarySummary | null; incoming: Incoming; onClose: () => void; onSaved: (summary: DictionarySummary) => void; onConflict: () => void;
}) {
  const [text, setText] = useState('');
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
      onSaved(await saveDictionary(kind, { text, has_header: preview.has_header, columns: preview.columns, label: name, saved_by: by.trim(), base: current?.fingerprint ?? null }));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
      if (e instanceof RequestError && e.status === 409) onConflict();
    }
  }

  return <Modal open size="lg" title={`${label} 넣기`} onClose={onClose}
    subtitle={current ? `저장하면 지금 사전(${current.count.toLocaleString()}개, 판 ${current.fingerprint}${current.saved_by ? `, ${current.saved_by} 저장` : ''})을 통째로 바꿉니다.` : '저장하면 서버 PC의 runtime/standards에 둡니다.'}
    footer={<div className="std-dialog-foot">
      {error && <p className="std-error" role="alert">{error}</p>}
      {!error && <span className="std-dialog-status" role="status">{busy ? <><LoaderCircle size={15} className="ui-spin" aria-hidden="true" />읽는 중</>
        : fresh && preview ? `항목 ${preview.count.toLocaleString()}개를 저장합니다` : !text.trim() ? '파일을 올리거나 표를 붙여 넣으세요' : ''}</span>}
      <span className="std-spacer" />
      <button type="button" className="button-quiet" onClick={onClose}>취소</button>
      <button type="button" className="button-primary" disabled={busy || !fresh || !preview?.count} onClick={save}>저장</button>
    </div>}>
    <div className="std-import">
      <PasteBox label={`${label} 표`} value={text} onChange={setText} placeholder={PLACEHOLDER[kind]} disabled={busy && !preview}
        start="file" prefer={kind === 'words' ? '단어' : '용어'} incoming={incoming}
        hint="열은 머리글 이름으로 알아봅니다. 잘못 잡힌 열은 아래에서 고르세요."
        shape={fresh ? preview : null} onShape={choice => look(choice)} />
      <div className="std-fields">
        <label className="std-field"><span>판 이름</span>
          <input value={name} maxLength={80} placeholder="예: 받은 날짜나 판 번호" onChange={event => setName(event.target.value)} /></label>
        <label className="std-field"><span>저장하는 사람</span>
          <input value={by} maxLength={40} placeholder="이름" onChange={event => setBy(event.target.value)}
            data-tip="사전 정보에 함께 남습니다. 이 브라우저에 기억합니다." /></label>
      </div>
      {preview && <div className={'std-preview' + (fresh ? '' : ' is-stale')} aria-label="읽어 본 결과">
        <div className="std-preview-head">
          <b>항목 {preview.count.toLocaleString()}개</b>
          <span data-tip="같은 사전을 넣은 PC끼리 같은 값이 나옵니다">판 <code>{preview.fingerprint}</code></span>
          <IssueChips summary={preview} />
        </div>
        {preview.issues.length > 0 && <ul className="std-issues">{preview.issues.slice(0, 8).map((issue, index) =>
          <li key={index}><span className="std-line">{issue.line}줄</span><b>{issue.name || '(이름 없음)'}</b>{preview.issue_labels[issue.code]}{issue.detail && <small>{issue.detail}</small>}</li>)}
          {preview.issues.length > 8 && <li className="std-blank">외 {(preview.issues.length - 8).toLocaleString()}건은 저장 뒤 사전 화면에서 봅니다.</li>}</ul>}
        {preview.sample.length > 0 && <><p className="std-sample-title">앞 {preview.sample.length}개</p><EntryTable kind={kind} entries={preview.sample} /></>}
      </div>}
    </div>
  </Modal>;
}

export default function StandardsDictionary({ active, onNavigate }: { active: boolean; onNavigate: (route: WorkspaceRoute) => void }) {
  const { state, setState, error: loadError, reload } = useDictionary(active);
  const [error, setError] = useState('');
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
    let live = true;
    const timer = window.setTimeout(() => {
      getEntries(kind, query, 0, limit).then(next => { if (live) setList(next); }, (e: Error) => { if (live) setError(e.message); });
    }, query ? 200 : 0);
    return () => { live = false; window.clearTimeout(timer); };
  }, [kind, query, limit, summary]);

  const changeKind = (next: Kind) => { setKind(next); setQuery(''); setLimit(PAGE); setIssuesOpen(false); };

  return <div className="std-page">
    {(loadError || error) && <p className="std-error" role="alert">{loadError || error}</p>}
    <DictionaryStrip state={state} onNavigate={onNavigate} link={false} />
    <Guide steps={[
      <><b>단어 사전</b>·<b>용어 사전</b> 중 넣을 것을 고르고 <b>{summary ? '새 판으로 바꾸기' : '사전 넣기'}</b>를 누릅니다.</>,
      <>요청 부서가 준 <b>Excel 파일</b>을 고르거나 이 화면에 끌어 놓습니다(시트가 여럿이면 고릅니다). 읽은 표와 잡힌 열을 확인하고 <b>저장</b>합니다.</>,
      <>넣은 사전으로 <WorkspaceLink className="text-button" to={{ page: 'termcheck' }} onNavigate={onNavigate}>용어 점검</WorkspaceLink>과{' '}
        <WorkspaceLink className="text-button" to={{ page: 'naming' }} onNavigate={onNavigate}>영문 약어</WorkspaceLink>을 씁니다. 같은 서버에 접속한 사람은 모두 같은 사전을 봅니다.</>,
    ]} />
    <section className="panel std-dictionary" aria-label={label}>
      <div className="std-dict-head">
        <Segmented label="사전" value={kind} onChange={changeKind} options={[{ id: 'words', label: '단어 사전' }, { id: 'terms', label: '용어 사전' }]} />
        <div className="std-dict-meta">{summary ? <>
          <b>{summary.count.toLocaleString()}개</b>
          {summary.label && <span>{summary.label}</span>}
          <span data-tip="같은 사전을 넣은 PC끼리 같은 값이 나옵니다">판 <code>{summary.fingerprint}</code></span>
          {summary.saved_at && <span>{[summary.saved_by, `${savedAt(summary.saved_at)} 저장`].filter(Boolean).join(' · ')}</span>}
        </> : <span>아직 넣지 않았습니다</span>}</div>
        {summary && <a className="button-secondary" href={dictionaryXlsx(kind)} download data-tip="사전 전체와 사전 자체 점검을 시트로 나눠 담습니다">
          <FileSpreadsheet size={15} aria-hidden="true" />Excel 내려받기</a>}
        <button type="button" className={summary ? 'button-secondary' : 'button-primary'} onClick={() => setImporting(true)}>
          <ClipboardPaste size={15} aria-hidden="true" />{summary ? '새 판으로 바꾸기' : '사전 넣기'}</button>
      </div>
      {!summary ? <div className="std-empty is-inline">
        <div><b>{label}이 없습니다.</b>
          <p>{kind === 'words'
            ? '영문 약어는 단어 사전의 영문약어명을 이어 만듭니다. 표준단어명·영문약어명 열이 있으면 되고, 단어 ID·영문명·이음동의어·금칙어·단어 정의 열은 있으면 함께 씁니다(용어 점검이 구성 단어 ID·정의를 채울 때 씁니다).'
            : '용어 사전은 기존 약어와 비교하고 컬럼명을 표준 용어로 찾을 때 씁니다. 표준용어명 열이 있으면 되고, 약어·단어 조합·영문명·도메인·설명은 있으면 함께 씁니다. 용어 사전 시트의 틀린 줄을 찾으려면 용어 점검을 씁니다.'}</p></div>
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
        {list && (list.entries.length ? <EntryTable kind={kind} entries={list.entries} /> : <p className="std-none">맞는 항목이 없습니다.</p>)}
        {list && list.matched > list.entries.length && <div className="std-more">
          <button type="button" className="button-secondary" onClick={() => setLimit(limit + PAGE)}>더 보기</button>
          <span>{list.entries.length.toLocaleString()} / {list.matched.toLocaleString()}개</span></div>}
      </>}
    </section>
    {importing && <ImportDialog kind={kind} label={label} current={summary} incoming={incoming} onClose={() => { setImporting(false); setIncoming(null); }}
      onSaved={saved => { setImporting(false); setIncoming(null); setState(prev => prev ? { ...prev, [kind]: saved } : prev); setLimit(PAGE); setQuery(''); }}
      onConflict={() => { reload(); }} />}
  </div>;
}
