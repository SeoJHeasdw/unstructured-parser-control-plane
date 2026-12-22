import { useUpdates } from './sync';
import { Fragment, useEffect, useMemo, useState } from 'react';
import { Check, Pencil, RotateCcw, Network, CircleAlert, ChevronDown, Inbox, RefreshCw, Search, Sparkles } from 'lucide-react';
import { Modal, toast } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import { workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import RelationExplorer from './RelationExplorer';
import type { Point } from './RelationExplorer';
import ImpactPreview from './ImpactPreview';
import { practice, savedAt, sourcePathText, send } from './api';
import { labels } from './EntryEditor';
import { actions, decide, getImpact, getBatches, getChanges, getChangeChoices, kinds } from './governance';
import ColumnFilter, { FilterSummary } from './ColumnFilter';
import { encodeRules } from './columnFilters';
import type { ColumnRules, FilterSource } from './columnFilters';
import type { Batch, Change, Corrections, Decision, Impact } from './governance';
import type { Kind } from './api';
import { inspect, useModels, useQueue, setupHint } from './ai';
import { Transfer } from './Transfer';
import { states } from './designs';
import { CompareCell, Description, MappingHeaders, MappingOrigin, mappingLabels } from './TermColumns';
import type { ModelChoice, ModelStatus, Opinion } from './ai';
import { ModelPicker } from './AgentPanel';
import './standards.css';
import './catalog.css';

const PAGE = 50;
const REVIEW_LABELS = {...mappingLabels, description:'용어 설명', english:'영문명', action: '변경', content: '변경 내용', author: '요청자', status: '처리 결과'};
const reviewValue = (column: string, value: string) => column === 'action' ? actions[value as keyof typeof actions] ?? value :
  column === 'status' ? value === 'approved' ? '승인' : value === 'rejected' ? '반려' : value : value;

const fieldLabel = (kind: Change['kind'], key: keyof typeof labels) =>
  kind === 'domains' && key === 'name' ? '도메인 그룹' : kind === 'domains' && key === 'domain' ? '표준 도메인' : labels[key];

function fieldValue(entry: Change['before'], key: keyof typeof labels) {
  if (key === 'sources') return entry?.sources?.map(sourcePathText).join(', ') || '';
  const value = entry?.[key];
  return Array.isArray(value) ? value.join(', ') : String(value ?? '');
}

function summary(item: Change) {
  const entry = item.after || item.before;
  if (item.action === 'edit') {
    const fields = (Object.keys(labels) as (keyof typeof labels)[]).filter(k => fieldValue(item.before,k) !== fieldValue(item.after,k));
    const key = fields[0];
    if (key === 'sources') return <>원천 {item.before?.sources?.length ?? 0}개 → {item.after?.sources?.length ?? 0}개</>;
    if (key) return <>
      {fieldLabel(item.kind, key)}{' '}
      <del>{fieldValue(item.before,key) || '미지정'}</del> → <ins>{fieldValue(item.after,key) || '비우기'}</ins>
      {fields.length > 1 && ' 외 ' + (fields.length-1) + '건'}
    </>;
  }
  if (item.kind === 'domains') return item.action === 'delete' && item.linked_terms ? '사용 중인 규격 · 대체 선택 필요' : entry?.domain;
  return [entry?.abbr, item.kind === 'terms' ? entry?.domain : entry?.english, entry?.classifier === 'Y' && '분류어'].filter(Boolean).join(' · ') || entry?.description || '세부 내용 확인';
}

function Delta({ item }: { item: Change }) {
  return <div className="gov-delta">{(Object.keys(labels) as (keyof typeof labels)[]).map(key => {
    const a = fieldValue(item.before,key), b = fieldValue(item.after,key);
    if (a === b) return null;
    if (key === 'sources') {
      const old = new Set(item.before?.sources?.map(sourcePathText)), next = new Set(item.after?.sources?.map(sourcePathText));
      const added = item.after?.sources?.filter(r => !old.has(sourcePathText(r))) ?? [];
      const removed = item.before?.sources?.filter(r => !next.has(sourcePathText(r))) ?? [];
      return <div key={key}>{!!added.length && <><small>추가</small><OriginList rows={added}/></>}
        {!!removed.length && <><small>제외</small><OriginList rows={removed}/></>}</div>;
    }
    return <div key={key}><small>{fieldLabel(item.kind, key)}</small>
      {item.before && <del>{a || '비어 있음'}</del>}{item.before && item.after && <span> → </span>}
      {item.after && <ins>{b || '비우기'}</ins>}</div>;
  })}{item.warnings.map(text => <span key={text} className="std-code is-warn">{text}</span>)}</div>;
}

type EditField = keyof typeof labels;
const editableFields: Record<Kind, EditField[]> = {
  terms: ['name','words','english','abbr','domain','description','note'],
  words: ['name','classifier','english','abbr','synonyms','similar','forbidden','description','note'],
  domains: ['name','domain','format','type','length','note'],
};

function CorrectionFields({item, patch, update, busy}: {
  item:Change; patch:Record<string,string>; update:(values:Record<string,string>)=>void; busy:boolean;
}) {
  return <fieldset className="wide gov-form review-editor" disabled={busy}>
    <legend>{item.name} · 직접 수정</legend>
    {editableFields[item.kind].map(field => {
      const original = fieldValue(item.after, field);
      const value = patch[field] ?? original;
      const change = (text:string) => {
        const next = {...patch, [field]:text};
        if (text === original) delete next[field];
        update(next);
      };
      const multiline = field === 'description' || field === 'note';
      return <label key={field} className={multiline ? 'wide' : ''}>
        <span>{item.kind === 'terms' && field === 'name' ? '용어명' :
          item.kind === 'terms' && field === 'description' ? '용어 설명' : fieldLabel(item.kind,field)}</span>
        {field === 'classifier' ? <select className="ui-select" value={value} onChange={e=>change(e.target.value)}>
          <option value="">미지정</option><option>Y</option><option>N</option></select> :
          multiline ? <textarea rows={2} value={value} onChange={e=>change(e.target.value)}/> :
          <input required={field==='name'} value={value} onChange={e=>change(e.target.value)}
            placeholder={field==='words'?'예) 지점+ID':undefined}/>}
      </label>;
    })}
  </fieldset>;
}

function ReviewNote({opinion}: {opinion?: Opinion | string}) {
  if (!opinion) return null;
  if (typeof opinion === 'string') return <p className="std-error">{opinion}</p>;
  const match = opinion.comparison;
  return <div className={'gov-ai-note' + (opinion.attention ? ' is-warning' : '')}>
    <strong>AI 검토{opinion.attention && ' · 확인 필요'}</strong> {opinion.note}
    {match && <small>사전 대조 · {[match.name, match.abbr, match.domain, match.description].filter(Boolean).join(' · ')}</small>}
  </div>;
}

type ReviewAI = {
  models: ModelStatus; choice: ModelChoice; change: (choice:ModelChoice)=>void; unavailable: string;
  queue: ReturnType<typeof useQueue<Opinion>>; run: (ids:number[])=>Promise<void>;
};

function ReviewDialog({ batch, selection, close, done, ai }: {
  ai:ReviewAI;
  batch: Batch; selection: Change[] | null; close: () => void; done: (message: string) => void;
}) {
  const [trace,setTrace] = useState<Point>();
  const [reviewer, setReviewer] = useState(practice ? '실습 검토자' : '');
  const [key, setKey] = useState(practice ? 'practice' : '');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [whole,setWhole]=useState<{id:number;name:string}[]>([]);
  const [running,setRunning]=useState(false);
  const [opinionPage,setOpinionPage]=useState(0);
  async function inspectBatch(){
    if (running || ai.queue.progress) return;
    setError('');setRunning(true);
    try {
      const items=selection ?? await send<{id:number;name:string}[]>('/api/standards/batches/'+batch.id+'/pending');
      if (!items.length || (!selection && items.length!==batch.count)) {
        setError('대기 목록이 바뀌었습니다. 새로고침 후 검토하세요.');return;
      }
      if (!selection) {setWhole(items);setOpinionPage(0);}
      await ai.run(items.map(i=>i.id));
    } catch(e) {setError((e as Error).message);}
    finally {setRunning(false);}
  }
  const count = selection?.length ?? batch.count;
  const deletes = selection?.filter(i => i.action === 'delete').length ?? batch.deletions;
  const warnings = selection?.filter(i => i.warnings.length).length ?? batch.warnings;
  const [impact,setImpact] = useState<Impact>();
  const [blocked,setBlocked] = useState('');
  const [replacements,setReplacements] = useState<Record<number,string>>({});
  const [editing,setEditing] = useState<number>();
  const [corrections,setCorrections] = useState<Corrections>({});
  const editor = selection?.find(i=>i.id===editing);
  const changed = Object.keys(corrections).length;
  function revise(id:number, values:Record<string,string>) {
    const next = {...corrections};
    if (Object.keys(values).length) next[id]=values;
    else delete next[id];
    setImpact(undefined);
    setBlocked('');
    setError('');
    setCorrections(next);
  }
  const ids = selection?.map(i => i.id);
  const target = {batch:batch.id,...(ids ? {ids} : {all_pending:count}), ...(changed ? {corrections} : {})};
  const keyOfSelection = JSON.stringify(target);
  useEffect(() => {
    let live = true;
    setImpact(undefined);setBlocked('');setReplacements({});
    const timer = window.setTimeout(() => {
      getImpact(JSON.parse(keyOfSelection)).then(result => {
        if (!live) return;
        if (changed && Object.keys(result.corrected ?? {}).length !== changed) {
          setBlocked('서버에서 수정안을 확인하지 못했습니다. 서버 버전을 확인하세요.');
        } else setImpact(result);
      },e => {if(live) setBlocked(e.message);});
    },changed ? 300 : 0);
    return () => {live = false;window.clearTimeout(timer);};
  },[keyOfSelection,changed]);
  const missing = impact?.terms.filter(row => row.group && !replacements[row.before.line]).length ?? 0;
  const disabled = busy || !key.trim() || !reviewer.trim();
  async function submit(decision: Decision['decision']) {
    setBusy(true); setError('');
    try {
      await decide(key, {...target, reviewer, decision, note, impact:impact?.version, replacements});
      done('요청 #' + batch.id + ' · ' + count.toLocaleString() + '건을 ' + (decision === 'approved' ? changed ? '승인했습니다. 직접 수정 '+changed+'건' : '승인했습니다.' : '반려했습니다.'));
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  if (trace) return <RelationExplorer start={trace} close={() => setTrace(undefined)}/>;
  return <Modal open size="lg" submitOnEnter={!editor && !changed} title={selection?.length === 1 ? selection[0].name + ' · ' + actions[selection[0].action] + ' 검토' : (selection ? '선택한 ' : '묶음 전체 ') + count.toLocaleString() + '건 처리'}
    subtitle={'요청 #' + batch.id + ' · ' + kinds[batch.kind] + ' · ' + batch.author + ' 요청' + (batch.label ? ' · ' + batch.label : '')}
    onClose={() => !busy && close()} footer={<div className="std-dialog-foot">
      <span role="status" className="std-dialog-status">{busy ? '처리 중…' : missing ? '대체 규격 '+missing+'건 선택 필요' :
        changed ? '직접 수정 '+changed+'건 · 신청 원안은 이력에 남습니다.' : disabled ? '관리자 정보를 입력하세요.' : !note.trim() ? '반려하려면 검토 의견을 입력하세요.' : '검토 의견을 이력에 남깁니다.'}</span>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button><span className="std-spacer"/>
      <button className="button-secondary" disabled={disabled || !!changed || !note.trim()} onClick={() => submit('rejected')}>반려</button>
      <button className="button-primary" disabled={disabled || !impact || !!missing} onClick={() => submit('approved')}><Check size={16}/>{changed ? '수정 후 승인' : '승인하고 반영'}</button>
    </div>}>
    <div className="gov-form">
      <div className="wide review-ai-tools">
        <button className="button-secondary std-ai-action" disabled={!!changed || !!ai.unavailable || busy || !!ai.queue.progress || running} onClick={inspectBatch}>
          <Sparkles size={15}/>{count===1?'AI 검토':count.toLocaleString()+'건 AI 검토'}</button>
        <ModelPicker models={ai.models} choice={ai.choice} change={ai.change} disabled={busy || running || !!ai.queue.progress}/>
        <span>{changed ? 'AI 검토는 신청 원안 기준입니다. 반려하려면 수정 내용을 되돌리세요.' : ai.unavailable || '승인본과 비교해 유사 용어, 약어·정의 충돌, 도메인을 확인합니다.'}</span>
        <Transfer title="AI 검토 중" value={ai.queue.progress ? {stage: ai.queue.progress, percent: ai.queue.percent} : undefined}
          onStop={ai.queue.stop} stopping={ai.queue.stopping}/>
      </div>
      {!!whole.length && <div className="wide review-diffs">
        {whole.slice(opinionPage*20,opinionPage*20+20).map(item=><div key={item.id}><b>{item.name}</b>
          {ai.queue.items[item.id]?<ReviewNote opinion={ai.queue.items[item.id]}/>:<small> · 미검토</small>}</div>)}
        {whole.length>20 && <div className="gov-bar">
          <button className="text-button" disabled={!opinionPage} onClick={()=>setOpinionPage(opinionPage-1)}>이전 의견</button>
          {opinionPage+1} / {Math.ceil(whole.length/20)}
          <button className="text-button" disabled={(opinionPage+1)*20>=whole.length} onClick={()=>setOpinionPage(opinionPage+1)}>다음 의견</button>
        </div>}
      </div>}
      {!!deletes && <p className="wide std-note is-warn"><CircleAlert size={16}/> 승인하면 사전에서 {deletes}건이 삭제됩니다. 아래에서 연결된 용어와 대체 규격을 확인하세요.</p>}
      {selection ? <div className="wide review-diffs">
        {selection.map(item => <div key={item.id}>
          <div className="review-edit-tools">
            {selection.length > 1 && <strong>{item.name} · {actions[item.action]}</strong>}
            {item.after && item.after.deleted !== 'Y' && (item.action==='add' || item.action==='edit') &&
              <button className="text-button" disabled={busy} aria-expanded={editing===item.id}
                aria-label={selection.length>1 ? item.name+' 직접 수정' : undefined}
                onClick={()=>setEditing(editing===item.id ? undefined : item.id)}>
                <Pencil size={14}/>{editing===item.id?'편집 접기':'직접 수정'}</button>}
            {corrections[item.id] && <button className="text-button" disabled={busy} onClick={()=>revise(item.id,{})}>
              <RotateCcw size={14}/>수정 되돌리기</button>}
          </div>
          {item.action === 'edit' && !!item.after?.sources?.length && <OriginList rows={item.after.sources}/>}
          {item.before && impact?.versions?.[item.kind] && <button className="rel-launch" onClick={() =>
            setTrace({kind:item.kind,line:item.before!.line,version:impact.versions?.[item.kind]})}><Network size={15}/>{item.kind === 'terms' ? '승인본 사용처·근거' : '승인본 사용 용어'}</button>}
          <Delta item={item}/>
          <ReviewNote opinion={ai.queue.items[item.id]}/>
          {impact?.corrected?.[item.id] && <div className="review-corrected">
            <strong>신청 원안 → 승인 예정</strong>
            <Delta item={{...item,before:item.after,...impact.corrected[item.id]}}/>
          </div>}
        </div>)}
      </div> : <p className={'wide std-note' + (deletes || warnings ? ' is-warn' : '')}>
        다른 페이지를 포함해 이 요청 전체를 처리합니다. 삭제 {deletes}건 · 주의 {warnings}건</p>}
      {editor && <CorrectionFields item={editor} patch={corrections[editor.id] ?? {}} busy={busy}
        update={values=>revise(editor.id,values)}/>}
      {blocked ? <p className="std-error wide" role="alert">{blocked}</p> : !impact ? <p className="wide">연결된 용어 확인 중…</p> :
        <ImpactPreview impact={impact} explore={line => setTrace({kind:'terms',line,version:impact.versions?.terms})} selected={replacements} change={setReplacements}/>}
      {!!missing && <p className="wide std-note is-warn">대체 규격을 선택하지 않은 용어가 {missing}건 있습니다.</p>}
      <label><span>관리자 이름</span><input required placeholder="검토 이력에 남을 이름" value={reviewer} maxLength={40} onChange={e => setReviewer(e.target.value)}/></label>
      {practice ? <p>실습 사전에만 반영됩니다.</p> : <label><span>관리자 키</span><input required type="password" autoComplete="off"
        placeholder="사전 PC의 .admin-key 또는 지정한 키" value={key} onChange={e => setKey(e.target.value)}/></label>}
      <label className="wide"><span>검토 의견 · 반려 시 필수<em className="gov-required"> *</em></span><textarea placeholder="반려 시 수정할 항목과 판단 근거를 적어 주세요." rows={3} maxLength={500} value={note} onChange={e => setNote(e.target.value)}/></label>
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </div>
  </Modal>;
}

function OriginList({rows}: {rows: NonNullable<NonNullable<Change['after']>['sources']>}) {
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const shown = rows.filter(r => sourcePathText(r).toLowerCase().includes(query.toLowerCase()));
  return <section className="request-origins">
    <strong>원천 {rows.length.toLocaleString()}개</strong>
    {rows.length > 5 && <input type="search" aria-label="원천 검색" placeholder="시스템, 테이블, 컬럼" value={query}
      onChange={e => {setQuery(e.target.value);setPage(0);}}/>}
    <div><table><thead><tr><th>시스템</th><th>테이블</th><th>컬럼</th></tr></thead>
      <tbody>{shown.slice(page*50,page*50+50).map(row => <tr key={sourcePathText(row)}>
        <td>{row.system || '미지정'}</td><td>{row.table}</td><td>{row.column}</td></tr>)}</tbody></table></div>
    {!shown.length && <p>일치하는 원천이 없습니다.</p>}
    {shown.length > 50 && <><button disabled={!page} onClick={() => setPage(page-1)}>이전</button>
      {page+1} / {Math.ceil(shown.length/50)} <button disabled={page*50+50 >= shown.length} onClick={() => setPage(page+1)}>다음</button></>}
  </section>;
}

function RequestDetails({item}: {item: Change}) {
  const entry = item.after ?? item.before;
  return <div className="review-context">
    <div><strong>요청 #{item.batch} · {item.author}</strong>
      <p>{item.label || '신청 사유 없음'}</p><small>{savedAt(item.submitted)}</small>
      {item.action === 'edit' && !!entry?.sources?.length && <OriginList rows={entry.sources}/>}
      {item.action === 'edit' && entry?.description && item.before?.description === entry.description && <p>{entry.description}</p>}
      {item.note && <p>{item.reviewer} · {item.note}</p>}
      {item.fingerprint && <small>판 {item.fingerprint}</small>}
    </div>
    <div>
      {item.submitted_entry && <><strong>신청 원안</strong>
        <Delta item={{...item,after:item.submitted_entry,warnings:item.submitted_warnings ?? []}}/>
        <strong>관리자 수정 · 승인 결과</strong></>}
      <Delta item={item.submitted_entry ? {...item,before:item.submitted_entry} : item}/>
    </div>
  </div>;
}

const TABS: Kind[] = ['terms', 'words', 'domains'];

/** 용어 신청의 근거: 용어 등록 신청에서 고른 AI 추천(원문 인용)·비표준 추천, 아니면 사전·직접 입력. */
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
  const [dialog, setDialog] = useState<{batch:Batch; selection: Change[] | null}>();
  const models = useModels(!history, refresh);
  const [choice, setChoice] = useState<ModelChoice>({});
  const connection = choice.connection || models.connections?.[0]?.key;
  const unavailable = !models.configured ? setupHint : choice.connection && !models.connections?.some(c => c.key === choice.connection)
    ? '연결이 해제되었습니다. 생성 모델을 다시 선택하세요.' : '';
  const ai = useQueue<Opinion>(JSON.stringify([id,page,query,action,refresh,history,kind,columnFilter,connection,choice.effort]));
  useUpdates(true, 'requests', () => {
    if (selection.length || dialog || expanded || ai.progress || Object.keys(ai.items).length) setUpdates(true);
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
    // eslint-disable-next-line react-hooks/exhaustive-deps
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
    {!list && !error && <span className="std-blank" role="status">불러오는 중…</span>}
    {list && !rows.length && (!history && !total ? <div className="gov-empty"><Inbox size={24}/><h3>승인 대기 중인 요청이 없습니다</h3>
      <WorkspaceLink className="text-button" to={{page:'dictionary'}} onNavigate={onNavigate}>표준 사전 열기</WorkspaceLink></div> :
      <p className="std-none">{history && !query && !action && !columnFilter ? '아직 처리한 요청이 없습니다.' : '조건에 맞는 항목이 없습니다.'}</p>)}
    {(!!rows.length || !!columnFilter) && <div className="std-table-wrap review-scroll"><table className={'std-table review-table' + (terms ? ' term-table mapping-grid' : '')}>
      <thead><tr>{!history && <th>{oneBatch ? <input type="checkbox" aria-label="현재 페이지 모두 선택"
        checked={selection.length === rows.length} onChange={e => setSelection(e.target.checked ? rows.map(i => i.id) : [])}/> : '선택'}</th>}
        {terms ? <>
          {history && <th aria-label="상세"/>}
          <MappingHeaders filters={filters} review={<ColumnFilter column="action" label="변경" source={filters} show={value => actions[value as keyof typeof actions] ?? value}/>}/>
          <th>영문명<ColumnFilter column="english" label="영문명" source={filters}/></th>
          <th>비교</th>
          <th>변경 내용<ColumnFilter column="content" label="변경 내용" source={filters} choices={false}/></th>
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
            <td><button className="text-button gov-expand" aria-expanded={open} onClick={()=>toggle(i.id)}>
              <ChevronDown size={14}/>{i.name}</button>{entry?.id && <small className="review-id">{entry.id}</small>}
              {!history && <ReviewNote opinion={ai.items[i.id]}/>}</td>
            <td><Description text={entry?.description}/></td>
            <td title={entry?.abbr}>{entry?.abbr || '—'}</td>
            <td>{entry?.domain || '—'}</td>
            <td>{source?.system || '—'}</td><td>{source?.table || '—'}</td>
            <td>{entry?.words || '—'}</td>
            <td>{(() => { const basis = basisOf(i); return <span className={'term-basis' + (basis.inferred ? ' is-inferred' : '')}
              data-tip={basis.detail || undefined}>{i.mapping?.basis || basis.label}</span>; })()}</td>
            <td>{i.mapping?.datatype || '—'}</td><td>{i.mapping?.schema || '—'}</td><td>{i.mapping?.korean || '—'}</td>
            <td>{entry?.english || '—'}</td>
            <td className="term-compare-cell"><CompareCell items={i.compare}/></td>
            <td><div className="review-summary">{summary(i)}</div></td>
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
            <td>{i.author} <small>#{i.batch} · {savedAt(i.submitted).slice(5)}</small></td>
            <td>{history ? <><b>{i.submitted_entry ? '수정 승인' : i.status === 'approved' ? '승인' : '반려'} · {i.reviewer}</b>
              <small>{savedAt(i.decided)}</small>{i.note && <small>{i.note}</small>}</> :
              <button className="button-secondary" aria-label={i.name + ' 검토'} disabled={!batch}
                data-tip={terms && notes.length ? notes.join(' · ') : undefined}
                onClick={() => batch && setDialog({batch,selection:[i]})}>
                {terms && !!notes.length && <CircleAlert className="review-warning" size={14}/>}검토</button>}</td>
          </tr>
          {open && <tr><td className="review-detail" colSpan={terms ? 21 : history ? 6 : 7}><RequestDetails item={i}/></td></tr>}
        </Fragment>;
      })}</tbody>
    </table></div>}
    {list && list.total > PAGE && <div className="std-more">
      <button className="button-secondary" disabled={!page} onClick={() => setPage(page-1)}>이전</button>
      {page+1} / {Math.ceil(list.total/PAGE)} 페이지
      <button className="button-secondary" disabled={(page+1)*PAGE >= list.total} onClick={() => setPage(page+1)}>다음</button>
      {!history && '페이지를 옮기면 선택이 해제됩니다.'}</div>}
    {dialog && <ReviewDialog {...dialog} ai={{models,choice,change:setChoice,unavailable,queue:ai,run:review}} close={() => setDialog(undefined)} done={msg => {toast(msg,{action:{label:'변경 이력 보기',href:workspaceHref({page:'changes'}),run:() => onNavigate({page:'changes'})}});setDialog(undefined);reload();}}/>}
  </div>;
}
