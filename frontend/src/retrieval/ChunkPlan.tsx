import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Brain, Check, ChevronDown, Columns3, FileStack, Heading, Layers, Layers2, ListOrdered, Rows3, Ruler, Scissors, Sparkles } from 'lucide-react';
import { summarizeChunks, type ChunkStats, type Preset, type RetrievalConfig, type StrategyKind } from '../api/retrieval';
import { PresetForm } from './chunk-presets';
import { defaultParams, errorText, fmtInt, loadPresets, usesChat, usesEmbedding, STRATEGY_HINT, STRATEGY_LABEL } from './shared';

const methods = [
  ['element','문서 구조',Layers,'제목과 본문을 묶고 표와 그림은 따로 처리합니다.'],
  ['page','페이지별',FileStack,'쪽 정보가 있으면 쪽마다 나누고, 긴 쪽은 한도에 맞춰 다시 나눕니다.'],
  ['fixed','고정 길이',Ruler,'정한 길이로 자릅니다. 겹침이 있으면 앞 청크의 끝부분을 다음 청크에 반복합니다.'],
  ['rows','표 · 행별',Rows3,'지정한 행 수만큼 묶어 각 청크에 열 이름을 붙입니다.'],
  ['columns','표 · 열별',Columns3,'각 열의 값에 첫 번째 열의 항목 이름을 붙입니다.'],
  ['semantic','의미 기반',Brain,'임베딩 모델로 이웃 문장의 뜻을 비교해 주제가 바뀌는 곳을 찾습니다.'],
  ['context','문맥 기반',Sparkles,STRATEGY_HINT.context],
  ['hybrid','문맥 + 의미',Layers2,STRATEGY_HINT.hybrid],
  ['sentence','문장 묶음',ListOrdered,STRATEGY_HINT.sentence],
  ['markdown','제목 구조',Heading,STRATEGY_HINT.markdown],
  ['recursive','재귀 분할',Scissors,STRATEGY_HINT.recursive],
  ['parent_child','부모-자식',Layers2,STRATEGY_HINT.parent_child],
] as const;
type Method = typeof methods[number][0];
export const methodOf = (preset: Preset):Method => preset.kind === 'element' && (preset.params.table === 'columns' || preset.params.table === 'rows')
  ? preset.params.table : preset.kind;
export const methodName = (preset:Preset) => methods.find(([k])=>k===methodOf(preset))?.[1] ?? STRATEGY_LABEL[preset.kind];
export const planOf = (key:Method, config:RetrievalConfig):Preset => {
  const kind:StrategyKind = key==='columns' || key==='rows' ? 'element' : key;
  const params = defaultParams(kind,'tokens');
  if (kind==='element' || kind==='fixed') params.size = 400;
  if (kind==='fixed') params.overlap = 40;
  if (key==='columns' || key==='rows') params.table = key;
  if (key==='rows') params.table_rows = 1;
  if (usesChat(kind)) params.chat = config.chats?.[0]?.key ?? 'primary';
  if (usesEmbedding(kind)) {
    const conn = config.connections.find(c => c.configured && c.source!=='model' && c.models.length);
    if (conn) {params.connection=conn.key;params.model=conn.models[0];}
  }
  return {id:'work-'+key,name:methods.find(([k])=>k===key)![1],kind,params};
};

export function compareModels(plan:Preset):Preset[] {
  const {size,unit,chat,instruction,connection,model}=plan.params;
  const common={size,unit};
  return [
    {kind:'semantic',id:'work-semantic',name:'의미 기반',params:{...common,connection,model,buffer:1,breakpoint:90,min_size:Math.floor(size/4)}},
    {kind:'context',id:'work-context',name:'문맥 기반',params:{...common,chat,instruction}},
    plan,
  ];
}

type Props = {
  value:Preset; config:RetrievalConfig; onChange:(p:Preset)=>void;
  selected?:number; model?:string; onSuggest:()=>void; disabled:boolean; children:ReactNode;
};

export function ChunkPlan({value, config, onChange, selected, model, onSuggest, disabled, children}:Props) {
  const mode = methodOf(value);
  const [more,setMore] = useState(()=>methods.slice(8).some(([key])=>key===mode));
  const [presets] = useState(loadPresets);
  const remembered = useRef(new Map<Method,Preset>());
  const choose = (next:Preset) => {
    remembered.current.set(mode,value);
    onChange(next);
    if (methods.slice(8).some(([key])=>key===methodOf(next))) setMore(true);
  };
  const buttons = methods.map(([key,label,Icon])=><button key={key} type="button" disabled={disabled} aria-pressed={key===mode}
    onClick={()=>{if(key!==mode) choose(remembered.current.get(key) ?? planOf(key,config));}}>
    <Icon size={16}/>{label}{key===mode && <Check size={15}/>}
  </button>);
  return <div className="cw-plan">
    <div className="cw-methods" role="group" aria-label="나누는 방법">
      <b>문서 전체</b>
      {buttons.slice(0,8)}
      <button type="button" className="cw-extra" aria-expanded={more} onClick={()=>setMore(!more)}>다른 방식<ChevronDown size={14}/></button>
      {more && buttons.slice(8)}
      {selected!==undefined && <>
        <b>선택한 청크 · {selected+1}번</b>
        <button className="cw-llm" type="button" onClick={onSuggest} disabled={disabled} aria-label="LLM 분할 제안">
          <Sparkles size={16}/><span>LLM 분할 제안<small data-tip={model} data-tip-overflow>{model || '생성 모델 연결 필요'}</small></span>
        </button>
      </>}
    </div>
    <div className="cw-params">
      <div className="cw-method-title">
        <h3>{methodName(value)}</h3>
        <select className="ui-select" value="" disabled={disabled} aria-label="비교 전략 불러오기" onChange={e=>{
          const preset=presets.find(p=>p.id===e.target.value);
          if (preset) choose(preset);
        }}>
          <option value="">비교 전략 불러오기</option>
          {presets.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </div>
      <p>{methods.find(([key])=>key===mode)?.[3]}</p>
      <fieldset disabled={disabled}>
        <PresetForm key={mode} controlsOnly preset={value} chats={config.chats} connections={config.connections} onUpdate={patch=>{
          const next={...value,...patch};
          if (methodOf(next)!==mode) next.name=methodName(next);
          onChange(next);
        }}/>
      </fieldset>
      {children}
    </div>
  </div>;
}

export function PlanSummary({doc,run,plan,count}:{doc:string; run:string; plan:Preset; count:number}) {
  const [summary,setSummary]=useState<{preset:Preset; stats?:ChunkStats; error?:string}>();
  useEffect(()=>{
    const ctl=new AbortController();
    const timer=window.setTimeout(()=>{
      void summarizeChunks(doc,run,plan,ctl.signal).then(stats=>{
        if (!ctl.signal.aborted) setSummary({preset:plan,stats});
      }).catch(error=>{
        if (!ctl.signal.aborted) setSummary({preset:plan,error:errorText(error)});
      });
    },300);
    return ()=>{window.clearTimeout(timer);ctl.abort();};
  },[doc,run,plan]);
  const result=summary?.preset===plan ? summary : undefined;
  const stats=result?.stats;
  const table=methodOf(plan)==='columns' || methodOf(plan)==='rows';
  return <div className="cw-forecast" role="status">
    {stats ? <>
      <span>청크 수 <b>{fmtInt(count)}개 → <strong>{fmtInt(stats.count)}개</strong></b></span>
      <span>중간 길이 <b>{fmtInt(stats.chars.median)}자</b></span>
      <span>최대 길이 <b>{fmtInt(stats.chars.max)}자</b></span>
      {table && !stats.tables_total && <p>인식된 표가 없어 문서 구조에 맞춰 나눕니다.</p>}
    </> : result?.error || '청크 수를 계산하고 있습니다…'}
  </div>;
}
