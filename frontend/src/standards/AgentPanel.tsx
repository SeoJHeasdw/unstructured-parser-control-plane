import { createContext, useContext, useEffect, useRef } from 'react';
import type { ReactNode, RefObject } from 'react';
import { Brain, ChevronDown, Cpu, PanelLeftClose, Quote, Sparkles } from 'lucide-react';
import type { ModelChoice, ModelStatus } from './ai';
import { PaneDivider, usePaneLimit, usePaneSize } from './PaneDivider';
import './agent.css';

/** 인용은 원문 그대로 받으므로 줄머리 기호와 백틱만 보기에서 뺀다. */
const plain=(quote:string)=>quote.replace(/^[\s\-*#>|]+/,'').replaceAll('`','');

/** 인용은 '자료 이름 · 위치 “원문”' 한 줄로 온다. 원문과 출처를 나눠 보인다. */
export function Citation({text,open}:{text:string;open?:()=>void}) {
  const cut=text.match(/^([\s\S]*?)\s*“([\s\S]*)”$/);
  const body=<><Quote size={14} aria-hidden="true"/><span><q>{plain(cut?.[2] ?? text)}</q>{cut && <small>{cut[1]}</small>}</span></>;
  return open ? <button className="agent-citation" onClick={open}>{body}<em>원문 보기</em></button> : <div className="agent-citation">{body}</div>;
}

export const efforts:Record<string,string> = {auto:'자동',template:'끄기',low:'낮음',medium:'보통',high:'높음'};
export function ModelPicker({models,choice,change,disabled}:{
  models:ModelStatus; choice:ModelChoice; change:(choice:ModelChoice)=>void; disabled?:boolean;
}) {
  const list=models.connections ?? [];
  const selected=list.find(c=>c.key===choice.connection) ?? list[0];
  if(!selected)return null;
  const missing=choice.connection && choice.connection!==selected.key;
  return <div className="agent-models">
    <label data-tip={'생성 모델 · '+selected.label+' · '+selected.model_id}>
      <Cpu size={14}/><span>{missing?'연결 해제':selected.model_id}</span><ChevronDown size={13}/>
      <select aria-label="생성 모델" disabled={disabled} value={missing?'':selected.key}
        onChange={e=>change({connection:e.target.value,effort:''})}>
        {missing && <option disabled value="">다시 선택하세요</option>}
        {list.map(c=><option key={c.key} value={c.key}>{c.label} · {c.model_id}</option>)}
      </select>
    </label>
    <label data-tip="추론 강도 · 자동은 추론 끄기를 먼저 시도합니다. 지원 범위는 모델마다 다릅니다.">
      <Brain size={14}/><span>추론 {efforts[choice.effort || selected.reasoning]}</span><ChevronDown size={13}/>
      <select aria-label="추론 강도" disabled={disabled} value={choice.effort || ''}
        onChange={e=>change({...choice,effort:e.target.value})}>
        <option value="">연결 설정 · {efforts[selected.reasoning]}</option>
        {Object.entries(efforts).map(([k,v])=><option value={k} key={k}>{v}{k==='template'?' (템플릿)':''}</option>)}
      </select>
    </label>
  </div>;
}

/** 도우미 머리: 이름과 지금 상태. 일반 등록과 대량 추천이 같은 모양을 쓴다. */
const Fold=createContext<{toggle:()=>void;button:RefObject<HTMLButtonElement|null>}|undefined>(undefined);

export function AgentHead({state,tone,children}:{state:string;tone:'is-ready'|'is-busy'|'is-off';children?:ReactNode}) {
  const fold=useContext(Fold);
  return <header className="agent-head"><span className={'agent-mark '+tone}><Sparkles size={16} aria-hidden="true"/></span>
    <div><h2>표준화 도우미</h2><small className={tone}>{state}</small></div>{children}
    {fold && <button ref={fold.button} className="plain-icon" aria-label="도우미 접기" data-tip="도우미 접기" onClick={fold.toggle}><PanelLeftClose size={17}/></button>}</header>;
}

/** 접은 동안 작업표 머리에 두는 도우미. 접는 단추는 도우미 머리에 있다. */
export function OpenAgent({busy,state,open}:{busy?:boolean;state?:string;open:()=>void}) {
  return <button autoFocus className="agent-open" aria-label={'표준화 도우미 열기'+(state ? ', '+state : '')} onClick={open}>
    <span className={'agent-mark'+(busy?' is-busy':'')}><Sparkles size={12} aria-hidden="true"/></span>표준화 도우미{state && <small>{state}</small>}</button>;
}

export function AgentPanel({folded,toggle,children}:{folded:boolean;toggle:()=>void;children:[ReactNode,ReactNode]}) {
  const button=useRef<HTMLButtonElement>(null), was=useRef(folded);
  useEffect(()=>{if(was.current && !folded)button.current?.focus();was.current=folded;},[folded]);
  const [wanted,setWanted]=usePaneSize('standards.agent.width',360);
  const [host,limit]=usePaneLimit(290,350);
  const width=Math.min(limit,Math.max(290,wanted));
  return <div ref={host} className={'registration-layout'+(folded?' is-folded':'')}
    style={{'--agent-width':width+'px'} as React.CSSProperties}>
    <div className="agent-slot" inert={folded} aria-hidden={folded}><Fold.Provider value={{toggle,button}}>{children[0]}</Fold.Provider></div>
    <PaneDivider label="대화창 너비" value={width} min={290} max={limit} reset={360} change={setWanted} hidden={folded}/>
    {children[1]}
  </div>;
}
