import { useEffect, useRef, useState } from 'react';
import { Check, ChevronLeft, ChevronRight, CircleAlert, Network, Pencil, RotateCcw, Sparkles } from 'lucide-react';
import { Modal } from '../ui';
import RelationExplorer from './RelationExplorer';
import type { Point } from './RelationExplorer';
import ImpactPreview from './ImpactPreview';
import { ModelPicker } from './AgentPanel';
import { Transfer } from './Transfer';
import { practice, send } from './api';
import type { Kind } from './api';
import type { ModelChoice, ModelStatus, Opinion, useQueue } from './ai';
import { ChangeTable, RequestMeta, ReviewNote, fieldLabel, fieldValue, summary } from './ChangeTable';
import { actions, decide, getImpact, kinds } from './governance';
import type { Batch, Change, Corrections, Decision, Impact } from './governance';
import type { labels } from './EntryEditor';

const EDITABLE: Record<Kind, (keyof typeof labels)[]> = {
  terms: ['name','words','english','abbr','domain','description','note'],
  words: ['name','classifier','english','abbr','synonyms','similar','forbidden','description','note'],
  domains: ['name','domain','format','type','length','note'],
};

function CorrectionFields({item, patch, update, busy}: {
  item:Change; patch:Record<string,string>; update:(values:Record<string,string>)=>void; busy:boolean;
}) {
  return <fieldset className="gov-form review-editor" disabled={busy}>
    <legend>{item.name} · 직접 수정</legend>
    {EDITABLE[item.kind].map(field => {
      const original = fieldValue(item.after, field);
      const value = patch[field] ?? original;
      const change = (text:string) => {
        const next = {...patch, [field]:text};
        if (text === original) delete next[field];
        update(next);
      };
      const multiline = field === 'description' || field === 'note';
      return <label key={field} className={multiline ? 'wide' : ''}>
        <span>{fieldLabel(item.kind,field)}</span>
        {field === 'classifier' ? <select className="ui-select" value={value} onChange={e=>change(e.target.value)}>
          <option value="">미지정</option><option>Y</option><option>N</option></select> :
          multiline ? <textarea rows={2} value={value} onChange={e=>change(e.target.value)}/> :
          <input required={field==='name'} value={value} onChange={e=>change(e.target.value)}
            placeholder={field==='words'?'예) 지점+ID':undefined}/>}
      </label>;
    })}
  </fieldset>;
}

export type ReviewAI = {
  models: ModelStatus; choice: ModelChoice; change: (choice:ModelChoice)=>void; unavailable: string;
  queue: ReturnType<typeof useQueue<Opinion>>; run: (ids:number[])=>Promise<void>;
};

/** 목록을 이어서 검토할 때의 자리. go는 이웃한 항목으로 옮긴다. */
export type Walk = {at: number; total: number; go: (step: number) => void; first: boolean; last: boolean};

type Props = {
  ai: ReviewAI; batch: Batch; selection: Change[] | null; walk?: Walk;
  reviewer: string; setReviewer: (name: string) => void;
  close: () => void; done: (message: string) => Promise<void> | void;
};

/** 왼쪽에서 바뀌는 값과 영향을 읽고 오른쪽에서 결정한다. 이어서 검토할 때는 창과 관리자 정보를 유지한다. */
export default function ReviewDialog({ batch, selection, walk, close, done, ai, reviewer, setReviewer }: Props) {
  const [trace,setTrace] = useState<Point>();
  const [key, setKey] = useState(practice ? 'practice' : '');
  const [notes, setNotes] = useState<Record<number,string>>({});
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [whole,setWhole] = useState<{id:number;name:string}[]>([]);
  const [running,setRunning] = useState(false);
  const [opinionPage,setOpinionPage] = useState(0);
  const [loaded,setLoaded] = useState<{scope:string; impact?:Impact; blocked?:string}>();
  const [replacements,setReplacements] = useState<Record<number,string>>({});
  const [editing,setEditing] = useState<number>();
  const [corrections,setCorrections] = useState<Corrections>({});
  const single = selection?.length === 1 ? selection[0] : undefined;
  const slot = single?.id ?? 0;
  const note = notes[slot] ?? '';
  const count = selection?.length ?? batch.count;
  const deletes = selection?.filter(i => i.action === 'delete').length ?? batch.deletions;
  const warnings = selection?.filter(i => i.warnings.length).length ?? batch.warnings;
  const ids = selection?.map(i => i.id);
  const applied = Object.fromEntries(Object.entries(corrections).filter(([id]) => ids?.includes(Number(id))));
  const changed = Object.keys(applied).length;
  const target = {batch:batch.id,...(ids ? {ids} : {all_pending:count}), ...(changed ? {corrections:applied} : {})};
  const scope = JSON.stringify(target);
  const {impact, blocked} = loaded?.scope === scope ? loaded : {impact:undefined, blocked:undefined};
  const missing = impact?.terms.filter(row => row.group && !replacements[row.before.line]).length ?? 0;
  const disabled = busy || !key.trim() || !reviewer.trim();

  const nameRef = useRef<HTMLInputElement>(null), mainRef = useRef<HTMLDivElement>(null), seen = useRef(slot);
  useEffect(() => {
    if (seen.current === slot) return;
    seen.current = slot;
    setError('');
    if (mainRef.current) { mainRef.current.scrollTop = 0; mainRef.current.focus({preventScroll:true}); }
  },[slot]);
  useEffect(() => {
    let live = true;
    setReplacements({});
    const timer = window.setTimeout(() => {
      getImpact(JSON.parse(scope)).then(result => {
        if (!live) return;
        const kept = !changed || Object.keys(result.corrected ?? {}).length === changed;
        setLoaded(kept ? {scope, impact:result} : {scope, blocked:'서버에서 수정안을 확인하지 못했습니다. 서버 버전을 확인하세요.'});
      },e => {if(live) setLoaded({scope, blocked:e.message});});
    },changed ? 300 : 0);
    return () => {live = false;window.clearTimeout(timer);};
  },[scope,changed]);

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
  function revise(id:number, values:Record<string,string>) {
    const next = {...corrections};
    if (Object.keys(values).length) next[id]=values;
    else delete next[id];
    setError('');
    setCorrections(next);
  }
  async function submit(decision: Decision['decision']) {
    setBusy(true); setError('');
    try {
      await decide(key, {...target, reviewer, decision, note, impact:impact?.version, replacements});
      await done((single ? single.name + ' 1' : '요청 #' + batch.id + ' · ' + count.toLocaleString()) + '건을 ' +
        (decision === 'approved' ? changed ? '승인했습니다. 직접 수정 '+changed+'건' : '승인했습니다.' : '반려했습니다.'));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  const act = useRef<(event:KeyboardEvent)=>void>(() => {});
  act.current = event => {
    if (busy || trace || event.isComposing || !event.altKey || event.ctrlKey || event.metaKey) return;
    const step = {ArrowLeft:-1, ArrowRight:1}[event.key];
    if (walk && step && !(step < 0 ? walk.first : walk.last)) { event.preventDefault(); walk.go(step); }
    else if (event.key === 'Enter' && !disabled && impact && !missing) { event.preventDefault(); void submit('approved'); }
  };
  useEffect(() => {
    const press = (event:KeyboardEvent) => act.current(event);
    document.addEventListener('keydown', press);
    return () => document.removeEventListener('keydown', press);
  }, []);
  if (trace) return <RelationExplorer start={trace} close={() => setTrace(undefined)}/>;

  const tools = (item: Change) => <>
    {item.before && impact?.versions?.[item.kind] && <button className="rel-launch" onClick={() =>
      setTrace({kind:item.kind,line:item.before!.line,version:impact.versions?.[item.kind]})}><Network size={15}/>{item.kind === 'terms' ? '승인본 사용처·근거' : '승인본 사용 용어'}</button>}
    {corrections[item.id] && <button className="text-button" disabled={busy} onClick={()=>revise(item.id,{})}>
      <RotateCcw size={14}/>수정 되돌리기</button>}
    {item.after && item.after.deleted !== 'Y' && (item.action==='add' || item.action==='edit') &&
      <button className="text-button" disabled={busy} aria-expanded={editing===item.id}
        aria-label={single ? undefined : item.name+' 직접 수정'} onClick={()=>setEditing(editing===item.id ? undefined : item.id)}>
        <Pencil size={14}/>{editing===item.id?'편집 접기':'직접 수정'}</button>}
  </>;
  const body = (item: Change) => <>
    <ChangeTable item={item} corrected={corrections[item.id] && impact?.corrected?.[item.id]}/>
    {editing === item.id && <CorrectionFields item={item} patch={corrections[item.id] ?? {}} busy={busy} update={values=>revise(item.id,values)}/>}
  </>;

  return <Modal open size="lg" initialFocus={nameRef} submitOnEnter={!changed && editing === undefined && !note.trim()}
    title={single ? single.name + ' · ' + actions[single.action] + ' 검토' : (selection ? '선택한 ' : '묶음 전체 ') + count.toLocaleString() + '건 처리'}
    subtitle={single ? undefined : '요청 #' + batch.id + ' · ' + kinds[batch.kind] + ' · ' + batch.author + ' 요청' + (batch.label ? ' · ' + batch.label : '')}
    extra={walk && walk.total > 1 && <div className="review-walk" role="group" aria-label="검토 항목 이동">
      <button className="button-quiet" aria-label="이전 항목" data-tip="이전 항목 (Alt+←)" disabled={busy || walk.first} onClick={() => walk.go(-1)}><ChevronLeft size={16}/></button>
      <span aria-live="polite">{walk.at.toLocaleString()} / {walk.total.toLocaleString()}</span>
      <button className="button-quiet" aria-label="다음 항목" data-tip="다음 항목 (Alt+→)" disabled={busy || walk.last} onClick={() => walk.go(1)}><ChevronRight size={16}/></button>
    </div>}
    onClose={() => !busy && close()} footer={<div className="std-dialog-foot">
      <span role="status" className="std-dialog-status">{busy ? '처리 중…' : missing ? '대체 규격 '+missing+'건을 선택하세요.' :
        disabled ? '관리자 이름과 키를 입력하면 처리할 수 있습니다.' : changed ? '직접 수정 '+changed+'건 · 신청 원안은 이력에 남습니다.' :
        !note.trim() ? '반려하려면 검토 의견을 입력하세요.' : walk && walk.total > 1 ? '처리하면 다음 항목으로 넘어갑니다.' : '검토 의견을 이력에 남깁니다.'}</span>
      <button className="button-quiet" disabled={busy} onClick={close}>{walk && walk.total > 1 ? '검토 마치기' : '취소'}</button>
      <button className="button-secondary" disabled={disabled || !!changed || !note.trim()} onClick={() => submit('rejected')}>반려</button>
      <button className="button-primary" data-tip={walk && walk.total > 1 ? '승인하고 다음 항목으로 (Alt+Enter)' : undefined} disabled={disabled || !impact || !!missing} onClick={() => submit('approved')}><Check size={16}/>{changed ? '수정 후 승인' : '승인하고 반영'}</button>
    </div>}>
    <div className="review-dialog">
      <div className="review-main" ref={mainRef} tabIndex={-1}>
        {!!deletes && <p className="std-note is-warn"><CircleAlert size={16}/> 승인하면 사전에서 {deletes}건이 삭제됩니다. 아래에서 연결된 용어와 대체 규격을 확인하세요.</p>}
        {single ? <section key={single.id}>
          <header><h3>바뀌는 값</h3>{tools(single)}</header>{body(single)}
        </section> : selection ? <section>
          <header><h3>선택한 항목</h3></header>
          {selection.map(item => <details key={item.id} className="review-item" open={selection.length <= 3 || editing === item.id}>
            <summary><b>{item.name}</b><span className={'review-action is-'+item.action}>{actions[item.action]}</span><span className="review-summary">{summary(item)}</span></summary>
            <div className="review-item-tools">{tools(item)}</div>{body(item)}<ReviewNote opinion={ai.queue.items[item.id]}/>
          </details>)}
        </section> : <p className={'std-note' + (deletes || warnings ? ' is-warn' : '')}>
          다른 페이지를 포함해 이 요청 전체를 처리합니다. 삭제 {deletes}건 · 주의 {warnings}건</p>}
        <section>
          <div className="review-ai-tools">
            <button className="button-secondary std-ai-action" disabled={!!changed || !!ai.unavailable || busy || !!ai.queue.progress || running} onClick={inspectBatch}>
              <Sparkles size={15}/>{count===1?'AI 검토':count.toLocaleString()+'건 AI 검토'}</button>
            <ModelPicker models={ai.models} choice={ai.choice} change={ai.change} disabled={busy || running || !!ai.queue.progress}/>
            <span>{changed ? 'AI 검토는 신청 원안 기준입니다. 반려하려면 수정 내용을 되돌리세요.' : ai.unavailable || '승인본과 비교해 유사 용어, 약어·정의 충돌, 도메인을 확인합니다.'}</span>
            <Transfer title="AI 검토 중" value={ai.queue.progress ? {stage: ai.queue.progress, percent: ai.queue.percent} : undefined}
              onStop={ai.queue.stop} stopping={ai.queue.stopping}/>
          </div>
          {single && <ReviewNote opinion={ai.queue.items[single.id]}/>}
          {!!whole.length && <div className="review-opinions">
            {whole.slice(opinionPage*20,opinionPage*20+20).map(item=><div key={item.id}><b>{item.name}</b>
              {ai.queue.items[item.id]?<ReviewNote opinion={ai.queue.items[item.id]}/>:<small> · 미검토</small>}</div>)}
            {whole.length>20 && <div className="gov-bar">
              <button className="text-button" disabled={!opinionPage} onClick={()=>setOpinionPage(opinionPage-1)}>이전 의견</button>
              {opinionPage+1} / {Math.ceil(whole.length/20)}
              <button className="text-button" disabled={(opinionPage+1)*20>=whole.length} onClick={()=>setOpinionPage(opinionPage+1)}>다음 의견</button>
            </div>}
          </div>}
        </section>
        {blocked ? <p className="std-error" role="alert">{blocked}</p> : !impact ? <p className="std-blank" role="status">연결된 용어 확인 중…</p> :
          <ImpactPreview impact={impact} explore={line => setTrace({kind:'terms',line,version:impact.versions?.terms})} selected={replacements} change={setReplacements}/>}
      </div>
      <aside className="review-decide gov-form" aria-label="승인 결정">
        {single && <RequestMeta item={single}/>}
        <label><span>관리자 이름</span><input ref={nameRef} required placeholder="검토 이력에 남을 이름" value={reviewer} maxLength={40} onChange={e => setReviewer(e.target.value)}/></label>
        {practice ? <p>실습 사전에만 반영됩니다.</p> : <label><span>관리자 키</span><input required type="password" autoComplete="off"
          placeholder="사전 PC의 .admin-key" value={key} onChange={e => setKey(e.target.value)}/></label>}
        <label><span>검토 의견 · 반려 시 필수</span><textarea onKeyDown={event => { if (event.key==='Enter' && (event.ctrlKey || event.metaKey)) event.stopPropagation(); }}
          placeholder="반려 시 수정할 항목과 판단 근거를 적어 주세요." rows={4} maxLength={500} value={note} onChange={e => setNotes({...notes,[slot]:e.target.value})}/></label>
        {error && <p className="std-error" role="alert">{error}</p>}
      </aside>
    </div>
  </Modal>;
}
