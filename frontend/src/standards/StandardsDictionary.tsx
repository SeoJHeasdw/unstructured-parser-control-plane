import { useUpdates } from './sync';
import { Fragment, useLayoutEffect, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import RelationExplorer from './RelationExplorer';
import type { Point } from './RelationExplorer';
import { LockKeyhole, Network, History, Maximize2, Plus, ArrowRight, BookOpen, Pencil, Trash2, ChevronDown, ClipboardPaste, FileSpreadsheet, Keyboard, LoaderCircle, Search, Sparkles, TriangleAlert, Undo2 } from 'lucide-react';
import { HelpTip, LoadBar, Modal, toast } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import { workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import DefinitionCleanup from './DefinitionCleanup';
import { TermDetails } from './TermControls';
import { practice, send, sourcePathText, dictionaryXlsx, getEntries, getEntryChoices, previewDictionary, rememberedName, rememberName, RequestError, restoreEntries, savedAt } from './api';
import type { DictionarySummary, Entry, EntryPage, Kind, Preview, Removed } from './api';
import { PasteBox, useDictionary, useFileDrop, useSearchRows } from './shared';
import type { Incoming, ShapeChoice } from './shared';
import StandardsReview from './StandardsReview';
import ColumnFilter, { FilterSummary } from './ColumnFilter';
import { encodeRules } from './columnFilters';
import type { ColumnRules, FilterSource } from './columnFilters';
import { type DictionaryColumn, DictionaryCell, EditBar, useCellEdits, cell } from './DictionaryCells';
import EntryEditor from './EntryEditor';
import SimilarWords from './SimilarWords';
import SyncControl from './SyncControl';
import { useModelConfigured, setupHint } from './ai';
import type { Edit } from './EntryEditor';
import { propose, kinds, getBatches } from './governance';
import type { Receipt } from './governance';
import './standards.css';
import './catalog.css';

const PAGE = 200;
const WORD_ID = '읽기 전용 · 단어가 추가·삭제돼 사전이 바뀔 때마다 순서대로 다시 매깁니다. 용어 사전의 구성 단어 ID도 함께 바뀝니다.';
const WORD_SYNC = '읽기 전용 · 동기화를 누르면 승인된 용어에서 다시 계산합니다.';
const WORD_USAGE = '읽기 전용 · 이 단어로 만든 용어입니다. 누르면 연결된 용어를 모두 봅니다. 동기화할 때 다시 계산합니다.';
const TERM_SYSTEMS = '읽기 전용 · 용어에 연결된 원천에서 시스템 이름을 자동으로 가져옵니다.';
export const COLUMNS: Record<Kind, DictionaryColumn[]> = {
  domains: [{key:'name',label:'도메인 그룹'}, {key:'domain',label:'표준 도메인',code:true}, {key:'format',label:'형식',code:true},
    {key:'type',label:'TYPE',code:true}, {key:'length',label:'LENGTH'}, {key:'note',label:'비고'}],
  words: [{key:'id',label:'ID',derived:WORD_ID}, {key:'name',label:'단어명'}, {key:'classifier',label:'분류어 여부',tip:'분류어는 용어의 마지막에 붙어 규격을 정하는 단어입니다(코드·명·번호·일자 등).'},
    {key:'description',label:'단어 정의'}, {key:'english',label:'영문'}, {key:'abbr',label:'영문 약어',code:true},
    {key:'synonyms',label:'동의어',tip:'같은 뜻의 표준 단어가 이미 있어 등록하지 않은 비표준 단어입니다. 정의를 다르게 적어 신청하면 표준 단어가 될 수 있습니다.'},
    {key:'similar',label:'유의어',tip:'뜻이 비슷해 헷갈리기 쉬운 다른 표준 단어입니다. AI가 추천한 유의어는 관리자가 승인할 때까지 승인 대기로 표시합니다.'},
    {key:'forbidden',label:'금칙어',tip:'이 단어를 대신해 쓰지 않기로 한 말입니다. 그 말이 다른 뜻의 표준 단어로 따로 등록돼 있을 수도 있습니다. 예) 식별자를 ID라고 부르지 않기'}, {key:'note',label:'비고'}, {key:'systems',label:'관련 시스템',derived:WORD_SYNC}, {key:'usage',label:'용어 연결 현황',derived:WORD_USAGE}],
  terms: [{key:'id',label:'ID'}, {key:'name',label:'용어'}, {key:'english',label:'영문명'}, {key:'abbr',label:'영문 약어',code:true},
    {key:'description',label:'용어 설명'}, {key:'note',label:'비고'}, {key:'systems',label:'관련 시스템',derived:TERM_SYSTEMS}, {key:'sources',label:'원천 매핑 현황'}],
};
const PLACEHOLDER: Record<Kind, string> = {
  domains: '도메인 그룹\t표준 도메인\t형식\tTYPE\tLENGTH\t비고\n번호\tV10\tV\tVARCHAR\t10\t\n금액\tN(15,2)\tN\tNUMERIC\t15,2\t',
  words: 'DEL_YN\t단어 ID\t단어명\t영문 약어\t영문\t동의어\t유의어\t금칙어\t단어 정의\t분류어 여부\t비고\nN\tW01\t접수\tRCPT\tReceipt\t수령\t등록\t\t신청을 받아들임\tN\t\nN\tW02\t번호\tNO\tNumber\t\t\t넘버\t차례를 나타내는 수\tY\t',
  terms: 'ID\t용어\t영문명\t영문 약어\t용어 설명\t비고\t원천 매핑 현황\t단어 조합\t도메인\n1\t고객 번호\tCustomer Number\tCUST_NO\t고객을 식별하는 번호\t\tSHOP.ORD.CUSTOMER_NO\t고객+번호\t번호 V10',
};
const REMOVED: Record<Removed, string> = { '': '삭제 제외', include: '삭제 포함', only: '삭제만' };

/** 행에서 이미 보이는 확인(원천 매핑 현황 열의 '미연결')은 빼고, 목록의 모든 용어에 같은 확인은 표 위에 한 번만 적는다. */
export function rowChecks(entries: Entry[]) {
  const own = (entry: Entry) => (entry.checks ?? []).filter(check => check !== '원천 미연결');
  const live = entries.filter(entry => entry.deleted !== 'Y');
  const shared = live.length > 1 ? own(live[0]).filter(check => live.every(entry => own(entry).includes(check))) : [];
  return { shared, of: (entry: Entry) => own(entry).filter(check => !shared.includes(check)) };
}

function EntryTable({ kind, entries, query = '', edit, history, duplicate, explore, edits, filters, restore, checks }: { query?:string; filters?: FilterSource; edits?:ReturnType<typeof useCellEdits>; explore?: (row:Entry, path?:string)=>void; duplicate?: (entry:Entry) => void; history?: (value: string) => void; kind: Kind; entries: Entry[]; edit?: (entry: Entry, remove: boolean) => void; restore?: (entry: Entry) => void; checks?: ReturnType<typeof rowChecks> }) {
  const [expanded,setExpanded] = useState<number[]>([]);
  const visible = useSearchRows(entries,query);
  const term = kind === 'terms';
  const checksOf = checks?.of ?? ((entry: Entry) => entry.checks ?? []);
  const detailLabel = term ? '사용처·근거' : '사용 용어';
  const rowName = (entry:Entry) => {
    const context = kind === 'domains' ? entry.domain : entry.id || entry.sources?.map(sourcePathText).join(', ');
    return [entry.name,context].filter(Boolean).join(' ');
  };
  const columns = COLUMNS[kind].filter(column => !!edits || (!column.derived && (term || column.key === 'classifier' || column.key === 'name' || column.key === 'abbr' || entries.some(entry => cell(entry, column.key)))));
  const noNote = !entries.some(entry => cell(entry, 'note')) && !Object.values(edits?.draft?.rows ?? {}).some(row => 'note' in row.values);
  return <table className={'std-table is-compact' + (noNote ? ' has-no-note' : '')}>
    <thead><tr>{!edit && <th scope="col">줄</th>}{columns.map(column => <th key={column.key} scope="col" className={column.derived ? 'dict-derived' : undefined}>
        {column.label}{column.derived && <HelpTip icon={<LockKeyhole size={13} aria-hidden="true"/>} text={column.derived}/>}{column.tip && <HelpTip text={column.tip}/>}<ColumnFilter column={column.key} label={column.label} source={filters}/></th>)}
      {edit && <th scope="col" className="dict-actions">탐색 · 변경 요청
        <HelpTip text={'삭제 요청이 승인되면 목록에서 빠집니다. 삭제만 보기에서 관리자가 복원할 수 있습니다.' +
          (practice ? '' : ' 초기에 ' + kinds[kind] + ' 사전 전체를 비우려면 서버를 끄고 gov_reset.cmd --' + kinds[kind] + ' 명령을 실행하세요. 이 작업은 복원할 수 없습니다.')}/>
      </th>}</tr></thead>
    <tbody>{visible.map(entry => { const removed = entry.deleted === 'Y'; return <Fragment key={entry.line}><tr className={removed ? 'is-deleted' : undefined}>
      {!edit && <td className="std-line">{entry.line}</td>}
      {columns.map(column => <DictionaryCell key={column.key} entry={entry} column={column} edits={edits}>
        {term && column.key === 'name' ? <>
          <button className="text-button gov-expand" aria-expanded={expanded.includes(entry.line)}
            onClick={() => setExpanded(prev => prev.includes(entry.line) ? prev.filter(n => n !== entry.line) : [...prev,entry.line])}>
            <ChevronDown size={15}/>{entry.name}</button>
          {removed && <small className="std-code is-person">DEL_YN Y</small>}
          {!!checksOf(entry).length && !removed && <span className="catalog-check" role="img" tabIndex={0} aria-label={'확인 필요 · ' + checksOf(entry).join(' · ')}
            data-tip={'확인 필요 · ' + checksOf(entry).join(' · ')}><TriangleAlert size={13} aria-hidden="true"/>{checksOf(entry).length}</span>}</>
        : column.key === 'name' && removed ? <>{entry.name}<small className="std-code is-person">DEL_YN Y</small></>
        : column.key === 'description' && entry.description ? <span className="std-clamp" title={entry.description}>{entry.description}</span>
        : column.key === 'usage' ? entry.usage === undefined ? <span className="std-blank" data-tip="동기화 전입니다">—</span> :
          !entry.usage ? <span className="std-blank">연결 없음</span> : <button className="text-button dict-usage" disabled={!explore}
            aria-label={rowName(entry) + '로 만든 용어 ' + entry.usage.toLocaleString() + '개 보기'} onClick={() => explore?.(entry)}>
            {entry.usage_terms?.length ? <>{entry.usage_terms.join(', ')}{entry.usage > entry.usage_terms.length && <small>외 {(entry.usage - entry.usage_terms.length).toLocaleString()}개</small>}</> :
              entry.usage.toLocaleString() + '개'}</button>
        : column.key === 'similar' && entry.similar_pending?.length ? <>{cell(entry, 'similar') && <span>{cell(entry, 'similar')}</span>}
          <small className="dict-waiting" data-tip="관리자가 승인하면 유의어로 확정됩니다.">승인 대기 · {entry.similar_pending.join(', ')}</small></>
        : column.key === 'sources' ? entry.sources?.length ? <div className="gov-paths">
          {entry.sources.slice(0,2).map(row => {
            const path = sourcePathText(row), cut = path.lastIndexOf('.') + 1;
            return <code key={path}>{!row.system && <span className="std-code is-warn">시스템 미상</span>} {path.slice(0,cut).split(/(?<=\.)/).map((part,i) => <Fragment key={i}>{part}<wbr/></Fragment>)}
              <span className="gov-path-end">{path.slice(cut)} {explore && <button className="rel-path" aria-label={path+' 관계 보기'} onClick={() => explore(entry,path)}><Network size={13}/></button>}</span></code>;
          })}
          {entry.sources.length > 2 && <small>외 {entry.sources.length-2}건</small>}</div> : <span className="std-blank">미연결</span>
        : cell(entry, column.key) ? column.code ? <code>{cell(entry, column.key)}</code> : cell(entry, column.key) : <span className="std-blank">—</span>}</DictionaryCell>)}
      {edit && <td className="dict-actions"><div className="gov-row-actions">
        {removed ? restore && <button className="text-button" aria-label={rowName(entry) + ' 복원'} onClick={() => restore(entry)}><Undo2 size={14}/> 복원</button> : <>
        {explore && <button className="rel-launch" data-tip={detailLabel} aria-label={rowName(entry)+' '+detailLabel} onClick={() => explore(entry)}><Network size={16} aria-hidden="true"/></button>}
        <button disabled={!!edits?.draft?.rows[entry.line]} aria-label={rowName(entry) + ' 수정'} data-tip="수정" className="text-button" onClick={() => edit(entry, false)}><Pencil size={15} aria-hidden="true"/></button>
        {history && <button className="text-button" data-tip="이 이름으로 변경 이력 검색" aria-label={rowName(entry) + ' 이력'} onClick={() => history(entry.name)}><History size={15}/></button>}
        <button disabled={!!edits?.draft?.rows[entry.line]} aria-label={rowName(entry) + ' 삭제 요청'} className="button-quiet dict-delete"
          data-tip={edits?.draft?.rows[entry.line] ? '삭제 요청 · 이 행의 수정 내용을 먼저 신청하거나 되돌려 주세요.' : '삭제 요청'}
          onClick={() => edit(entry, true)}><Trash2 size={15} aria-hidden="true"/></button>
      </>}</div></td>}
    </tr>{term && expanded.includes(entry.line) && <tr><td colSpan={columns.length + 1}><TermDetails entry={entry}/>
      {edit && duplicate && !removed && <div className="catalog-related">
        <button className="text-button" onClick={() => edit({...entry,sources:[...(entry.sources ?? []),{system:'',table:'',column:''}]},false)}>이 용어에 원천 추가</button>
        <button className="text-button" onClick={() => duplicate(entry)}>같은 이름으로 새 용어 신청</button>
      </div>}</td></tr>}</Fragment>; })}</tbody>
  </table>;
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
  const blocked = fresh && !busy ? preview?.blocking_error : null;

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
  }, [text]);
  async function save() {
    if (!fresh || !preview || busy || blocked) return;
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
      {(error || blocked) && <p className="std-error" role="alert">{error || blocked}</p>}
      {!error && !blocked && <span className="std-dialog-status" role="status">{busy ? <><LoaderCircle size={15} className="ui-spin" aria-hidden="true" />읽는 중</>
        : fresh && preview ? `항목 ${(preview.count + (preview.deleted ?? 0)).toLocaleString()}개를 비교합니다` : !text.trim() ? '파일을 올리거나 표를 붙여 넣으세요' : ''}</span>}
      <span className="std-spacer" />
      <button type="button" className="button-quiet" onClick={onClose}>취소</button>
      <button type="button" className="button-primary" disabled={busy || !fresh || !!blocked || !(preview?.count || preview?.deleted) || !by.trim()} onClick={save}>검토 요청</button>
    </div>}>
    <div className="std-import">
      <p className="std-note">DEL_YN(삭제여부)이 Y인 행은 삭제 상태로 보관합니다. 삭제한 항목은 목록에서 빠지고 관리자가 복원할 수 있습니다.</p>
      {kind === 'domains' && <p className="std-note">형식(I·C·V·DTM·BIG·N·B)과 TYPE·LENGTH는 비워 두면 표준 도메인(V10, N(12,2), DTM)에서 채웁니다.</p>}
      {kind === 'terms' && <p className="std-note">원천은 시스템.테이블.컬럼 또는 시스템.스키마.테이블.컬럼으로 적고 여러 개면 쉼표나 줄바꿈으로 구분합니다. ‘원천 매핑 현황’ 열만 쓸 때는 아래 시스템·원천 테이블·원천 컬럼 열을 ‘없음’으로 두세요. 용어 ID가 없으면 이름과 원천 목록이 모두 같을 때만 같은 용어로 봅니다.</p>}
      <PasteBox label={`${label} 표`} value={text} onChange={setText} placeholder={PLACEHOLDER[kind]} disabled={busy && !preview}
        start="file" prefer={kind === 'words' ? '단어' : kind === 'domains' ? '도메인' : '용어'} incoming={incoming}
        hint="열은 머리글 이름으로 알아봅니다. 잘못 잡힌 열은 아래에서 고르세요."
        shape={fresh ? preview : null} onShape={choice => look(choice)} />
      {current && <div>
        <label className="std-check"><input type="checkbox" checked={replace} onChange={e => setReplace(e.target.checked)} />전체 교체 요청</label>
        <p className={replace ? 'std-note is-warn' : 'std-paste-hint'}>{replace ? '표에 빠진 항목은 삭제(DEL_YN=Y) 후보가 되고 빈 칸은 기존 값을 지웁니다.' : '일치하는 항목은 수정하고 나머지는 추가합니다. 표에 없는 항목과 빈 칸의 기존 값은 유지합니다.'}</p>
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
          {!!preview.deleted && <span>DEL_YN Y · {preview.deleted.toLocaleString()}행은 삭제 상태로 보관</span>}
          <IssueChips summary={preview} />
        </div>
        {fresh && preview.columns?.description != null && <DefinitionCleanup key={ticket.current} kind={kind} text={text} preview={preview} picked={prefixes} change={setPrefixes}/>}
        {preview.issues.length > 0 && <ul className="std-issues">{preview.issues.slice(0, 8).map((issue, index) =>
          <li key={index}><span className="std-line">{issue.line}줄</span><b>{issue.name || '(이름 없음)'}</b>{preview.issue_labels[issue.code]}{issue.detail && <small>{issue.detail}</small>}</li>)}
          {preview.issues.length > 8 && <li className="std-blank">외 {(preview.issues.length - 8).toLocaleString()}건이 더 있습니다.</li>}</ul>}
        {preview.sample.length > 0 && <><p className="std-sample-title">앞 {preview.sample.length}개</p><div className="std-table-wrap"><EntryTable kind={kind} entries={preview.sample} /></div></>}
      </div>}
    </div>
  </Modal>;
}

function RestoreDialog({ kind, rows, close, done }: { kind: Kind; rows: Entry[]; close: () => void; done: () => void }) {
  const [reviewer, setReviewer] = useState(rememberedName);
  const [key, setKey] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit() {
    setBusy(true); setError('');
    try {
      await restoreEntries(kind, practice ? 'practice' : key, { lines: rows.map(row => row.line), reviewer: reviewer.trim(), note });
      rememberName(reviewer); done();
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  return <Modal open submitOnEnter title={kinds[kind] + ' ' + rows.length.toLocaleString() + '건 복원'} onClose={() => { if (!busy) close(); }}
    subtitle="관리자가 DEL_YN=Y를 해제합니다. 승인과 같이 새 판이 되고 변경 이력에 ‘복원’으로 남습니다."
    footer={<div className="std-dialog-foot">{error && <p className="std-error" role="alert">{error}</p>}<span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy || !reviewer.trim() || (!practice && !key.trim())} onClick={submit}>{busy ? '복원 중…' : '복원'}</button></div>}>
    <div className="gov-form">
      <p className="wide">{rows.slice(0, 8).map(row => [row.name, kind === 'domains' ? row.domain : row.id].filter(Boolean).join(' ')).join(', ')}
        {rows.length > 8 && ' 외 ' + (rows.length - 8).toLocaleString() + '건'}</p>
      <label><span>관리자 이름</span><input required maxLength={40} value={reviewer} onChange={e => setReviewer(e.target.value)}/></label>
      {practice ? <p>실습 사전에만 반영됩니다.</p> : <label><span>관리자 키</span><input required type="password" autoComplete="off"
        placeholder="사전 PC의 .admin-key 또는 지정한 키" value={key} onChange={e => setKey(e.target.value)}/></label>}
      <label className="wide"><span>복원 사유</span><input maxLength={500} value={note} onChange={e => setNote(e.target.value)}/></label>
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
    setImporting(false); setIncoming(null); setEdit(null); setReceipt(result); setRefresh(n => n + 1);
    const route: WorkspaceRoute = {page:'candidates', batch:result.batch};
    toast('요청 #' + result.batch + ' · ' + result.count.toLocaleString() + '건을 승인 관리로 보냈습니다.',
      {action:{label:'내 신청 보기', href:workspaceHref(route), run:() => onNavigate(route)}});
  }
  const [kind, setKind] = useState<Kind>('terms');
  const [importing, setImporting] = useState(false);
  const [system,setSystem] = useState('');
  const [systems,setSystems] = useState<Record<string,number>>({});
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(PAGE);
  const [rules, setRules] = useState<ColumnRules>({});
  const columnFilter = encodeRules(rules);
  const [result, setResult] = useState<{scope:string; query:string; limit:number; page:EntryPage}>();
  const scroll = useRef<HTMLDivElement>(null);
  const [removed, setRemoved] = useState<Removed>('');
  const [restoring, setRestoring] = useState<Entry[]>();
  const [refresh, setRefresh] = useState(0);
  const [similar, setSimilar] = useState(false);
  const configured = useModelConfigured(active);
  const [issuesOpen, setIssuesOpen] = useState(false);
  const [incoming, setIncoming] = useState<Incoming>(null);
  useFileDrop(active, useCallback((file: File) => { setIncoming({ file }); setImporting(true); }, []));
  useUpdates(active && !editing && !edit && !importing && !trace, 'dictionary', reload);
  useUpdates(active && !editing, 'requests', reload);
  const summary = state?.[kind] ?? null;
  const label = state?.labels?.[kind] ?? (kind === 'words' ? '표준 단어 사전' : kind === 'domains' ? '도메인 사전' : '표준 용어 사전');

  const version = summary?.fingerprint;
  const edits=useCellEdits(kind,version);
  const scope = JSON.stringify([kind, version, system, columnFilter, removed]);
  const list = result?.scope === scope ? result.page : undefined;
  const searching = !!list && (result?.query !== query || result?.limit !== limit);
  const displayedQuery = result?.scope === scope ? result.query : query;
  useLayoutEffect(() => {
    if (scroll.current) scroll.current.scrollTop = 0;
  }, [scope, displayedQuery, result?.limit]);
  useEffect(() => {
    if (!version) return;
    const request = new AbortController();
    getEntries(kind, query, limit - PAGE, PAGE, system, columnFilter, removed, request.signal).then(next => {
      if (request.signal.aborted) return;
      setError('');
      setResult({scope, query, limit, page:next});
      setSystems({...next.systems,'?':next.incomplete ?? 0});
    }, (e: Error) => {
      if (!request.signal.aborted) { setResult(undefined); setError(e.message); }
    });
    return () => request.abort();
  }, [scope, kind, query, limit, version, system, columnFilter, removed, refresh]);

  const changeKind = (next: Kind) => { setKind(next); setQuery(''); setSystem(''); setLimit(PAGE); setIssuesOpen(false); setRules({}); setRemoved(''); };
  const checks = useMemo(() => rowChecks(list?.entries ?? []), [list]);
  const filters = useMemo<FilterSource>(() => ({
    rules, change: next => { setRules(next); setLimit(PAGE); },
    choices: (column, valueQuery) => getEntryChoices(kind, displayedQuery, system, columnFilter, column, valueQuery, removed),
  }), [rules, kind, displayedQuery, system, columnFilter, removed]);

  const table = useMemo(() => version && <EntryTable key={kind} query={displayedQuery} filters={filters} edits={edits} kind={kind} entries={list?.entries ?? []} history={setHistory} checks={checks}
          explore={(entry,path) => setTrace({kind:path ? 'origin' : kind, line:path ? 0 : entry.line, path, version:version})}
          duplicate={({name,words,abbr,english}) => setEdit({mode:'add',seed:{name,words,abbr,english},base:version})}
          restore={entry => setRestoring([entry])}
          edit={(entry, remove) =>
          setEdit({entry, mode:remove ? 'delete':'edit', base:version})} />,
    [list, kind, version, filters, checks, edits.draft, edits.stale]);

  return <div className="std-page">
    {(loadError || error) && <p className="std-error" role="alert">{loadError || error}</p>}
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
        <SyncControl active={active} ready={!!state?.words} watch={state} failed={setError} done={() => { reload(); setRefresh(n => n + 1); }}/>
        {state?.practice_available && <button className="text-button" disabled={opening} onClick={openPractice}
          data-tip="이 PC에서 합성 Excel을 별도 사전에 불러옵니다. 기존 데이터는 유지됩니다.">{opening ? '준비 중…' : '실습 사전 열기'}</button>}
        {kind === 'terms' && <WorkspaceLink className="text-button" to={{page:'termcheck'}} onNavigate={onNavigate}>용어 점검</WorkspaceLink>}
        <WorkspaceLink className="text-button" to={{page:'candidates'}} onNavigate={onNavigate}>
          승인 대기 {pending.toLocaleString()}건 <ArrowRight size={14}/></WorkspaceLink>
      </div>
      <div className="std-dict-search">
        {summary && <>
          <label className="search-box"><Search size={15} aria-hidden="true"/><input type="search" maxLength={200} value={query} aria-label={label + ' 검색'}
            placeholder={kind === 'terms' ? '용어, 약어, 시스템.테이블.컬럼' : kind === 'domains' ? '도메인 그룹, 표준 도메인, TYPE' : '단어, 약어, 영문, 유의어'}
            onChange={e => {setQuery(e.target.value);setLimit(PAGE);}}/></label>
          {kind === 'terms' && <select className="ui-select" aria-label="원천 시스템 필터" value={system} onChange={e => {setSystem(e.target.value);setLimit(PAGE);}}>
            <option value="">전체 시스템</option>
            {Object.keys(systems).filter(k => k !== '?').sort().map(k => <option key={k} value={k}>{k} · {systems[k]}</option>)}
            <option value="?">미연결·시스템 누락 · {systems['?'] ?? 0}</option>
          </select>}
          <select className="ui-select" aria-label="삭제 항목 보기" value={removed} onChange={e => {setRemoved(e.target.value as Removed);setLimit(PAGE);}}>
            {(Object.keys(REMOVED) as Removed[]).map(key => <option key={key} value={key}>{REMOVED[key]}{key !== '' && ' · ' + (list?.deleted ?? summary.deleted ?? 0).toLocaleString()}</option>)}
          </select>
          {list && (displayedQuery || system || columnFilter || removed) && <span>{list.matched.toLocaleString()} / {(list.total + (removed ? list.deleted ?? 0 : 0)).toLocaleString()}개</span>}
        </>}
        <span className="std-spacer"/>
        {!!summary?.count && !edits.draft && <HelpTip icon={<Keyboard size={15} aria-hidden="true"/>}
          text="두 번 클릭하거나 F2로 편집하고 Enter로 확정하고 Esc로 취소합니다. 수정한 셀은 모아서 신청합니다. 자물쇠가 있는 열은 자동 계산합니다. 용어 ID는 행의 수정에서 바꿉니다.">셀 편집</HelpTip>}
        {summary && <a className="button-quiet" href={dictionaryXlsx(kind)} download aria-label="Excel 내려받기" data-tip="승인된 사전 Excel 내려받기"><FileSpreadsheet size={16}/></a>}
        {kind === 'words' ? <button type="button" className="button-secondary std-ai-action"
          disabled={searching || !configured || !list?.entries.length || removed === 'only'}
          data-tip={configured ? '현재 목록에서 단어와 정의를 읽어 유의어를 추천합니다. 찾은 관계는 유의어 열에 승인 대기로 올리고 관리자에게 승인을 요청합니다.' : setupHint}
          onClick={() => setSimilar(true)}><Sparkles size={15}/>AI 유의어 추천</button> :
          kind === 'terms' && <WorkspaceLink className="button-secondary std-ai-action" to={{page:'register'}} onNavigate={onNavigate}
            data-tip={configured ? '원천 컬럼별로 AI 후보와 사전값을 비교해 용어를 신청합니다.' : setupHint}>
            <Sparkles size={15}/>AI 용어 추천</WorkspaceLink>}
        <button type="button" disabled={!state} className="button-secondary" onClick={() => setImporting(true)}>
          <ClipboardPaste size={15}/>{summary ? 'Excel 일괄 요청' : 'Excel 사전 넣기'}</button>
        <button type="button" className="button-primary" disabled={!state} onClick={() => setEdit({mode:'add', base:summary?.fingerprint ?? null})}>
          <Plus size={15}/>{kinds[kind]} 신청</button>
      </div>
      {edits.draft && <EditBar key={'edit-'+kind} kind={kind} columns={COLUMNS[kind]} edits={edits} done={done} active={active}/>}
      {!state ? !loadError && <LoadBar label="사전을 불러오는 중입니다."/> : !summary || (!summary.count && !(removed && summary.deleted)) ? <div className="gov-empty">
        <BookOpen size={28} aria-hidden="true"/>
        {!!summary?.deleted && <button className="button-secondary" onClick={() => {setRemoved('only'); setLimit(PAGE);}}>
          <Undo2 size={15}/>삭제된 항목 {summary.deleted.toLocaleString()}건 보기</button>}
        <h3>{kind === 'words' ? '이름을 만들 때 쓰는 단어부터 등록하세요' : kind === 'domains' ? '도메인 그룹별로 규격을 등록하세요' : '용어를 신청하거나 기존 용어 사전을 가져오세요'}</h3>
        <p>{kind === 'words' ? 'Excel에서 단어명과 영문 약어 열을 선택하세요. 정의가 있으면 함께 가져오고, 단어 ID는 승인할 때 순서대로 매깁니다.' :
          kind === 'domains' ? '도메인 그룹(코드·일시·번호 등)과 표준 도메인(V10·I10·N(12,2)·DTM)을 가져옵니다. 형식·TYPE·LENGTH는 비우면 채웁니다.' : '용어명이 같아도 원천별로 구분합니다. 하나의 용어에 여러 원천 컬럼을 연결할 수 있습니다.'}</p>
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
        {kind === 'terms' && !!checks.shared.length && <p className="dict-hint"><TriangleAlert size={13} aria-hidden="true"/>이 목록의 용어 모두 · {checks.shared.join(' · ')}</p>}
        <FilterSummary rules={rules} labels={Object.fromEntries(COLUMNS[kind].map(column => [column.key, column.label]))} change={next => filters.change(next)}/>
        {(list || columnFilter) && <div className="std-table-wrap" ref={scroll} aria-busy={searching} inert={searching}>{table}</div>}
        {!list && !error && <LoadBar label={label + ' 목록을 불러오는 중입니다.'}/>}
        {list && !list.entries.length && <p className="std-none">맞는 항목이 없습니다.</p>}
        {removed === 'only' && list && list.entries.length > 1 && <div className="std-more">
          <button className="button-secondary" disabled={searching} onClick={() => setRestoring(list.entries)}><Undo2 size={15}/>이 페이지 {list.entries.length.toLocaleString()}건 복원</button></div>}
        {list && list.matched > PAGE && <div className="std-more">
          <button className="button-secondary" disabled={searching || limit <= PAGE} onClick={() => setLimit(limit - PAGE)}>이전</button>
          <span>{Math.min(limit, list.matched).toLocaleString()} / {list.matched.toLocaleString()}개</span>
          <button className="button-secondary" disabled={searching || limit >= list.matched} onClick={() => setLimit(limit + PAGE)}>다음</button></div>}
      </>}
      {summary && <div className="catalog-footer">
        <span>{[summary.label,summary.saved_by,summary.saved_at && savedAt(summary.saved_at).slice(0,10)].filter(Boolean).join(' · ')}</span>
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
    {active && similar && list && summary && <SimilarWords words={list.entries} base={summary.fingerprint} close={() => setSimilar(false)}
      done={receipt => { setSimilar(false); done(receipt); }}/>}
    {active && restoring && <RestoreDialog kind={kind} rows={restoring} close={() => setRestoring(undefined)}
      done={() => { toast(restoring.length.toLocaleString() + '건을 복원했습니다.'); setRestoring(undefined); reload(); }}/>}
    {active && importing && <ImportDialog kind={kind} label={label} current={summary} incoming={incoming} onClose={() => { setImporting(false); setIncoming(null); }}
      onSaved={done}
      onConflict={() => { reload(); }} />}
  </div>;
}
