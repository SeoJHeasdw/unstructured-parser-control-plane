import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, CircleAlert, Inbox, RefreshCw, Search, Sparkles, Undo2 } from 'lucide-react';
import { LoadBar, toast } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import { workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import { practice, savedAt, sourcePathText } from './api';
import type { Kind } from './api';
import { actions, getBatches, getChanges, getChangeChoices, kinds } from './governance';
import type { Batch, Change } from './governance';
import ColumnFilter, { FilterSummary } from './ColumnFilter';
import { encodeRules } from './columnFilters';
import type { ColumnRules, FilterSource } from './columnFilters';
import { inspect, useModels, useQueue, setupHint } from './ai';
import type { ModelChoice, Opinion } from './ai';
import { ChangeTable, RequestMeta, ReviewNote, summary } from './ChangeTable';
import ReviewDialog from './ReviewDialog';
import UndoDialog, { undoResult } from './UndoDialog';
import { Transfer } from './Transfer';
import { states } from './designs';
import { CompareCell, Description, MappingHeaders, MappingOrigin, mappingLabels } from './TermColumns';
import { ModelPicker } from './AgentPanel';
import { useUpdates } from './sync';
import './standards.css';
import './catalog.css';
import './review.css';

const PAGE = 50;
const REVIEW_LABELS = {...mappingLabels, description:'용어 설명', english:'영문명', action: '변경', content: '변경 내용', author: '요청자', status: '처리 결과'};
const reviewValue = (column: string, value: string) => column === 'action' ? actions[value as keyof typeof actions] ?? value :
  column === 'status' ? value === 'approved' ? '승인' : value === 'rejected' ? '반려' : value : value;

const TABS: Kind[] = ['terms', 'words', 'domains'];

/** 용어 신청의 근거: 용어 등록 신청에서 고른 AI 추천(원문 인용이 있거나 없는), 아니면 사전·직접 입력. */
function basisOf(item: Change) {
  const quoted = item.warnings.find(w => w.includes('“'));
  if (quoted) return {label: 'AI 추천 · 원문 인용', detail: quoted, inferred: false};
  const guess = item.warnings.find(w => w.startsWith('AI '));
  if (guess) return {label: guess.includes('비표준') ? 'AI 비표준 추천' : guess.split(' · ')[0], detail: '검증된 인용 없음 · 담당자 확인 필요', inferred: true};
  return {label: '사전·직접 입력', detail: '', inferred: false};
}

export default function StandardsReview({ history = false, initialQuery = '', initialBatch, onNavigate }: {
  history?: boolean; initialQuery?: string; initialBatch?: number; onNavigate: (route: WorkspaceRoute) => void;
}) {
  const [batches, setBatches] = useState<Batch[]>([]);
  const [id, setId] = useState<number | undefined>(initialBatch);
  const [page, setPage] = useState(0);
  const [query, setQuery] = useState(initialQuery);
  const [kind,setKind] = useState<Kind | ''>('');
  const [updates,setUpdates] = useState(false);
  const [action, setAction] = useState('');
  const [rules, setRules] = useState<ColumnRules>({});
  const columnFilter = encodeRules(rules);
  const [refresh, setRefresh] = useState(0);
  const [selection, setSelection] = useState<number[]>([]);
  const [expanded, setExpanded] = useState<number>();
  const [list, setList] = useState<{total: number; items: Change[]} | null>(null);
  const [error, setError] = useState('');
  /** walk이면 목록을 따라 한 건씩 이어서 검토한다. */
  const [dialog, setDialog] = useState<{batch:Batch; selection: Change[] | null; walk?: boolean}>();
  const [undoing, setUndoing] = useState<Change>();
  const [reviewer, setReviewer] = useState(practice ? '실습 검토자' : '');
  const own = useRef(false);
  const models = useModels(!history, refresh);
  const [choice, setChoice] = useState<ModelChoice>({});
  const connection = choice.connection || models.connections?.[0]?.key;
  const unavailable = !models.configured ? setupHint : choice.connection && !models.connections?.some(c => c.key === choice.connection)
    ? '연결이 해제되었습니다. 생성 모델을 다시 선택하세요.' : '';
  const ai = useQueue<Opinion>(JSON.stringify([id,page,query,action,refresh,history,kind,columnFilter,connection,choice.effort]));
  useUpdates(true, 'requests', () => {
    if (own.current) { own.current = false; void latest().catch(() => setUpdates(true)); }
    else if (selection.length || dialog || undoing || expanded || ai.progress || Object.keys(ai.items).length) setUpdates(true);
    else setRefresh(v => v+1);
  });
  function review(targets:number[]) {
    return ai.run(targets,5,async ids => {
      const data = await inspect(ids, {connection, effort: choice.effort});
      return Object.fromEntries(data.reviews.map(item => [item.id,item]));
    });
  }

  function listParams(from: number) {
    const params = new URLSearchParams({status: history ? 'history' : 'pending', offset: String(from * PAGE), q: query, action, kind});
    if (!history && id) params.set('batch', String(id));
    if (columnFilter) params.set('column_filter', columnFilter);
    return params;
  }
  const filters = useMemo<FilterSource>(() => ({
    rules, change: next => {setRules(next); setPage(0);},
    choices: (column, valueQuery) => getChangeChoices(listParams(0), column, valueQuery),
  }), [rules, history, query, action, kind, id, columnFilter]);
  useEffect(() => {
    let live = true;
    setList(null); setSelection([]); setExpanded(undefined); setError('');
    if (!history && !kind) {
      getBatches().then(groups => {
        if (!live) return;
        setBatches(groups);
        setKind(groups.find(b => b.id === id)?.kind ?? TABS.find(k => groups.some(b => b.kind === k)) ?? 'terms');
      }, e => {if (live) setError(e.message);});
      return () => {live = false;};
    }
    const params = listParams(page);
    const timer = window.setTimeout(() => {
      Promise.all([getChanges(params),history ? [] : getBatches()]).then(([rows,groups]) => {
        if (!live) return;
        if (!history && id && !groups.some(b => b.id === id)) {
          setId(undefined); setPage(0);
          return;
        }
        setList(rows); setBatches(groups);
      }, e => {if (live) setError(e.message);});
    }, query ? 180 : 0);
    return () => {live = false; window.clearTimeout(timer);};
  }, [id, history, page, query, action, refresh, kind, columnFilter]);

  /** 고른 항목과 AI 의견을 유지한 채 목록만 다시 읽는다. */
  async function latest() {
    const [next, groups] = await Promise.all([getChanges(listParams(page)), history ? [] : getBatches()]);
    setList(next); setBatches(groups);
    setSelection(current => current.filter(id => next.items.some(item => item.id === id)));
    return {rows:next.items, groups};
  }
  function inspectRow(item: Change | undefined, groups = batches) {
    const batch = groups.find(b => b.id === item?.batch);
    if (item && batch) setDialog({batch, selection:[item], walk:true});
    else setDialog(undefined);
  }
  async function decided(message: string) {
    toast(message, {action:{label:'변경 이력 보기',href:workspaceHref({page:'changes'}),run:() => onNavigate({page:'changes'})}});
    const at = dialog?.walk ? rows.findIndex(row => row.id === dialog.selection![0].id) : -1;
    if (at < 0) { setDialog(undefined); reload(); return; }
    own.current = true;
    const next = await latest().catch(() => undefined);
    if (!next?.rows.length) { setDialog(undefined); reload(); return; }
    inspectRow(next.rows[Math.min(at, next.rows.length - 1)], next.groups);
  }

  function reload() {
    setUpdates(false); setPage(0); setRefresh(v => v+1);
  }
  function changeKind(next: Kind | '') {
    setKind(next); setPage(0); setId(undefined); setRules({}); setSelection([]);
  }
  const rows = list?.items ?? [];
  const selected = rows.filter(item => selection.includes(item.id));
  const byId = new Map(batches.map(batch => [batch.id,batch]));
  const matchingBatches=batches.filter(b=>!kind||b.kind===kind);
  const group = history ? undefined : id ? byId.get(id) : matchingBatches.length === 1 ? matchingBatches[0] : undefined;
  const filtered = (history && !!kind) || !!query || !!action || !!columnFilter || !!selection.length;
  const selectedBatch = byId.get(selected[0]?.batch);
  const oneBatch = rows.length > 0 && rows.every(row => row.batch === rows[0].batch);
  const total = matchingBatches.reduce((sum,b) => sum+b.count,0);
  const terms = kind === 'terms';
  const walking = dialog?.walk ? rows.findIndex(row => row.id === dialog.selection![0].id) : -1;
  const toggle = (id: number) => setExpanded(current => current === id ? undefined : id);
  const notesOf = (i: Change) => terms ? i.warnings.filter(w => !w.includes('“') && !w.startsWith('AI ')) : i.warnings;
  const showNotes = !history || rows.some(i => notesOf(i).length || i.linked_terms != null);
  return <div className="std-page review-page">
    {error && <p className="std-error" role="alert">{error}</p>}
    {updates && <div className="std-note">다른 사람이 신청하거나 처리한 항목이 있습니다. <button className="text-button" onClick={reload}>선택 해제 후 새로 읽기</button></div>}
    <div className="catalog-tabs review-kinds">
      <div role="group" aria-label="사전 종류">{(history ? ['' as const, ...TABS] : TABS).map(k => {
        const waiting = batches.filter(b => b.kind === k).reduce((sum, b) => sum + b.count, 0);
        return <button key={k || 'all'} aria-pressed={kind === k} onClick={() => changeKind(k)}>
          {k ? kinds[k] + (history ? ' 이력' : ' 신청') : '전체'}{!history && <span>{waiting.toLocaleString()}</span>}</button>;
      })}</div>
    </div>
    <div className="review-filters">
      <label className="search-box"><Search size={15}/><input type="search" aria-label="변경 항목 검색" maxLength={200}
        value={query} placeholder={terms ? '컬럼, 테이블, 용어, 약어, 요청자' : '이름, 약어, 요청자, 사유'} onChange={e => {setQuery(e.target.value); setPage(0);}}/></label>
      {!history && <select className="ui-select" aria-label="신청 묶음" value={id ?? ''} onChange={e => {setId(Number(e.target.value) || undefined);setPage(0);}}>
        <option value="">전체 요청 · {total}건</option>
        {batches.filter(b => !kind || b.kind === kind).map(b => <option key={b.id} value={b.id}>#{b.id} {b.author} · {kinds[b.kind]} {b.count}건 {b.label}</option>)}
      </select>}
      <div className="review-types" role="group" aria-label="변경 종류">
        {(['','add','edit','delete','warning'] as const).map(a => <button key={a} aria-pressed={action === a}
          onClick={() => {setAction(a); setPage(0);}}>{a === '' ? '전체' : a === 'warning' ? '주의' : actions[a]}</button>)}
      </div>
      {list && (history || action || query || columnFilter) && <span>{list.total.toLocaleString()}건</span>}
      <span className="std-spacer"/>
      {!history && !group && batches.length > 1 && !filtered && <small className="std-blank">요청을 고르면 그 요청을 한 번에 처리할 수 있습니다.</small>}
      {group && !filtered && group.count > 1 &&
        <button className="button-primary" disabled={!list} onClick={() => setDialog({batch:group,selection:null})}>
          요청 #{group.id} 전체 {group.count.toLocaleString()}건 처리</button>}
      <button className="button-quiet" aria-label="새로고침" data-tip="새로고침" onClick={reload}><RefreshCw size={15}/></button>
    </div>
    {!history && <div className="review-ai-tools">
      <button className="button-secondary std-ai-action" disabled={!!unavailable || !!ai.progress || (!selected.length&&!oneBatch)} data-tip={unavailable || undefined}
        onClick={()=>review(selected.length?selection:rows.map(row=>row.id))}>
        <Sparkles size={15}/>{selected.length?'선택 '+selected.length+'건 AI 검토':oneBatch?'현재 페이지 '+rows.length+'건 AI 검토':'AI 검토'}</button>
      <ModelPicker models={models} choice={choice} change={setChoice} disabled={!!ai.progress}/>
      {models.configured && <span>{unavailable || (!oneBatch&&!selected.length?'같은 신청 묶음에서 항목을 선택하거나 개별 검토 창에서 실행하세요.':
        '승인본과 유사한 이름, 약어·정의 충돌, 도메인 불일치를 확인합니다.')}</span>}
      <Transfer title="AI 검토 중" value={ai.progress ? {stage: ai.progress, percent: ai.percent} : undefined} onStop={ai.stop} stopping={ai.stopping}/>
    </div>}
    {selectedBatch && <div className="review-selection">
      <span>요청 #{selectedBatch.id} · {selectedBatch.author}{!oneBatch && ' · 같은 요청끼리 선택 가능'}</span>
      <button className="text-button" onClick={() => setSelection([])}>선택 해제</button>
      <span className="std-spacer"/>
      <button className="button-primary" onClick={() => setDialog({batch:selectedBatch,selection:selected})}>선택 {selection.length}건 처리</button>
    </div>}

    <FilterSummary rules={rules} labels={terms ? REVIEW_LABELS : {...REVIEW_LABELS,name:'대상'}} show={reviewValue} change={next => filters.change(next)}/>
    {!list && !error && <LoadBar label="불러오는 중…"/>}
    {list && !rows.length && (!history && !total ? <div className="gov-empty"><Inbox size={24}/><h3>승인 대기 중인 요청이 없습니다</h3>
      <WorkspaceLink className="text-button" to={{page:'dictionary'}} onNavigate={onNavigate}>표준 사전 열기</WorkspaceLink></div> :
      <p className="std-none">{history && !query && !action && !columnFilter ? '아직 처리한 요청이 없습니다.' : '조건에 맞는 항목이 없습니다.'}</p>)}
    {(!!rows.length || !!columnFilter) && <div className="std-table-wrap review-scroll"><table className={'std-table review-table' + (terms ? ' term-table mapping-grid' : '')}>
      <thead><tr>{!history && <th>{oneBatch ? <input type="checkbox" aria-label="현재 페이지 모두 선택"
        checked={selection.length === rows.length} onChange={e => setSelection(e.target.checked ? rows.map(i => i.id) : [])}/> : '선택'}</th>}
        {terms ? <>
          {history && <th aria-label="상세"/>}
          <MappingHeaders filters={filters} review={<ColumnFilter column="action" label="변경" source={filters} show={value => actions[value as keyof typeof actions] ?? value}/>}
            changed={<th data-col="change">변경 내용<ColumnFilter column="content" label="변경 내용" source={filters} choices={false}/></th>}/>
          <th>영문명<ColumnFilter column="english" label="영문명" source={filters}/></th>
          <th data-col="compare">비교</th>
        </> : <>
        <th>변경<ColumnFilter column="action" label="변경" source={filters} show={value => actions[value as keyof typeof actions] ?? value}/></th>
        <th>대상<ColumnFilter column="name" label="대상" source={filters}/></th>
        <th>변경 내용 · 원천<ColumnFilter column="content" label="변경 내용" source={filters} choices={false}/></th></>}{showNotes && <th>확인 사항</th>}
        <th>요청자<ColumnFilter column="author" label="요청자" source={filters}/></th>
        <th>{history ? '처리 결과' : '처리'}{history && <ColumnFilter column="status" label="처리 결과" source={filters} text={false} show={value => value === 'approved' ? '승인' : value === 'rejected' ? '반려' : value}/>}</th></tr></thead>
      <tbody>{rows.map(i => {
        const batch = byId.get(i.batch);
        const entry = i.after ?? i.before;
        const sources = entry?.sources ?? [];
        const source = i.mapping ?? sources[0];
        const state = i.status ?? 'pending';
        const checked = selection.includes(i.id);
        const open = i.id === expanded;
        const disabled = !!selectedBatch && selectedBatch.id !== i.batch;
        const notes = notesOf(i);
        return <Fragment key={i.id}>
          <tr className={checked ? 'is-selected' : open ? 'is-expanded' : ''}>
            {!history && <td><input type="checkbox" aria-label={i.name + ' 선택'} checked={checked} disabled={disabled || !batch}
              onChange={e => setSelection(e.target.checked ? [...selection,i.id] : selection.filter(x => x !== i.id))}/></td>}
            {terms ? <>
            {history && <td><button className="button-quiet" aria-label={i.name+' 이력 상세'} aria-expanded={open} onClick={()=>toggle(i.id)}><ChevronDown size={14}/></button></td>}
            <td>{i.mapping?.line ?? '—'}</td>
            <td><MappingOrigin column={source?.column ?? ''} system={source?.system} table={source?.table}
              more={sources.length-1} expanded={open} onClick={()=>toggle(i.id)}/></td>
            <td><span className={'design-state is-'+state}>{states[state]}</span>
              <small className={'review-action is-'+i.action}>{actions[i.action]} · #{i.batch}</small></td>
            <td data-col="name"><button className="text-button gov-expand" aria-expanded={open} onClick={()=>toggle(i.id)}>
              <ChevronDown size={14}/>{i.name}</button>{entry?.id && <small className="review-id">{entry.id}</small>}
              {!history && <ReviewNote opinion={ai.items[i.id]}/>}</td>
            <td data-col="change"><div className="review-summary" data-tip={summary(i)}>{summary(i)}</div></td>
            <td data-col="definition"><Description text={entry?.description}/></td>
            <td data-col="abbr" title={entry?.abbr}>{entry?.abbr || '—'}</td>
            <td>{entry?.domain || '—'}</td>
            <td>{source?.system || '—'}</td><td>{source?.table || '—'}</td>
            <td>{entry?.words || '—'}</td>
            <td>{(() => { const basis = basisOf(i); return <span className={'term-basis' + (basis.inferred ? ' is-inferred' : '')}
              data-tip={basis.detail || undefined}>{i.mapping?.basis || basis.label}</span>; })()}</td>
            <td>{i.mapping?.datatype || '—'}</td><td>{i.mapping?.korean || '—'}</td>
            <td>{entry?.english || '—'}</td>
            <td data-col="compare" className="term-compare-cell"><CompareCell items={i.compare}/></td>
            </> : <>
            <td><span className={'review-action is-' + i.action}>{actions[i.action]}</span><small>{kinds[i.kind]}</small></td>
            <td><button className="text-button gov-expand" aria-expanded={open} onClick={() => setExpanded(open ? undefined : i.id)}>
              <ChevronDown size={14}/>{i.name}{i.kind === 'domains' && ' ' + (i.before ?? i.after)?.domain}</button>
              {entry?.id && <small className="review-id">{entry.id}</small>}</td>
            <td><div className="review-summary" data-tip="대상 이름을 눌러 전체 변경 내용 보기">{summary(i)}</div>
              {!!sources.length && <button className="text-button review-origins" aria-expanded={open} onClick={() => setExpanded(open ? undefined : i.id)}>
                원천 {sources.length.toLocaleString()}개 · <code>{sourcePathText(sources[0])}</code><ChevronDown size={13}/></button>}
              {!history && <ReviewNote opinion={ai.items[i.id]}/>}</td></>}
            {showNotes && <td>{!!notes.length && <span className="review-warning">{notes[0]}{notes.length > 1 && ' 외 ' + (notes.length - 1) + '건'}</span>}
              {i.linked_terms != null ? <span className="review-links">연결 용어 {i.linked_terms}건</span> : !notes.length && <span className="std-blank">—</span>}</td>}
            <td>{i.author} <small>#{i.batch} · {savedAt(i.submitted).slice(5)}</small>
              {history && /^요청 #\d+ 되돌리기$/.test(i.label ?? '') && <small className="review-undone">{i.label}</small>}</td>
            <td>{history ? <><b>{i.submitted_entry ? '수정 승인' : i.status === 'approved' ? '승인' : '반려'} · {i.reviewer}</b>
              <small className="review-when">{savedAt(i.decided)}</small>{i.note && <small>{i.note}</small>}
              {i.undone ? <small className="review-undone">요청 #{i.undone}에서 되돌림</small> :
                i.cascade ? <small data-tip={'단어·도메인 변경에 따라 함께 바뀐 항목입니다. 원래 변경(요청 #'+i.cascade+')을 되돌리면 같이 돌아갑니다.'}>요청 #{i.cascade}에 따라 변경</small> :
                i.status === 'approved' && <button className="text-button" aria-label={i.name + ' 되돌리기'} onClick={() => setUndoing(i)}><Undo2 size={14}/> 되돌리기</button>}</> :
              <button className="button-secondary" aria-label={i.name + ' 검토'} disabled={!batch}
                data-tip={terms && notes.length ? notes.join(' · ') : undefined}
                onClick={() => inspectRow(i)}>
                {terms && !!notes.length && <CircleAlert className="review-warning" size={14}/>}검토</button>}</td>
          </tr>
          {open && <tr><td className="review-detail" colSpan={terms ? 21 : history ? 6 : 7}><div className="review-context"><ChangeTable item={i}/><RequestMeta item={i}/></div></td></tr>}
        </Fragment>;
      })}</tbody>
    </table></div>}
    {list && list.total > PAGE && <div className="std-more">
      <button className="button-secondary" disabled={!page} onClick={() => setPage(page-1)}>이전</button>
      {page+1} / {Math.ceil(list.total/PAGE)} 페이지
      <button className="button-secondary" disabled={(page+1)*PAGE >= list.total} onClick={() => setPage(page+1)}>다음</button>
      {!history && '페이지를 옮기면 선택이 해제됩니다.'}</div>}
    {undoing && <UndoDialog item={undoing} close={() => setUndoing(undefined)}
      done={result => { own.current = true; setUndoing(undefined); setUpdates(false); toast(undoResult(result)); setRefresh(v => v+1); }}/>}
    {dialog && <ReviewDialog batch={dialog.batch} selection={dialog.selection} reviewer={reviewer} setReviewer={setReviewer}
      ai={{models,choice,change:setChoice,unavailable,queue:ai,run:review}} close={() => setDialog(undefined)} done={decided}
      walk={dialog.walk && list ? {at:page*PAGE+walking+1, total:list.total, first:walking<=0, last:walking<0 || walking>=rows.length-1,
        go:step => inspectRow(rows[walking+step])} : undefined}/>}
  </div>;
}
