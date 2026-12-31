import { useEffect, useRef, useState } from 'react';
import { AlertCircle, ChartNoAxesColumn, Check, CircleCheck, Database, Columns2, List, LoaderCircle, RotateCcw, Scissors, SlidersHorizontal, Sparkles, Undo2 } from 'lucide-react';
import { chunkAction, chunkSource, type ChunkTransfer, type Preset, type RetrievalConfig, type StrategyResult } from '../api/retrieval';
import { getDocumentChunks, rechunkDocument, type ChunkEmbedding, type DocChunks, type LiveDoc } from '../api/live';
import type { WorkspaceRoute } from '../navigation';
import { Modal, Segmented } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import { ChunkEditor, changedRow, rowsOf, type DraftRow } from './ChunkEditor';
import { ChunkPlan, PlanSummary, compareModels, methodName, methodOf, planOf } from './ChunkPlan';
import { describeParams, errorText, fmtInt, usesChat, usesEmbedding, STRATEGY_LABEL } from './shared';

type Props = {
  onCompare:(doc:string,preset:Preset | Preset[])=>void;
  active:boolean; doc:LiveDoc; config:RetrievalConfig; transfer:ChunkTransfer|null; onConsumed:()=>void;
  onDirty:(value:boolean)=>void; onLock:(value:boolean)=>void; onNavigate:(route:WorkspaceRoute)=>void; reload:number;
};
type Draft = {rows:DraftRow[]; preset?:Preset; hash?:string};
type Suggestion = {left:string; right:string; model:string};
type Dialog = 'plan'|'suggest'|'reset'|'apply'|'embed';

export function ChunkDesk({active,doc,config,transfer,onConsumed,onCompare,onDirty,onLock,onNavigate,reload}:Props) {
  const [local,setLocal] = useState(false);
  const [collection,setCollection] = useState('');
  const milvus = config.milvus?.configured && !local ? config.milvus : undefined;
  const [view,setView] = useState<'split'|'flow'>('split');
  const [saved,setSaved] = useState<DocChunks>();
  const [plan,setPlan] = useState(()=>planOf('element',config));
  const [draft,setDraft] = useState<Draft>();
  const [selected,setSelected] = useState(0);
  const [undo,setUndo] = useState<{draft:Draft; selected:number}[]>([]);
  const [busy,setBusy] = useState('');
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const [retry,setRetry] = useState(0);
  const [dialog,setDialog] = useState<Dialog>();
  const [suggestion,setSuggestion] = useState<Suggestion>();
  const [chat,setChat] = useState('');
  const [model,setModel] = useState('');
  const status = useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if (active && notice && !busy && !dialog) status.current?.scrollIntoView?.({block:'nearest'});
  },[notice,busy,dialog]);
  const editing = useRef(-1);
  const beforePreview = useRef(0);
  const last = useRef<DocChunks | undefined>(undefined);
  const changed = !!draft && (!!draft.preset || !!undo.length);
  const changedRef = useRef(false);
  changedRef.current = changed;
  const models = config.connections.filter(c=>c.configured && c.source!=='model').flatMap(c=>c.models.map(m=>({key:c.key+'|'+m,connection:c.key,label:c.label,model:m})));
  const target = models.find(m=>m.key===model) ?? models[0];
  const choices = milvus?.collections ?? [];
  const selectedCollection = choices.find(c=>c.id===collection);
  const incompatible = !!milvus && !!collection && (!selectedCollection || !!selectedCollection.model && selectedCollection.model!==target?.model);
  const chats = config.chats ?? [];
  const llm = chats.find(c=>c.key===chat) ?? chats[0];
  const rows = draft?.rows ?? [];
  const current = rows[selected];
  const stale = !!saved?.is_stale || doc.status !== 'completed';
  const disabled = !!busy || stale || !saved?.revision;
  const semantic = usesEmbedding(plan.kind);
  const generation = usesChat(plan.kind);
  const chatReady = !generation || chats.some(c=>c.key===(plan.params.chat || 'primary'));
  const embedReady = !semantic || models.some(m => m.connection===(plan.params.connection || 'embed') && (!plan.params.model || m.model===plan.params.model));
  const canUse = chatReady && embedReady;
  const clear = () => {setError('');setNotice('');};
  const loadSaved = (data:DocChunks, index=0) => {
    last.current=data;setSaved(data);setDraft({rows:rowsOf(data.chunks)});setUndo([]);setSelected(Math.max(0,Math.min(index,data.chunks.length-1)));editing.current=-1;
    if (data.strategy?.kind && Object.hasOwn(STRATEGY_LABEL,data.strategy.kind) && data.strategy.params?.size)
      setPlan({ ...data.strategy, id:'current' } as Preset);
    clear();
  };
  const preview = (preset:Preset,result:StrategyResult) => {
    if (!result.preview_hash || !result.chunks.length) throw new Error(result.error || '결과에 사용할 수 있는 청크가 없습니다.');
    if (!draft?.preset) beforePreview.current=selected;
    setDialog(undefined);setPlan(preset);
    setDraft({rows:rowsOf(result.chunks),preset,hash:result.preview_hash});
    setSelected(0);setUndo([]);editing.current=-1;
    clear();
    if (result.context) {
      const {groups,model,refined} = result.context;
      setNotice(`${model} · 문맥 ${fmtInt(groups)}개`+(preset.kind==='hybrid'?` 중 긴 묶음 ${fmtInt(refined)}개를 임베딩으로 재분할`:'')+` · 최종 청크 ${fmtInt(result.chunks.length)}개`);
    }
    if ((methodOf(preset)==='columns'||methodOf(preset)==='rows') && !result.stats?.tables_total) setNotice('인식된 표가 없어 문서 구조에 맞춰 나눴습니다.');
  };
  useEffect(()=>{onDirty(changed);},[changed,onDirty]);
  useEffect(()=>{onLock(!!busy);return ()=>onLock(false);},[busy,onLock]);
  useEffect(()=>{
    if (!active) return;
    let timer:number, polls=0;
    const controller = new AbortController();
    const read = async () => {
      try {
        const data = await getDocumentChunks(doc.id,controller.signal);
        if (controller.signal.aborted) return;
        if (changedRef.current) {
          if (data.revision!==last.current?.revision || data.run_id!==last.current?.run_id || data.is_stale)
            setError('저장된 청크나 문서 내용이 바뀌었습니다. 수정한 내용을 확인하고 최신 결과를 불러오세요.');
          return;
        }
        const same = data.revision && data.revision===last.current?.revision && data.run_id===last.current?.run_id;
        if (same && data.state==='ready' && last.current?.state==='ready') {
          last.current=data;
          setSaved(data);
          setDraft({rows:rowsOf(data.chunks)});
          setError('');
        } else {
          setDialog(undefined);
          loadSaved(data);
        }
        if (data.state==='pending' && ++polls<40) timer=window.setTimeout(read,1400);
      } catch(e) { if (!controller.signal.aborted) setError(errorText(e)); }
    };
    void read();
    return ()=>{controller.abort();window.clearTimeout(timer);};
  },[doc.id,active,reload,retry]);
  useEffect(()=>{
    if (!active || !transfer || transfer.doc!==doc.id || !saved || saved.state==='pending' || busy) return;
    onConsumed();
    if (transfer.run!==saved.run_id || stale) {setError('파싱 결과가 바뀌었습니다. 다시 비교하세요.');return;}
    if (changed && !window.confirm('편집 중인 초안을 비교 결과로 바꿀까요?')) return;
    try {preview(transfer.preset,transfer.result);} catch(e){setError(errorText(e));}
  },[active,transfer,saved,doc.id,busy,onConsumed,changed,stale]);

  const job = async (label:string,run:()=>Promise<void>) => {
    if (busy) return;
    setBusy(label);setError('');setNotice('');
    try {await run();} catch(e) {setError(errorText(e));} finally {setBusy('');}
  };
  const create = () => {
    if (!saved?.run_id || (changed && !window.confirm('편집 중인 내용을 새로 나눈 청크로 바꿀까요?'))) return;
    void job('문서를 나누는 중',async ()=>{
      const response = await chunkSource({doc_id:doc.id, run_id:saved.run_id!},[plan],null,undefined,1,semantic,generation);
      if (response.source.is_stale || response.source.run_id!==saved.run_id) throw new Error('파싱 결과가 바뀌었습니다. 다시 불러오세요.');
      preview(plan,response.results[0]);
    });
  };
  const replace = (index:number,remove:number,next:DraftRow[],offset=0,typing=false) => {
    if (!draft || disabled) return;
    if (!typing || editing.current!==index) setUndo(prev=>[...prev.slice(-24),{draft,selected:index}]);
    const inserting=next.length>remove && next[offset]?.text==='';
    editing.current=typing || inserting ? index+offset : -1;
    const updated = [...rows];
    updated.splice(index,remove,...next);
    setDraft({...draft,rows:updated});setSelected(Math.min(index+offset,updated.length-1));clear();
  };
  const back = () => {
    const previous=undo.at(-1);
    if (previous) {
      setUndo(undo.slice(0,-1));setDraft(previous.draft);setSelected(previous.selected);editing.current=-1;clear();
    } else if (saved) loadSaved(saved,beforePreview.current);
  };
  const save = (reset:boolean) => void job('문서에 적용 중',async()=>{
    const data=await chunkAction<DocChunks>(doc.id,saved!,'apply',reset ? {reset:true} : {
      strategy:draft?.preset,preview_hash:draft?.hash,items:rows.map(({refs,text})=>({refs,text})),
    });
    loadSaved(data,reset ? 0 : selected);setDialog(undefined);setNotice('청크를 저장하고 키워드 색인을 갱신했습니다.');
  });
  const embed = () => void job('임베딩 중',async()=>{
    if (disabled || changed || !target || incompatible) return;
    const embedding = await chunkAction<ChunkEmbedding>(doc.id,saved!,'embed',{
      allow_model:true,connection:target.connection,model:target.model,
      destination:milvus?'milvus':'local',target:milvus?.target,
      ...(selectedCollection && {collection:selectedCollection.name,collection_id:selectedCollection.id}),
    });
    const data={...saved!,embedding};last.current=data;setSaved(data);setDialog(undefined);
    setNotice(`${embedding.storage==='milvus'?'Milvus':'콘솔 PC'}에 청크 ${fmtInt(embedding.count)}개를 저장했습니다. · ${embedding.model} · ${fmtInt(embedding.dims)}차원`);
  });
  const suggest = () => void job('분할 위치 찾는 중',async()=>{
    setSuggestion(await chunkAction<Suggestion>(doc.id,saved!,'suggest',{allow_model:true,connection:llm.key,text:current.text}));
  });
  const show=(which:Dialog)=>{
    if (which==='embed') setCollection(saved?.embedding?.collection_id ?? '');
    setDialog(which);setError('');setSuggestion(undefined);
  };
  const close=()=>{if (!busy) {setDialog(undefined);setError('');}};
  const settings=(modelTab:'chat'|'embed')=><WorkspaceLink className="cw-link" to={{page:'models',doc:doc.id,modelTab}}
    onNavigate={route=>{close();onNavigate(route);}}>{modelTab==='chat' ? '생성 모델 설정' : '임베딩 모델 설정'}</WorkspaceLink>;
  const alert = error && <div className="cw-alert" role="alert"><AlertCircle size={16}/>{error}
    {!dialog && <button disabled={!!busy} onClick={()=>{if (!changed || window.confirm('초안을 버리고 최신 결과를 불러올까요?')) {setDraft(undefined);setUndo([]);changedRef.current=false;setRetry(n=>n+1);}}}>다시 불러오기</button>}</div>;
  if (saved?.state==='pending' && !stale) return alert || <div className="cw-start" role="status">
    <p>{busy || '자동 분할 대기 중입니다. 이 문서를 먼저 나눌 수 있습니다.'}</p>
    <button className="button-secondary" disabled={!!busy} onClick={()=>void job('문서를 나누는 중',async ()=>loadSaved(await rechunkDocument(doc.id)))}>지금 나누기</button>
  </div>;
  if (!saved || saved.state==='pending' || saved.state==='none') return alert || <p role="status" className="workspace-empty">{saved?.state==='none' || stale ? '문서함에서 먼저 파싱하세요.' : '문서의 청크를 불러오는 중입니다.'}</p>;
  const incomplete = rows.some(row=>!row.text.trim());
  const label = draft?.preset ? draft.preset.name : saved.strategy_label;
  const applied = !changed && !!saved.embedding;
  const activePreset = (draft?.preset ?? saved.strategy) as Preset;
  const method = methodName(activePreset);
  const {size,unit} = activePreset.params;
  const actions = changed && <div className="cw-save" role="group" aria-label="변경 사항">
    <b>{incomplete ? '빈 청크를 편집하거나 제외하세요.' : '적용 전'} <span>{fmtInt(saved.chunks.length)}개 → {fmtInt(rows.length)}개</span></b>
    <div className="cw-actions">
      <button className="button-quiet" disabled={!!busy} onClick={back}><Undo2 size={15}/>{undo.length?'실행 취소':'미리보기 취소'}</button>
      <button className="button-primary" disabled={disabled || incomplete} onClick={()=>show('apply')}><Check size={16}/>문서에 적용</button>
    </div>
  </div>;
  return <>
    {stale && <p className="cw-alert">이전 처리 결과입니다. 문서함에서 파일을 다시 읽은 뒤 편집할 수 있습니다.</p>}
    {!dialog && alert}
    {saved.state==='failed' && !rows.length && <p className="cw-alert" role="alert">{saved.error} 다른 방법으로 나눠 보세요.</p>}
    <div className="cw-tools">
      <button className="button-secondary cw-plan-button" aria-haspopup="dialog" onClick={()=>show('plan')} disabled={disabled}>
        <SlidersHorizontal size={15}/>분할 설정
      </button>
      <span className="cw-summary" data-tip={describeParams(activePreset.params)}>{method} · {fmtInt(size)}{unit==='tokens'?'토큰':'자'}
        {saved.custom && !changed && ' · 직접 설정'}</span>
      <div className="cw-vector-actions">
        {applied && <WorkspaceLink className="cw-link" to={{page:'vectordb',doc:doc.id}} onNavigate={onNavigate}>
          <CircleCheck size={15}/>{saved.embedding?.storage==='milvus'?'Milvus':'로컬'} 벡터 보기
        </WorkspaceLink>}
        <button className="button-secondary" aria-haspopup="dialog" disabled={disabled || changed || !rows.length}
          data-tip={changed?'먼저 문서에 적용하세요.':undefined} onClick={()=>show('embed')}>
          <Database size={15}/>{applied?'다시 임베딩':'임베딩'}
        </button>
      </div>
      <Segmented label="청크 보기 방식" value={view} onChange={setView}
        options={[{id:'split',label:<><Columns2 size={15}/>나란히</>},{id:'flow',label:<><List size={15}/>펼쳐 읽기</>}]}/>
    </div>
    {active && dialog==='plan' && <Modal open size="lg" title="분할 설정" onClose={close} flush
      footer={<>
        {saved.custom && !changed && <button className="button-quiet cw-restore" disabled={disabled} onClick={()=>show('reset')}><RotateCcw size={14}/>기본값 복원</button>}
        <button className="button-quiet" disabled={disabled} onClick={()=>{close();onCompare(doc.id,plan);}}><ChartNoAxesColumn size={16}/>비교에 추가</button>
        <button className="button-primary" onClick={create} disabled={disabled || !canUse}>
          {busy ? <LoaderCircle size={15} className="ui-spin"/> : <Scissors size={15}/>}{busy || (generation?(semantic?'두 단계로 미리보기':'LLM으로 미리보기'):semantic?'임베딩으로 미리보기':'나눈 결과 미리보기')}
        </button>
      </>}>
      <ChunkPlan value={plan} config={config} onChange={p=>{setError('');setPlan(p);}} disabled={disabled}
        selected={current?.text.trim()?selected:undefined} model={llm?.model} onSuggest={()=>show('suggest')}>
        {!generation && !semantic && saved.run_id && <PlanSummary doc={doc.id} run={saved.run_id} plan={plan} count={rows.length}/>}
        {(generation || semantic) && <div className="cw-info">
          {generation && <div>{chatReady ? '미리보기를 누르면 문서 본문과 지침을 생성 모델로 보냅니다.' : '생성 모델을 선택하거나 연결하세요.'} {!busy && settings('chat')}</div>}
          {semantic && <div>{!embedReady ? '임베딩 모델을 선택하거나 연결하세요.' : generation ? '긴 묶음의 문장만 임베딩 모델로 보냅니다.' : '미리보기를 누르면 이 문서의 문장을 임베딩 모델로 보냅니다.'} {!busy && settings('embed')}</div>}
        </div>}
        {plan.kind==='hybrid' && <div className="cw-trial">
          <span>같은 크기로 의미 기반, 문맥 기반, 두 단계 결과를 비교합니다.</span>
          <button className="button-secondary" disabled={disabled} onClick={()=>{close();onCompare(doc.id,compareModels(plan));}}>
            <ChartNoAxesColumn size={15}/>세 방식 비교
          </button>
        </div>}
        {changed && <div className="cw-alert">새로 나누면 지금 편집 중인 초안이 바뀝니다.</div>}
        {alert}
      </ChunkPlan>
    </Modal>}
    {(notice || busy) && !dialog && <div ref={status} className="cw-status" role="status">{busy && <LoaderCircle size={15} className="ui-spin"/>}{busy || notice}</div>}
    {current ? <ChunkEditor key={draft?.hash ?? saved.revision} doc={doc} stale={stale} run={saved.run_id!} rows={rows} selected={selected}
      readOnly={disabled} view={view} actions={actions} measure={{unit:unit==='tokens'?'tokens':'chars',limit:typeof size==='number'?size:undefined}}
      onSelect={idx=>{editing.current=-1;setSelected(idx);}} onSuggest={idx=>{setSelected(idx);show('suggest');}} onNavigate={onNavigate} replace={replace}/> :
      <div className="cw-start"><Scissors size={28}/><p>‘분할 설정’에서 나눌 방법을 골라 주세요.</p>{actions}</div>}
    {active && dialog && dialog!=='plan' && <Modal open size={dialog==='suggest'?'md':'sm'} title={({apply:'이 문서에 적용할까요?',reset:'자동 분할로 복원',embed:'청크 임베딩',suggest:'LLM 분할 제안'})[dialog]} onClose={close}
      footer={<><button className="button-quiet" disabled={!!busy} onClick={close}>취소</button>
        {dialog==='suggest' ? suggestion ? <button className="button-primary" disabled={disabled} onClick={()=>{replace(selected,1,[changedRow(current,suggestion.left),changedRow(current,suggestion.right)]);close();}}>여기서 나누기</button> :
          <button className="button-primary" disabled={disabled || !llm || !current?.text.trim()} onClick={suggest}>{busy || '분할 위치 제안받기'}</button> :
          <button className="button-primary" disabled={disabled || (dialog==='embed' && (!target || changed || incompatible))} onClick={()=>dialog==='embed'?embed():save(dialog==='reset')}>{busy || (dialog==='embed'?'임베딩 실행':dialog==='reset'?'기본값 복원':'이 문서에 적용')}</button>}</>}>
      <div className="cw-copy"><b>{doc.name}</b>
        {dialog==='apply' && <><p>{label} · {saved.chunks.length}개 → {rows.length}개</p><p>이 문서의 청크와 검색 결과가 바뀝니다. 원본 파일과 파싱 결과는 그대로 유지됩니다.</p></>}
        {dialog==='reset' && <p>직접 편집한 내용을 지우고 기본 설정으로 다시 나눕니다.</p>}
        {(dialog==='reset' || dialog==='apply') && <p className="cw-alert">적용한 내용은 되돌릴 수 없습니다. 문서를 다시 파싱하면 기본 설정으로 돌아갑니다.{saved.embedding && ' 새로 임베딩해야 합니다.'}</p>}
        {dialog==='embed' && <>
          <p>{saved.strategy_label} · 청크 {fmtInt(rows.length)}개</p>
          <div className="cw-model-heading"><strong>임베딩 모델</strong>{!busy && settings('embed')}</div>
          {target ? <select className="ui-select" aria-label="저장 청크 임베딩 모델" disabled={!!busy} value={target.key} onChange={e=>setModel(e.target.value)}>
            {models.map(m=><option value={m.key} key={m.key}>{m.model} · {m.label}</option>)}
          </select> : <p className="cw-info">설정에서 임베딩 모델을 연결하면 실행할 수 있습니다.</p>}
          <div className="cw-model-heading"><strong>저장 위치</strong>{!busy && <WorkspaceLink className="cw-link" to={{page:'milvus',doc:doc.id}}
            onNavigate={route=>{close();onNavigate(route);}}>벡터 DB 연결</WorkspaceLink>}</div>
          {config.milvus?.configured ? <select className="ui-select" aria-label="벡터 저장 위치" value={local?'local':'milvus'} disabled={!!busy} onChange={e=>setLocal(e.target.value==='local')}>
            <option value="milvus">Milvus · {config.milvus.db} · {config.milvus.uri}</option><option value="local">콘솔 PC에만 저장</option>
          </select> : <p>콘솔 PC · Milvus 미연결</p>}
          {milvus && <>
            <div className="cw-model-heading"><strong>저장 컬렉션</strong>{!busy && <WorkspaceLink className="cw-link" to={{page:'vectordb',vectorTab:'collections',doc:doc.id}}
              onNavigate={route=>{close();onNavigate(route);}}>컬렉션 관리</WorkspaceLink>}</div>
            <select className="ui-select" aria-label="저장 컬렉션" value={collection} disabled={!!busy} onChange={e=>setCollection(e.target.value)}>
              <option value="">모델별 자동 컬렉션</option>
              {collection && !selectedCollection && <option value={collection} disabled>이전 컬렉션 확인 필요</option>}
              {choices.map(c=><option key={c.id} value={c.id} disabled={!!c.model && c.model!==target?.model}>
                {c.name} · {fmtInt(c.dims)}차원 · {c.model || '첫 적재 시 모델 지정'}
              </option>)}
            </select>
            {incompatible && <p className="cw-alert">현재 연결과 모델에 맞는 컬렉션을 다시 선택하세요.</p>}
          </>}
          {target && <p>아직 임베딩하지 않은 청크 본문을 선택한 모델로 보냅니다. {milvus ? selectedCollection ?
            `본문과 벡터를 ${selectedCollection.name}에 적재하고 콘솔 PC에도 벡터를 캐시합니다.` :
            '본문과 벡터를 Milvus의 모델별 전용 컬렉션에 적재합니다. 없으면 새로 만들고 콘솔 PC에도 벡터를 캐시합니다.' : '벡터는 콘솔 PC에 저장합니다.'}</p>}
          {saved.embedding && <p>이 문서의 검색 대상은 새로 저장한 벡터로 바뀝니다.</p>}
        </>}
        {dialog==='suggest' && (suggestion ? <>
          <p>{suggestion.model}이 제안한 위치입니다. 두 청크의 내용을 확인하세요.</p>
          <strong>청크 {selected+1}</strong><pre>{suggestion.left}</pre>
          <strong>청크 {selected+2}</strong><pre>{suggestion.right}</pre>
        </> : <>
          <div className="cw-model-heading"><strong><Sparkles size={15}/>생성 모델</strong>{!busy && settings('chat')}</div>
          {llm ? <select className="ui-select" aria-label="분할 제안 모델" disabled={!!busy} value={llm.key} onChange={e=>setChat(e.target.value)}>
            {chats.map(c=><option key={c.key} value={c.key}>{c.label} · {c.model}</option>)}
          </select> : <p className="cw-info">설정에서 생성 모델을 연결하면 이 청크를 두 개로 나눌 위치를 제안받을 수 있습니다.</p>}
          <p>제안받기를 누르면 청크 {selected+1}의 본문만 생성 모델로 보냅니다. 문장이나 행 사이에서 한 곳을 추천합니다.</p>
          <pre>{current.text}</pre>
        </>)}
        {alert}</div>
    </Modal>}
  </>;
}
