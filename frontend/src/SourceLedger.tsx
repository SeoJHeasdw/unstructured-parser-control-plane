import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUp, ChevronRight, CircleAlert, Download, Folder, FolderSync, HardDrive, LoaderCircle, Pencil, Plus, ScanSearch, Search, Trash2, TriangleAlert, X } from 'lucide-react';
import { getImportRoots, listImportEntries } from './api/live';
import type { ImportListing, ImportRoots } from './api/live';
import { applyScan, createSource, deleteSource, discardScan, documentSetUrl, getSource, listLedger, listScanItems, listSources, startScan, updateSource } from './api/sources';
import type { ItemFilter, LedgerItem, ScanItem, ScanState, Source, SourceDetail, SourceJob, SourceScan, Verdict } from './api/sources';
import { DocNumber, displayDate, displaySize, statusLabels } from './LiveDocumentView';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import { HelpTip, Modal, Segmented, Tabs, toast, useConfirm } from './ui';
import './sourceLedger.css';

type Navigate = (route: WorkspaceRoute) => void;
type Filter = Verdict | 'duplicates' | '';
type Need = Exclude<NonNullable<ItemFilter['need']>, ''>;

const VERDICTS: Record<Verdict | 'duplicates', { label: string; tip: string }> = {
  added: { label: '추가', tip: '지난 장부에 없던 경로' },
  modified: { label: '변경', tip: '같은 경로인데 내용(원본 해시)이 바뀜' },
  moved: { label: '이동', tip: '이번에 사라진 경로와 원본 해시가 같은 새 경로입니다. 확장자가 달라지면 별도 문서로 처리합니다.' },
  missing: { label: '사라짐', tip: '지난 장부에 있는데 이번 폴더에 없음. 반영할 때 삭제로 기록할지 고른다' },
  unchanged: { label: '그대로', tip: '같은 경로, 같은 내용' },
  unreadable: { label: '읽기 실패', tip: '파일을 읽지 못함. 사라짐으로 보지 않고 장부를 그대로 둔다' },
  duplicates: { label: '같은 내용', tip: '같은 원본 해시를 가진 경로 중 첫 경로를 뺀 수입니다. 장부에는 모두 남고, 같은 확장자끼리만 문서함 문서를 공유합니다.' },
};
const VERDICT_ORDER: (Verdict | 'duplicates')[] = ['added', 'modified', 'moved', 'missing', 'unchanged', 'unreadable', 'duplicates'];
const NEEDS: { id: Need; label: string; tip: string }[] = [
  { id: 'new', label: '새로 가져올 파일', tip: '원본 해시와 확장자가 모두 같은 문서가 없는 경로 수입니다. 용량은 실제로 복사할 분량입니다.' },
  { id: 'unparsed', label: '파싱 전', tip: '문서함에 있지만 파싱한 적 없음' },
  { id: 'parsed', label: '파싱됨', tip: '같은 원본을 이미 파싱했다. 다시 파싱하지 않는다' },
  { id: 'failed', label: '실패·미지원', tip: '같은 원본의 파싱이 실패했거나 처리 경로가 없다' },
  { id: 'left_out', label: '가져오지 않음', tip: '처리 경로가 없는 형식과 0바이트 파일입니다. 장부에만 남고, 파서가 추가되면 다음 반영에서 가져옵니다.' },
];
const PHASES: Record<SourceJob['phase'], string> = {
  listing: '파일 목록 읽는 중', hashing: '원본 해시(SHA-256) 계산 중', matching: '문서함과 맞추는 중',
  importing: '문서함에 복사하는 중', recording: '장부에 기록하는 중', queueing: '파싱 접수하는 중',
};
const STATES: Record<ScanState, string> = { scanning: '비교 중', ready: '반영 전', applying: '반영 중', applied: '반영함', failed: '실패', discarded: '버림' };
const PAGE = 100;
const message = (error: unknown) => error instanceof Error ? error.message : '요청을 처리하지 못했습니다.';
const n = (value: number | null | undefined) => (value ?? 0).toLocaleString('ko-KR');
const folderText = (source: Pick<Source, 'root' | 'folder'>) => source.folder ? `${source.root}${source.root.includes('\\') ? '\\' : '/'}${source.folder.replaceAll('/', source.root.includes('\\') ? '\\' : '/')}` : source.root;
function duration(seconds: number | null | undefined) {
  if (seconds == null) return '';
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))}초`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}분 ${Math.round(seconds % 60)}초` : `${Math.floor(minutes / 60)}시간 ${minutes % 60}분`;
}
const rate = (bytes: number | null | undefined, seconds: number | null | undefined) =>
  bytes && seconds && seconds > 0 ? `${displaySize(bytes / seconds)}/초` : '';

function DocCell({ item, onNavigate }: { item: { doc_id?: string | null; document_id: string | null; doc_seq: number | null; doc_status: string | null; doc_name: string | null }; onNavigate: Navigate }) {
  const id = item.doc_id ?? item.document_id;
  if (!id || !item.doc_status) return <span className="sl-muted">—</span>;
  return <WorkspaceLink className="sl-doc" to={{ page: 'live', doc: id }} onNavigate={onNavigate} data-tip={item.doc_name ?? undefined}>
    <DocNumber seq={item.doc_seq}/><span>{statusLabels[item.doc_status as keyof typeof statusLabels] ?? item.doc_status}</span></WorkspaceLink>;
}

function Progress({ job }: { job: SourceJob }) {
  const hashing = job.phase === 'hashing' || job.phase === 'importing';
  const share = hashing && job.bytes > 0 ? job.bytes_done / job.bytes : null;
  const elapsed = Date.now() / 1000 - job.started;
  return <div className="sl-progress" role="status" aria-live="polite">
    <div className="sl-progress-line"><LoaderCircle size={16} className="ui-spin" aria-hidden="true"/><b>{PHASES[job.phase]}</b>
      {hashing && <span>파일 {n(job.files_done)}/{n(job.files)} · {displaySize(job.bytes_done)}/{displaySize(job.bytes)}{rate(job.bytes_done, elapsed) && ` · ${rate(job.bytes_done, elapsed)}`}</span>}
      {job.phase === 'matching' && !!job.fill_total && <span>문서함 원본 해시 채우는 중 {n(job.fill_done)}/{n(job.fill_total)}</span>}
      <span className="sl-muted">{duration(elapsed)} 지남</span></div>
    <div className="sl-bar"><i style={{ width: share === null ? '100%' : `${Math.min(100, Math.round(share * 1000) / 10)}%` }} className={share === null ? 'is-indeterminate' : ''}/></div>
  </div>;
}

function ScanItems({ source, scan, filter, need, onNavigate }: { source: Source; scan: SourceScan; filter: Filter; need: Need | ''; onNavigate: Navigate }) {
  const [query, setQuery] = useState('');
  const [items, setItems] = useState<ScanItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [more, setMore] = useState(0);
  const needle = query.trim();
  useEffect(() => { setMore(0); }, [scan.id, scan.state, filter, need, needle]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    listScanItems(source.id, scan.id, { verdict: filter, need, q: needle, offset: more * PAGE, limit: PAGE }, controller.signal)
      .then(page => { setTotal(page.total); setItems(previous => more ? [...previous, ...page.items] : page.items); })
      .catch(e => { if (!controller.signal.aborted) setError(message(e)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [source.id, scan.id, scan.state, filter, need, needle, more]);
  return <div className="sl-items">
    <div className="sl-items-tools">
      <label className="sl-search"><Search size={15} aria-hidden="true"/><input value={query} onChange={event => setQuery(event.target.value)} placeholder="경로 찾기" aria-label="경로 찾기"/>
        {query && <button type="button" onClick={() => setQuery('')} aria-label="찾기 지우기"><X size={14}/></button>}</label>
      <span className="sl-muted" aria-live="polite">{loading && !items.length ? '불러오는 중' : `${n(total)}개`}</span>
    </div>
    {error && <p className="sl-alert is-error" role="alert"><CircleAlert size={16}/>{error}</p>}
    <div className="sl-table" role="table" aria-label="비교 결과 파일">
      <div className="sl-row is-head" role="row"><span role="columnheader">경로(문서 키)</span><span role="columnheader">판정</span><span role="columnheader" className="sl-num">크기</span><span role="columnheader">문서함</span><span role="columnheader">비고</span></div>
      {items.map(item => <div className="sl-row" role="row" key={item.key}>
        <span role="cell" className="sl-key" data-tip={item.key} data-tip-overflow>{item.key}</span>
        <span role="cell"><span className={`sl-verdict is-${item.verdict}`}>{VERDICTS[item.verdict].label}</span></span>
        <span role="cell" className="sl-num">{item.size == null ? '' : displaySize(item.size)}</span>
        <span role="cell"><DocCell item={item} onNavigate={onNavigate}/></span>
        <span role="cell" className="sl-note sl-reasons">
          {item.note && <span>{item.note}</span>}
          {item.moved_from && <span>이전 경로 <code>{item.moved_from}</code></span>}
          {item.duplicate_of && <span>같은 내용 <code>{item.duplicate_of}</code></span>}
        </span>
      </div>)}
      {!loading && !items.length && !error && <p className="sl-placeholder">{needle ? '경로가 맞는 파일이 없습니다.' : '해당하는 파일이 없습니다.'}</p>}
    </div>
    {items.length < total && <button type="button" className="button-secondary sl-more" disabled={loading} onClick={() => setMore(value => value + 1)}>
      {loading ? '불러오는 중' : `${n(Math.min(PAGE, total - items.length))}개 더 보기`}</button>}
  </div>;
}

function ScanResult({ source, scan, job, onNavigate, onStarted, onChanged }: {
  source: Source; scan: SourceScan | undefined; job: SourceJob | null; onNavigate: Navigate; onStarted: (job: SourceJob | null) => void; onChanged: () => void;
}) {
  const [filter, setFilter] = useState<Filter>('');
  const [need, setNeed] = useState<Need | ''>('');
  const [recordMissing, setRecordMissing] = useState(true);
  const [parse, setParse] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [dialog, ask] = useConfirm();
  const counts = scan?.counts;
  useEffect(() => { setFilter(''); setNeed(''); setError(''); setParse(false); setRecordMissing(!scan?.counts?.missing_alert); }, [scan?.id, scan?.counts?.missing_alert]);
  if (!scan) return <div className="sl-empty-scan"><ScanSearch size={26} strokeWidth={1.5} aria-hidden="true"/>
    <p>아직 비교하지 않았습니다. <b>지난번과 비교</b>를 누르면 폴더의 파일을 모두 읽어 원본 해시를 만들고 지난 장부와 비교합니다. 비교만으로는 문서함과 장부가 바뀌지 않습니다.
      OpenCode에서 이 폴더를 parse 하면 비교와 반영을 함께 합니다.</p></div>;
  const running = job?.scan_id === scan.id;
  const appliedSkips = scan.state === 'applied' ? scan.outcome?.left_out ?? 0 : 0;
  const showSkipped = appliedSkips > 0 && need === 'left_out';
  const moved = scan.root !== source.root || scan.folder !== source.folder;
  const stale = scan.state === 'ready' && (moved || scan.base_scan_id !== source.last_scan_id);
  const verdictCount = (id: Verdict | 'duplicates') => id === 'duplicates' ? counts?.duplicates ?? 0 : counts?.[id] ?? 0;
  const candidates = counts ? counts.parse_candidates ?? counts.needs.new_contents + counts.needs.unparsed : 0;
  const willDelete = recordMissing ? counts?.missing ?? 0 : 0;

  async function apply() {
    if (!counts || busy) return;
    const ok = await ask({ title: '장부에 반영', confirm: '장부에 반영', body: <ul className="sl-confirm">
      <li>문서함에 새로 복사: 파일 {n(counts.needs.new_contents)}개({displaySize(counts.needs.new_bytes)}){counts.needs.new > counts.needs.new_contents && `, 같은 내용 ${n(counts.needs.new - counts.needs.new_contents)}개는 한 번만`}. 원본 해시와 확장자가 모두 같으면 한 번만 복사합니다.</li>
      {!!counts.needs.left_out && <li>문서함에 넣지 않음: 처리 경로가 없는 형식·0바이트 파일 {n(counts.needs.left_out)}개. 장부에는 남깁니다.</li>}
      <li>장부 기록: 추가 {n(counts.added)} · 변경 {n(counts.modified)} · 이동 {n(counts.moved)} · {counts.missing ? (recordMissing ? `삭제 ${n(counts.missing)}` : `사라진 ${n(counts.missing)}건은 삭제로 기록하지 않음`) : '삭제 없음'}</li>
      <li>{parse ? '반영한 뒤 파싱한 적 없는 문서를 파싱 대기열에 넣습니다.' : '파싱은 접수하지 않습니다.'}</li>
    </ul> });
    if (!ok) return;
    setBusy(true); setError('');
    try {
      const body = await applyScan(source.id, scan!.id, recordMissing, parse);
      onStarted(body.progress ?? null);
    } catch (e) { setError(message(e)); onChanged(); } finally { setBusy(false); }
  }
  async function discard() {
    if (busy) return;
    if (!await ask({ title: '비교 버리기', confirm: '버리기', danger: true, body: <p>비교 #{scan!.seq}의 판정을 지웁니다. 문서함과 장부는 바뀌지 않습니다.</p> })) return;
    setBusy(true); setError('');
    try { await discardScan(source.id, scan!.id); onChanged(); } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }

  return <div className="sl-scan">
    {dialog}
    <div className="sl-scan-head">
      <h3>비교 #{scan.seq} <span className={`sl-state is-${scan.state}`}>{STATES[scan.state]}</span></h3>
      <span className="sl-muted">{displayDate(scan.created_at)}{scan.files != null && ` · 파일 ${n(scan.files)}개 · ${displaySize(scan.bytes ?? 0)}`}
        {scan.seconds != null && ` · ${duration(scan.seconds)}`}{rate(scan.bytes, scan.seconds) && ` (${rate(scan.bytes, scan.seconds)})`}</span>
    </div>
    {running && job && <Progress job={job}/>}
    {scan.state === 'failed' && <p className="sl-alert is-error" role="alert"><CircleAlert size={16}/>{scan.error ?? '비교를 끝내지 못했습니다.'}</p>}
    {error && <p className="sl-alert is-error" role="alert"><CircleAlert size={16}/>{error}</p>}
    {counts && <>
      {stale && <p className="sl-alert is-warn" role="status"><TriangleAlert size={16}/>{moved ? '원천 폴더가 바뀌었습니다.' : '이 비교를 시작한 뒤 다른 비교를 장부에 반영했습니다.'} 다시 비교한 뒤 반영하세요.</p>}
      {scan.state === 'ready' && scan.error && !stale && <p className="sl-alert is-warn" role="status"><TriangleAlert size={16}/>{scan.error}</p>}
      {counts.missing_alert && scan.state === 'ready' && <p className="sl-alert is-warn" role="status"><TriangleAlert size={16}/>
        지난 장부 {n(scan.previous_present)}건 중 {n(counts.missing)}건({Math.round(counts.missing / Math.max(1, scan.previous_present ?? 1) * 100)}%)이 이번 폴더에 없습니다. 덤프를 덜 받았는지 확인하세요. 삭제 기록은 기본으로 꺼 두었습니다.</p>}
      <div className="sl-filters" role="group" aria-label="판정으로 거르기">
        <button type="button" aria-pressed={!filter && !showSkipped} onClick={() => { setFilter(''); if (showSkipped) setNeed(''); }}>전체 <b>{n(scan.files != null ? scan.files + counts.missing : 0)}</b></button>
        {VERDICT_ORDER.filter(id => verdictCount(id) > 0).map(id => <button key={id} type="button" aria-pressed={filter === id} className={`is-${id}`}
          onClick={() => { setFilter(filter === id ? '' : id); if (showSkipped) setNeed(''); }} data-tip={VERDICTS[id].tip}>{VERDICTS[id].label} <b>{n(verdictCount(id))}</b></button>)}
        {appliedSkips > 0 && <button type="button" aria-pressed={showSkipped} onClick={() => { setFilter(''); setNeed(showSkipped ? '' : 'left_out'); }}
          data-tip="처리 경로가 없는 형식과 0바이트 파일의 경로 및 사유를 봅니다.">가져오지 않음 <b>{n(appliedSkips)}</b></button>}
      </div>
      {scan.state !== 'applied' && <div className="sl-needs" role="group" aria-label="문서함 상태로 거르기">
        <span className="sl-muted">문서함</span>
        {NEEDS.map(item => {
          const count = counts.needs[item.id] ?? 0;
          if (item.id === 'left_out' && !count) return null;
          return <button key={item.id} type="button" aria-pressed={need === item.id} disabled={!count && need !== item.id} data-tip={item.tip}
            onClick={() => setNeed(need === item.id ? '' : item.id)}>{item.label} <b>{n(count)}</b>{item.id === 'new' && !!count && <small>{displaySize(counts.needs.new_bytes)}</small>}</button>;
        })}
        {!!counts.needs.processing && <span className="sl-muted">처리 중 {n(counts.needs.processing)}</span>}
        <HelpTip text="숫자는 비교를 마친 때의 문서함 기준이고, 아래 목록의 문서 상태는 지금 값입니다."/>
      </div>}
      <ScanItems source={source} scan={scan} filter={filter} need={scan.state === 'applied' && !showSkipped ? '' : need} onNavigate={onNavigate}/>
      {scan.state === 'ready' && <div className="sl-apply">
        <div className="sl-apply-options">
          {counts.missing > 0 && <label><input type="checkbox" checked={recordMissing} onChange={event => setRecordMissing(event.target.checked)}/>사라진 {n(counts.missing)}건을 삭제로 기록</label>}
          <label><input type="checkbox" checked={parse} onChange={event => setParse(event.target.checked)}/>반영한 뒤 파싱 전 문서 파싱 접수{candidates > 0 && ` (약 ${n(candidates)}건)`}</label>
        </div>
        <div className="sl-apply-actions">
          <button type="button" className="button-secondary" onClick={() => void discard()} disabled={busy || !!job}>버리기</button>
          <button type="button" className="button-primary" onClick={() => void apply()} disabled={busy || !!job || stale}
            data-tip={stale ? '다시 비교한 뒤 반영할 수 있습니다' : job ? '다른 원천 작업이 끝난 뒤 반영할 수 있습니다' : undefined}>
            장부에 반영{willDelete ? ` · 삭제 ${n(willDelete)}` : ''}</button>
        </div>
      </div>}
      {scan.state === 'applied' && scan.outcome && <p className="sl-outcome" role="status">
        {scan.applied_at && `${displayDate(scan.applied_at)} ${scan.options?.via === 'agent' ? 'OpenCode에서 ' : ''}반영 · `}새로 가져옴 {n(scan.outcome.imported)} · 문서함 연결 {n(scan.outcome.linked)}
        {!!scan.outcome.skipped && <> · <b className="is-warn">건너뜀 {n(scan.outcome.skipped)}</b>(비고에 사유)</>}
        {!!scan.outcome.left_out && ` · 문서함에 넣지 않음 ${n(scan.outcome.left_out)}(비고에 사유)`}
        {scan.options?.via === 'agent' ? ' · 파싱은 OpenCode 묶음(B번호)이 접수' : scan.options?.parse ? ` · 파싱 접수 ${n(scan.outcome.queued)}${scan.outcome.not_queued ? `(접수 못 함 ${n(scan.outcome.not_queued)})` : ''}` : ' · 파싱 접수 안 함'}
        {scan.options && !scan.options.record_missing && !!counts.missing && ` · 사라진 ${n(counts.missing)}건은 삭제로 기록하지 않음`}</p>}
    </>}
  </div>;
}

function Ledger({ source, scans, onNavigate }: { source: Source; scans: SourceScan[]; onNavigate: Navigate }) {
  const [state, setState] = useState<'present' | 'deleted' | 'all'>('present');
  const [query, setQuery] = useState('');
  const [items, setItems] = useState<LedgerItem[]>([]);
  const [total, setTotal] = useState(0);
  const [more, setMore] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const seqOf = useMemo(() => new Map(scans.map(scan => [scan.id, scan.seq])), [scans]);
  const needle = query.trim();
  useEffect(() => { setMore(0); }, [source.id, source.last_scan_id, state, needle]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    listLedger(source.id, { state, q: needle, offset: more * PAGE, limit: PAGE }, controller.signal)
      .then(page => { setTotal(page.total); setItems(previous => more ? [...previous, ...page.items] : page.items); })
      .catch(e => { if (!controller.signal.aborted) setError(message(e)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [source.id, source.last_scan_id, state, needle, more]);
  const seq = (id: string | null) => id && seqOf.has(id) ? `#${seqOf.get(id)}` : '';
  return <div className="sl-items">
    <div className="sl-items-tools">
      <Segmented label="장부 상태" value={state} onChange={setState} options={[{ id: 'present', label: `있음 ${n(source.present)}` }, { id: 'deleted', label: `삭제됨 ${n(source.deleted)}` }, { id: 'all', label: '전체' }]}/>
      <label className="sl-search"><Search size={15} aria-hidden="true"/><input value={query} onChange={event => setQuery(event.target.value)} placeholder="경로 찾기" aria-label="장부에서 경로 찾기"/>
        {query && <button type="button" onClick={() => setQuery('')} aria-label="찾기 지우기"><X size={14}/></button>}</label>
      <span className="sl-muted">{n(total)}개</span>
      {source.last_scan_id && source.present > 0 && <div className="sl-export">
        <a className="button-secondary" href={documentSetUrl(source.id)} download>
          <Download size={14} aria-hidden="true"/>현재 문서 전체 JSONL
        </a>
        <HelpTip text="검색 조건과 관계없이 삭제되지 않은 경로를 한 줄씩 저장합니다. 최신 파싱에 성공한 본문만 포함합니다. watsonx.data 연계용 중간 파일이며 외부로 전송하지 않습니다."/>
      </div>}
    </div>
    {error && <p className="sl-alert is-error" role="alert"><CircleAlert size={16}/>{error}</p>}
    <div className="sl-table is-ledger" role="table" aria-label="장부">
      <div className="sl-row is-head" role="row"><span role="columnheader">경로(문서 키)</span><span role="columnheader">상태</span><span role="columnheader" className="sl-num">크기</span><span role="columnheader">문서함</span><span role="columnheader">기록</span></div>
      {items.map(item => <div className="sl-row" role="row" key={item.key}>
        <span role="cell" className="sl-key" data-tip={item.key} data-tip-overflow>{item.key}</span>
        <span role="cell"><span className={`sl-verdict ${item.state === 'present' ? 'is-unchanged' : 'is-missing'}`}>{item.state === 'present' ? '있음' : '삭제됨'}</span></span>
        <span role="cell" className="sl-num">{item.size == null ? '' : displaySize(item.size)}</span>
        <span role="cell"><DocCell item={item} onNavigate={onNavigate}/></span>
        <span role="cell" className="sl-note">처음 {seq(item.first_scan_id)}{item.changed_scan_id && item.changed_scan_id !== item.first_scan_id ? ` · 바뀜 ${seq(item.changed_scan_id)}` : ''}
          {item.deleted_scan_id ? ` · 삭제 ${seq(item.deleted_scan_id)}` : ''}{item.moved_to && <> · 이동 <code>{item.moved_to}</code></>}</span>
      </div>)}
      {!loading && !items.length && !error && <p className="sl-placeholder">{source.last_scan_id ? '해당하는 항목이 없습니다.' : '아직 장부에 반영한 비교가 없습니다.'}</p>}
    </div>
    {items.length < total && <button type="button" className="button-secondary sl-more" disabled={loading} onClick={() => setMore(value => value + 1)}>{n(Math.min(PAGE, total - items.length))}개 더 보기</button>}
  </div>;
}

function History({ scans, current, onPick }: { scans: SourceScan[]; current?: string; onPick: (id: string) => void }) {
  if (!scans.length) return <p className="sl-placeholder">비교한 기록이 없습니다.</p>;
  return <div className="sl-table is-history" role="table" aria-label="비교 기록">
    <div className="sl-row is-head" role="row"><span role="columnheader">비교</span><span role="columnheader">상태</span><span role="columnheader" className="sl-num">파일</span><span role="columnheader" className="sl-num">추가 · 변경 · 이동 · 사라짐</span><span role="columnheader">반영</span></div>
    {scans.map(scan => <div className={'sl-row' + (scan.id === current ? ' is-current' : '')} role="row" key={scan.id}>
      <span role="cell">{scan.state === 'discarded' ? <>#{scan.seq}</> : <button type="button" className="sl-pick" aria-current={scan.id === current || undefined}
        onClick={() => onPick(scan.id)} aria-label={`비교 #${scan.seq} 결과 보기`}>#{scan.seq}</button>} <small className="sl-muted">{displayDate(scan.created_at)}</small></span>
      <span role="cell"><span className={`sl-state is-${scan.state}`}>{STATES[scan.state]}</span></span>
      <span role="cell" className="sl-num">{scan.files == null ? '' : `${n(scan.files)} · ${displaySize(scan.bytes ?? 0)}`}</span>
      <span role="cell" className="sl-num">{scan.counts ? `${n(scan.counts.added)} · ${n(scan.counts.modified)} · ${n(scan.counts.moved)} · ${n(scan.counts.missing)}` : ''}</span>
      <span role="cell" className="sl-note">{scan.outcome ? `${scan.options?.via === 'agent' ? 'OpenCode · ' : ''}가져옴 ${n(scan.outcome.imported)}${scan.options?.parse ? ` · 파싱 접수 ${n(scan.outcome.queued)}` : ''}` : scan.error ?? ''}</span>
    </div>)}
  </div>;
}

function SourceEditor({ source, onClose, onSaved, onRemove }: { source?: Source; onClose: () => void; onSaved: (source: Source) => void; onRemove: (source: Source) => void }) {
  const [roots, setRoots] = useState<ImportRoots | null>(null);
  const [rootIndex, setRootIndex] = useState(0);
  const [path, setPath] = useState('');
  const [listing, setListing] = useState<ImportListing | null>(null);
  const [name, setName] = useState(source?.name ?? '');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const nameRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    getImportRoots(controller.signal).then(body => {
      setRoots(body);
      const index = source ? body.roots.findIndex(root => root.path === source.root) : 0;
      if (source && index >= 0) { setRootIndex(index); setPath(source.folder); }
    }).catch(e => { if (!controller.signal.aborted) setError(message(e)); });
    return () => controller.abort();
  }, [source]);
  const root = roots?.roots[rootIndex];
  useEffect(() => {
    if (!root) return;
    const controller = new AbortController();
    listImportEntries(root.index, path, false, controller.signal).then(setListing)
      .catch(e => { if (!controller.signal.aborted) { setListing(null); setError(message(e)); } });
    return () => controller.abort();
  }, [root, path]);
  const segments = path.split('/').filter(Boolean);
  async function save() {
    if (!root || saving) return;
    setSaving(true); setError('');
    try {
      const saved = source ? await updateSource(source.id, { name: name.trim(), root: root.index, folder: path })
        : await createSource(name.trim(), root.index, path);
      onSaved(saved);
    } catch (e) { setError(message(e)); } finally { setSaving(false); }
  }
  return <Modal open size="md" flush initialFocus={nameRef} onClose={onClose} title={source ? '원천 고치기' : '원천 추가'}
    subtitle="원천 시스템 하나에 덤프 폴더 하나를 둡니다. 문서 키는 이 폴더 기준 상대 경로라, 덤프를 새 폴더에 받아도 폴더만 바꾸면 장부가 이어집니다."
    footer={<div className="sl-editor-foot"><code title={root ? folderText({ root: root.path, folder: path }) : ''}>{root ? folderText({ root: root.path, folder: path }) : ''}</code>
      <div>{source && <button type="button" className="button-secondary is-danger" onClick={() => onRemove(source)}><Trash2 size={14} aria-hidden="true"/>원천 지우기</button>}
        <button type="button" className="button-secondary" onClick={onClose}>취소</button>
        <button type="button" className="button-primary" disabled={!root || !name.trim() || saving} onClick={() => void save()}>{source ? '저장' : '이 폴더로 원천 추가'}</button></div></div>}>
    <div className="sl-editor">
      <label className="sl-field"><span>원천 이름</span>
        <input ref={nameRef} value={name} onChange={event => setName(event.target.value)} maxLength={60} placeholder="예: 원천 시스템 이름"/>
        <small>검색 컬렉션과 내보낼 묶음을 가르는 이름입니다. OpenCode가 폴더를 parse 하며 만든 원천은 폴더 이름이 들어가 있으니 필요하면 바꾸세요.</small></label>
      <div className="sl-where"><HardDrive size={16} aria-hidden="true"/>
        {roots && roots.roots.length > 1 ? <select className="ui-select" aria-label="허용 폴더" value={rootIndex} onChange={event => { setRootIndex(Number(event.target.value)); setPath(''); }}>
          {roots.roots.map(item => <option key={item.index} value={item.index}>{item.path}</option>)}</select>
          : <code>{root?.path ?? (roots ? '열 수 있는 허용 폴더가 없습니다' : '허용 폴더 확인 중')}</code>}</div>
      {root && <nav className="sl-crumbs" aria-label="고른 폴더">
        <button type="button" onClick={() => setPath('')} aria-current={!segments.length ? 'location' : undefined}>{root.name}</button>
        {segments.map((segment, index) => <span key={index}><ChevronRight size={14} aria-hidden="true"/>
          <button type="button" onClick={() => setPath(segments.slice(0, index + 1).join('/'))} aria-current={index === segments.length - 1 ? 'location' : undefined}>{segment}</button></span>)}
      </nav>}
      <div className="sl-folders">
        {listing && listing.parent !== null && <button type="button" onClick={() => setPath(listing.parent ?? '')}><ArrowUp size={16} aria-hidden="true"/>상위 폴더</button>}
        {listing?.folders.map(folder => <button type="button" key={folder.path} onClick={() => setPath(folder.path)} aria-label={`${folder.name} 폴더 열기`}>
          <Folder size={16} aria-hidden="true"/>{folder.name}<ChevronRight size={14} className="sl-go" aria-hidden="true"/></button>)}
        {listing && !listing.folders.length && <p className="sl-muted">하위 폴더가 없습니다. 지금 폴더를 원천 폴더로 씁니다.</p>}
        {listing && <p className="sl-muted">이 폴더의 파일 {n(listing.files.length)}개{listing.truncated ? ' 이상' : ''}(하위 폴더 제외)</p>}
      </div>
      {error && <p className="sl-alert is-error" role="alert"><CircleAlert size={16}/>{error}</p>}
    </div>
  </Modal>;
}

export default function SourceLedger({ active, onNavigate }: { active: boolean; onNavigate: Navigate }) {
  const [sources, setSources] = useState<Source[] | null>(null);
  const [job, setJob] = useState<SourceJob | null>(null);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState('');
  const [detail, setDetail] = useState<SourceDetail | null>(null);
  const [reload, setReload] = useState(0);
  const [tab, setTab] = useState<'scan' | 'ledger' | 'history'>('scan');
  const [viewing, setViewing] = useState<string>();
  const [editor, setEditor] = useState<{ source?: Source } | null>(null);
  const [starting, setStarting] = useState(false);
  const [dialog, ask] = useConfirm();
  const running = useRef(false);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const body = await listSources(signal);
      setSources(body.sources); setJob(body.job); setError('');
      setSelected(current => current && body.sources.some(source => source.id === current) ? current : body.sources[0]?.id ?? '');
    } catch (e) { if (!signal?.aborted) setError(message(e)); }
  }, []);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [active, refresh, reload]);
  const busy = !!job;
  useEffect(() => {
    if (!active) return;
    // OpenCode의 폴더 parse는 화면 밖에서 비교·반영하므로 작업이 없을 때도 가끔 목록을 다시 읽는다.
    const timer = window.setInterval(() => void refresh(), busy ? 1000 : 5000);
    return () => window.clearInterval(timer);
  }, [active, busy, refresh]);
  useEffect(() => {
    if (busy) { running.current = true; return; }
    if (running.current) { running.current = false; setReload(value => value + 1); }
  }, [busy]);
  const latest = sources?.find(item => item.id === selected)?.latest_scan;
  useEffect(() => {
    if (!active || !selected) { setDetail(null); return; }
    const controller = new AbortController();
    getSource(selected, controller.signal).then(setDetail).catch(e => { if (!controller.signal.aborted) setError(message(e)); });
    return () => controller.abort();
  }, [active, selected, reload, job?.scan_id, latest?.id, latest?.state]);
  useEffect(() => { setViewing(undefined); setTab('scan'); }, [selected]);

  const source = sources?.find(item => item.id === selected);
  const scans = detail?.id === selected ? detail.scans : [];
  const shown = scans.find(scan => scan.id === viewing) ?? scans.find(scan => scan.state !== 'discarded');
  const ownJob = job && job.source_id === selected ? job : null;

  async function scanNow() {
    if (!source || starting) return;
    setStarting(true); setError('');
    try {
      const scan = await startScan(source.id);
      setJob(scan.progress ?? null); setViewing(scan.id); setTab('scan'); setReload(value => value + 1);
    } catch (e) { setError(message(e)); } finally { setStarting(false); }
  }
  function saved(next: Source) {
    setEditor(null); setSelected(next.id); setReload(value => value + 1);
    toast(editor?.source ? `원천을 고쳤습니다: ${next.name}` : `원천을 추가했습니다: ${next.name}. 지난번과 비교를 눌러 시작하세요.`);
  }
  async function remove(target: Source) {
    setEditor(null);
    const ok = await ask({ title: '원천 지우기', confirm: '지우기', danger: true, body: <p>원천 <b>{target.name}</b>의 장부({n(target.present + target.deleted)}건)와 비교 기록을 지웁니다.
      문서함의 문서와 원래 폴더의 파일은 그대로입니다. 지운 장부는 되돌릴 수 없고, 같은 폴더를 다시 비교하면 모두 추가로 나옵니다.</p> });
    if (!ok) return;
    try {
      await deleteSource(target.id);
      toast(`원천을 지웠습니다: ${target.name}`);
      setSelected(''); setReload(value => value + 1);
    } catch (e) { setError(message(e)); }
  }
  function started(next: SourceJob | null) {
    if (next) setJob(next);
    setReload(value => value + 1);
  }

  return <div className="sl-root">
    {dialog}
    {error && <p className="sl-alert is-error" role="alert"><CircleAlert size={16}/>{error}</p>}
    {sources && !sources.length && <div className="sl-empty"><FolderSync size={28} strokeWidth={1.5} aria-hidden="true"/>
      <h2>아직 원천이 없습니다</h2>
      <p>원천 시스템마다 내려받은 덤프 폴더를 하나 정합니다. 매번 같은 폴더(또는 바꾼 폴더)를 지난 장부와 비교하고, 확인한 뒤 새 파일·바뀐 파일만 문서함에 가져옵니다.
        OpenCode에서 폴더를 parse 하면 그 폴더가 폴더 이름으로 여기에 등록되고, 비교와 반영을 함께 합니다.</p>
      <button type="button" className="button-primary" onClick={() => setEditor({})}><Plus size={15} aria-hidden="true"/>원천 추가</button></div>}
    {!!sources?.length && <div className="sl-layout">
      <aside className="sl-sources" aria-label="원천 목록">
        <div className="sl-sources-head"><h2>원천 {n(sources.length)}</h2>
          <button type="button" className="button-secondary" onClick={() => setEditor({})}><Plus size={15} aria-hidden="true"/>원천 추가</button></div>
        <ul>{sources.map(item => <li key={item.id}><button type="button" aria-current={item.id === selected || undefined} onClick={() => setSelected(item.id)}>
          <b>{item.name}{job?.source_id === item.id && <LoaderCircle size={14} className="ui-spin" aria-label="작업 중"/>}</b>
          <code>{item.folder || '(허용 폴더 바로 아래)'}</code>
          <small>장부 {n(item.present)}건{item.last_scan ? ` · ${displayDate(item.last_scan.applied_at ?? item.last_scan.created_at)} 반영` : ' · 반영 전'}
            {item.latest_scan?.state === 'ready' && item.latest_scan.id !== item.last_scan_id ? ' · 반영 전 비교 있음' : ''}</small>
        </button></li>)}</ul>
      </aside>
      {source && <section className="sl-detail" aria-labelledby="sl-source-title">
        <header className="sl-detail-head">
          <div><h2 id="sl-source-title">{source.name}</h2>
            <p><code data-tip-overflow data-tip={folderText(source)}>{folderText(source)}</code>
              <button type="button" className="text-button" onClick={() => setEditor({ source })}><Pencil size={13} aria-hidden="true"/>이름·폴더 고치기</button></p></div>
          <button type="button" className="button-primary" onClick={() => void scanNow()} disabled={busy || starting}
            data-tip={busy ? '원천 작업은 한 번에 하나입니다. 지금 작업이 끝난 뒤 비교할 수 있습니다' : '폴더의 파일을 모두 읽어 지난 장부와 비교합니다. 반영은 결과를 본 뒤 따로 합니다'}>
            {starting ? <LoaderCircle size={15} className="ui-spin" aria-hidden="true"/> : <ScanSearch size={15} aria-hidden="true"/>}지난번과 비교</button>
        </header>
        {ownJob && ownJob.scan_id !== shown?.id && <Progress job={ownJob}/>}
        <Tabs label="원천 보기" value={tab} onChange={setTab} items={[
          { id: 'scan', label: shown ? `비교 #${shown.seq}` : '비교 결과' },
          { id: 'ledger', label: '장부', badge: n(source.present) },
          { id: 'history', label: '비교 기록', badge: scans.length ? n(scans.length) : undefined },
        ]}>{current => current === 'scan' ? <ScanResult source={source} scan={shown} job={ownJob} onNavigate={onNavigate} onStarted={started} onChanged={() => setReload(value => value + 1)}/>
          : current === 'ledger' ? <Ledger source={source} scans={scans} onNavigate={onNavigate}/>
          : <History scans={scans} current={shown?.id} onPick={id => { setViewing(id); setTab('scan'); }}/>}</Tabs>
      </section>}
    </div>}
    {editor && <SourceEditor source={editor.source} onClose={() => setEditor(null)} onSaved={saved} onRemove={target => void remove(target)}/>}
  </div>;
}
