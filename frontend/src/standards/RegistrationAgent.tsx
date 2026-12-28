import { useEffect, useRef, useState } from 'react';
import { ArrowDown, ArrowUp, BookA, FileText, ListPlus, MessageCircleQuestion, Pin, PinOff, Plug, Square } from 'lucide-react';
import { toast, useConfirm } from '../ui';
import { AgentHead, ModelPicker } from './AgentPanel';
import { AgentTurn } from './AgentTurn';
import type { ModelStatus } from './ai';
import { setupHint } from './ai';
import { practice } from './api';
import type { SourceTarget } from './governance';
import { configureWork } from './register';
import type { WorkRow, WorkView } from './register';
import type { Offer, useRegistrationAgent } from './useRegistrationAgent';

export default function RegistrationAgent({agent,view,disabled,context,read,models,targets,again,editing,saved,reveal}:{
  reveal:(line:number)=>void;
  saved:(view:WorkView)=>void;
  agent:ReturnType<typeof useRegistrationAgent>;view:WorkView;disabled:boolean;context:()=>void;read:(target:SourceTarget)=>void;
  models:ModelStatus;targets:WorkRow[];again:boolean;editing:boolean;
}) {
  const [text,setText]=useState('');
  const feed=useRef<HTMLDivElement>(null);
  const input=useRef<HTMLTextAreaElement>(null);
  const follow=useRef(true), top=useRef(0);
  const [behind,setBehind]=useState(false);
  const {turns,progress}=agent;
  function toEnd() {
    follow.current=true;setBehind(false);
    if(feed.current)feed.current.scrollTop=feed.current.scrollHeight;
  }
  useEffect(()=>{
    const node=feed.current, inner=node?.firstElementChild;
    if(!node || !inner || typeof ResizeObserver==='undefined')return;
    const observer=new ResizeObserver(()=>{if(follow.current)node.scrollTop=node.scrollHeight;else setBehind(true);});
    observer.observe(inner);
    return ()=>observer.disconnect();
  },[]);
  const [dialog,ask]=useConfirm();
  const [saving,setSaving]=useState(false);
  async function pin(prompt:string) {
    if(saving || progress || editing || prompt===view.prompt)return;
    if(view.rows.some(r=>r.proposal || r.recommendation_context) && !await ask({
      title:'고정 지시 변경',confirm:'변경 저장',body:'기존 후보는 이전 지시로 표시됩니다. 확정 용어는 유지되고 새 지시는 다음 추천부터 적용됩니다.'
    }))return;
    setSaving(true);
    try {
      saved(await configureWork(view.id,prompt,view.documents,view.context));
      if(prompt)setText('');
      toast(prompt?'이 작업의 다음 요청부터 지시를 함께 보냅니다.':'고정 지시를 해제했습니다.');
    } catch(e) {toast((e as Error).message,{tone:'warn'});}
    finally {setSaving(false);}
  }
  function send() {
    if(!text.trim() || disabled || progress)return;
    toEnd();
    void agent.run(view.rows,text.trim());setText('');
  }
  const check=again?targets.filter(row=>row.proposal?.format_error):[];
  const done=view.rows.find(r=>r.proposal && !r.proposal.format_error);
  const sample=done ?? targets[0];
  const asks=[sample && (sample.line+(sample.proposal?'행의 추천 근거를 알려 줘':'행의 용어를 추천해 줘')), done && '승인된 용어와 겹치는 행만 보여 줘']
    .filter((item):item is string=>!!item);
  const scope=again?'표시된 행 중 편집 가능한 모든 행을 다시 추천합니다.':'아직 처리하지 못했거나 문서·지시·사전이 바뀐 행을 추천합니다.';
  const chosen=new Set(view.documents);
  const linked=view.linked?.filter(d=>chosen.has(d.id) && d.tokens?.length) ?? [];
  const batch=<button className={turns.length?'agent-batch-button':again?'button-secondary':'button-primary'} disabled={saving || disabled || !targets.length} data-tip={scope}
    onClick={()=>{toEnd();void agent.run(targets);}}>
    <ListPlus size={16}/>{targets.length}개 행 일괄 {again?'재추천':'추천'}</button>;
  function take(offer:Offer) {
    if(!offer.run){agent.show(offer.lines);return;}
    toEnd();
    void agent.run(view.rows.filter(row=>offer.lines.includes(row.line)));
  }
  const finished=progress?.rows.filter(r=>!['waiting','active'].includes(r.state)).length ?? 0;
  const state=!progress ? models.configured?'대기 중':'모델 연결 필요' :
    progress.rows.length>1 ? finished+' / '+progress.rows.length+'행 추천 중' : progress.rows[0]?.step || progress.step;
  return <aside className="term-agent" aria-label="표준화 도우미">
    {dialog}
    <AgentHead state={state} tone={progress?'is-busy':models.configured?'is-ready':'is-off'}/>
    <div className="agent-sources" role="group" aria-label="참고하는 자료">
      <span data-tip="단어·용어 사전은 요청마다 함께 조회합니다."><BookA size={14}/>단어·용어 사전</span>
      <button className={'agent-context'+(view.documents.length?'':' is-empty')} disabled={editing || !!progress || saving} onClick={context}
        data-tip={view.documents.length?'추천에 참고할 업무 자료를 바꿉니다. 일치하는 구간만 모델에 보냅니다.':'업무 자료를 고르면 원문 인용을 확인할 수 있습니다.'}
        aria-label={'맥락 문서 '+view.documents.length+'개 · 업무 자료 선택'}>
        <FileText size={14}/>{view.documents.length?'업무 자료 '+view.documents.length:'자료 선택'}
      </button>
    </div>
    {view.prompt && <div className="agent-pin"><Pin size={14} aria-hidden="true"/>
      <details className="agent-trace"><summary>고정 지시 · {view.prompt}</summary><p>{view.prompt}</p>
        <button className="text-button" disabled={!!progress || !!text || saving} onClick={()=>{setText(view.prompt);input.current?.focus();}}>입력창에서 수정</button></details>
      <button className="plain-icon" aria-label="고정 지시 해제" data-tip="고정 지시 해제" disabled={editing || !!progress || saving}
        onClick={()=>pin('')}><PinOff size={14}/></button></div>}
    <div className="agent-feed" ref={feed} role="log" aria-label="작업 대화"
      onScroll={e=>{
        const n=e.currentTarget;
        if(n.scrollHeight-n.scrollTop-n.clientHeight<45){follow.current=true;setBehind(false);}
        else if(n.scrollTop<top.current)follow.current=false;
        top.current=n.scrollTop;
      }}><div className="agent-feed-inner">
      {!!view.removed_documents && <p className="std-note is-warn" role="status">골라 둔 업무 자료 {view.removed_documents}개가 지워져 빠졌습니다. 자료를 다시 고르세요.</p>}
      {!turns.length && <div className="agent-welcome">
        <h3>{!targets.length?'어떤 용어를 검토할까요?':check.length?check.length+'행은 직접 확인해 주세요':again?targets.length+'행의 추천을 마쳤습니다':targets.length+'행이 추천을 기다립니다'}</h3>
        <p>{check.length?'모델의 답변을 읽지 못한 행이 있습니다. 사전 후보를 고르거나 확정 용어를 직접 입력할 수 있습니다.':
          again?'작업표에서 추천을 누르면 확정 용어로 들어갑니다. 근거가 궁금한 행은 아래에서 물어보세요.':
          linked.length?'고른 업무 자료에서 이 작업의 컬럼을 이미 찾았습니다. 용어 사전에서 맞는 표준 용어를 고르고, 없으면 새 용어를 제안합니다.':
          '컬럼의 뜻을 업무 자료에서 찾아 용어 사전에서 맞는 표준 용어를 고르고, 없으면 새 용어를 제안합니다.'}</p>
        {!!linked.length && <ul className="agent-linked" aria-label="이 작업과 이어진 업무 자료">{linked.slice(0,3).map(doc=><li key={doc.id}>
          <button onClick={()=>read({source:doc.id,token:doc.tokens[0]})} data-tip="원문 열기"><FileText size={14} aria-hidden="true"/>
            <span><b>{(doc.자료 || view.names?.[doc.id] || '업무 자료').split('/').at(-1)}</b><small>{doc.tokens.slice(0,3).join(', ')}{doc.tokens.length>3 && ' 외 '+(doc.tokens.length-3)+'개'}</small></span><em>{doc.rows}행</em></button></li>)}
          {linked.length>3 && <li><button className="is-more" onClick={context}>자료 {linked.length-3}개 더 보기</button></li>}</ul>}
        {!!check.length && <button className="text-button" onClick={()=>agent.show(check.map(row=>row.line))}>직접 확인 {check.length}행 보기</button>}
        <div className="agent-start">{batch}<small>{scope}</small></div>
        {models.configured ? !!asks.length && <div className="agent-asks"><b>물어볼 수 있는 것</b>{asks.map(item=>
          <button key={item} disabled={disabled} onClick={()=>{setText(item);input.current?.focus();}}><MessageCircleQuestion size={15} aria-hidden="true"/>{item}</button>)}</div> :
          <div className="agent-setup"><Plug size={16} aria-hidden="true"/><p><b>생성 모델이 연결되지 않았습니다.</b> 사전값 확인과 직접 입력은 지금도 할 수 있습니다.
            {practice?<small>{setupHint}</small>:<a href="/?view=models&tab=chat" target="_blank" rel="noreferrer" data-tip={setupHint}>생성 모델 연결하기</a>}</p></div>}
      </div>}
      {turns.map(turn=><AgentTurn key={turn.id} turn={turn} read={read} reveal={reveal} take={take} busy={disabled || saving || !!progress}/>)}
    </div></div>
    {behind && <button className="agent-latest" onClick={toEnd}><ArrowDown size={14} aria-hidden="true"/>최근 내용</button>}
    {!progress && !!turns.length && !text.trim() && <div className="agent-batch">{batch}<small>{again?'편집 가능한 행 전체':'미완료, 맥락 변경 행'}</small></div>}
    <div className="agent-compose">
      <textarea ref={input} disabled={disabled || saving} aria-label="표준화 도우미에게 요청" rows={1} maxLength={2000} value={text} onChange={e=>setText(e.target.value)}
        placeholder={models.configured?'행 번호와 함께 묻거나 추천 기준을 적으세요':'생성 모델을 연결하면 사용할 수 있어요'} onKeyDown={e=>{
          if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault();send();}
        }}/>
      <div className="agent-tools">
        <ModelPicker fixed models={models} choice={agent.choice} change={agent.setChoice} disabled={editing || !!progress}/>
        <span className="std-spacer"/>
        {!progress && !!text.trim() && <button className="agent-pin-button" disabled={saving || disabled || text.trim()===view.prompt} onClick={()=>pin(text.trim())}
          data-tip="이 작업의 다음 추천·질문에 계속 적용합니다. 모델을 호출하지 않습니다."><Pin size={14}/>{view.prompt?'고정 지시 교체':'지시 고정'}</button>}
        {progress?<button className="agent-send is-stop" aria-label="중지" data-tip="바로 중지. 끝난 행은 남습니다." onClick={agent.stop}><Square size={12} fill="currentColor"/></button>:
          <button className="agent-send" aria-label="요청 보내기" data-tip="요청 보내기" data-tip-key="Enter" disabled={disabled || saving || !text.trim()} onClick={send}><ArrowUp size={17}/></button>}
      </div>
    </div>
  </aside>;
}
