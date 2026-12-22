import { useEffect, useRef, useState } from 'react';
import { ArrowUp, CheckCheck, FileText, ListPlus, Pin, PinOff, Sparkles, Square, Timer } from 'lucide-react';
import { toast, useConfirm } from '../ui';
import { ModelPicker } from './AgentPanel';
import type { ModelChoice, ModelStatus } from './ai';
import { setupHint } from './ai';
import { practice, RequestError } from './api';
import { locked } from './designs';
import type { SourceTarget } from './governance';
import { configureWork, planWork, suggestRow } from './register';
import type { Proposal, WorkRow, WorkView } from './register';

type Message = {context?:string; user?:boolean; text:string; citation?:string; target?:SourceTarget; error?:boolean};
type Progress = {done:number; total:number; active:number[]; waiting:number[]; stage:string; steps:Record<number,string>};

export function useRegistrationAgent(view:WorkView|undefined, active:boolean, update:(line:number, proposal:Proposal)=>void) {
  const [messages,setMessages] = useState<Message[]>([]);
  const [progress,setProgress] = useState<Progress>();
  const [stopping,setStopping] = useState(false);
  const [visible,setVisible] = useState<number[]>();
  const [choice,setChoice]=useState<ModelChoice>({});
  const task = useRef<{stop:boolean;controller:AbortController} | null>(null);
  useEffect(()=>{
    setMessages([]); setProgress(undefined); setVisible(undefined); setStopping(false);
    setChoice({});
    return ()=>{task.current?.controller.abort();task.current=null;};
  },[view?.id,active]);
  function stop() {
    if(task.current) {task.current.stop=true;setStopping(true);}
  }
  async function run(rows:WorkRow[], request?:string, preview?:(draft:string)=>void) {
    if(!view || !rows.length || task.current) return;
    const current={stop:false,controller:new AbortController()};
    task.current=current;
    const live=()=>task.current===current;
    const log=(message:Message)=>{if(live()) setMessages(prev=>[...prev,{...message,context:view.context}]);};
    const text=request || (rows.length===1 ? rows[0].line+'행' : rows.length+'개 행')+'의 용어를 추천하고 검토해 주세요.';
    const history=messages.filter(m=>!m.error && m.context===view.context).slice(-10).map(m=>(m.user?'담당자':'도우미')+' · '+m.text).join('\n').slice(-4000);
    log({user:true,text});
    setStopping(false);
    setProgress({stage:'요청 전송 중',steps:{},total:0,done:0,active:[],waiting:rows.map(r=>r.line)});
    let partial='';
    const options={choice,signal:current.controller.signal,
      delta:(value:string)=>{if(live())preview?.(partial+=value);}};
    try {
      const plan=await planWork(view.id,text,history,rows.map(r=>r.line),!request,{...options,
        stage:value=>{if(live())setProgress(prev=>prev && {...prev,stage:value});}},view.context);
      if(!live()) return;
      if(current.stop) {log({text:'작업을 중지했습니다.'});return;}
      if(plan.action==='answer') {
        log({text:plan.message,citation:plan.citation,target:plan.target});
        return;
      }
      if(plan.action==='filter') {
        setVisible(plan.lines); log({text:plan.message}); return;
      }
      const targets=rows.filter(r=>plan.lines.includes(r.line) && !locked(r));
      if(!targets.length) {log({text:'추천할 수 있는 행이 없습니다.'});return;}
      setVisible(undefined);
      const queries=[...new Set(Object.values(plan.queries).flat())].slice(0,6);
      log({text:targets.length+'행 · '+(view.documents.length?'업무 자료 '+view.documents.length+'개에서 관련 구간을 찾고 사전을 조회합니다.':'원천 정보와 사전으로 추천합니다.')+
        (queries.length?'\n검색어 · '+queries.join(', '):'')+(plan.instruction?'\n'+plan.instruction:'')});
      const instruction=[...new Set([request,plan.instruction].filter(Boolean))].join('\n');
      let next=0,done=0,failed=0,reviewed=0,hits=0,matches=0;
      const running=new Set<number>();
      const steps:Record<number,string>={};
      const report=()=>{if(live()) setProgress({stage:'',steps:{...steps},total:targets.length,done,active:[...running],waiting:targets.slice(next).map(r=>r.line)});};
      async function worker() {
        while(live() && !current.stop && next<targets.length) {
          const row=targets[next++];
          running.add(row.line); report();
          try {
            const result=await suggestRow(view!.id,row,plan.queries[row.line] ?? [],instruction,{...options,
              stage:value=>{steps[row.line]=value;report();}},view!.context);
            if(!live()) return;
            update(row.line,result);
            hits+=result.hits ?? 0;
            matches+=result.matches ?? 0;
            if(result.review) reviewed++;
            if((done===0 || (done+1)%10===0) && targets.length>1 && result.hits!==undefined) {
              log({text:(done+1)+'행 처리 · 관련 구간 '+hits+'곳, 사전 일치 '+matches+'건을 찾았습니다. 완료된 행부터 검토할 수 있습니다.'});
            }
            if(!result.standard.length && !result.nonstandard.length && !result.dictionary?.length) {
              failed++;
              log({error:!!result.errors.nonstandard,text:row.line+'행 · '+(result.errors.nonstandard ||
                '일치하는 사전 항목이나 추천 단서가 부족합니다. 원천 설명과 선택한 업무 자료를 확인하세요.')});
            } else if(result.errors.review) log({error:true,text:row.line+'행 · 검토 미완료 · '+result.errors.review});
          } catch(e) {
            failed++;
            log({text:row.line+'행 · '+(e as Error).message,error:true});
            if(!(e instanceof RequestError) || e.status!==422) current.stop=true;
          }
          running.delete(row.line);done++;report();
        }
      }
      await Promise.all([worker(),worker()]);
      log({text:(current.stop?'중지 · ':'')+'추천 '+(done-failed)+'행 · 자체 검토 '+reviewed+'행'+(failed?' · 후보 없음 또는 실패 '+failed+'행':'')+
        (done<targets.length?' · 미처리 '+(targets.length-done)+'행':'')});
    } catch(e) {log({error:true,text:(e as Error).message});}
    finally {if(live()){task.current=null;preview?.('');setProgress(undefined);setStopping(false);}}
  }
  return {choice,setChoice,messages,progress,stopping,visible,reset:()=>setVisible(undefined),stop,run};
}

function Elapsed() {
  const [seconds,setSeconds]=useState(0);
  useEffect(()=>{
    const started=Date.now();
    const timer=window.setInterval(()=>setSeconds(Math.floor((Date.now()-started)/1000)),1000);
    return ()=>window.clearInterval(timer);
  },[]);
  return <span className="agent-clock" aria-hidden="true"><Timer size={13}/>{Math.floor(seconds/60)}분 {seconds%60}초</span>;
}

export default function RegistrationAgent({agent,view,disabled,context,read,models,targets,again,editing,saved}:{
  saved:(view:WorkView)=>void;
  agent:ReturnType<typeof useRegistrationAgent>;view:WorkView;disabled:boolean;context:()=>void;read:(target:SourceTarget)=>void;
  models:ModelStatus;targets:WorkRow[];again:boolean;editing:boolean;
}) {
  const [text,setText]=useState('');
  const feed=useRef<HTMLDivElement>(null);
  const input=useRef<HTMLTextAreaElement>(null);
  const follow=useRef(true);
  const [draft,setDraft]=useState('');
  const {messages,progress,stopping}=agent;
  useEffect(()=>{
    if(feed.current && follow.current)feed.current.scrollTop=feed.current.scrollHeight;
  },[messages,draft]);
  const [dialog,ask]=useConfirm();
  const [saving,setSaving]=useState(false);
  async function pin(prompt:string) {
    if(saving || progress || editing || prompt===view.prompt)return;
    if(view.rows.some(r=>r.proposal || r.recommendation_context) && !await ask({
      title:'고정 지시 변경',confirm:'변경 저장',body:'기존 후보는 이전 지시로 표시됩니다. 신청 용어는 유지되고 새 지시는 다음 추천부터 적용됩니다.'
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
    follow.current=true;
    void agent.run(view.rows,text.trim(),setDraft);setText('');
  }
  const sample=view.rows.find(r=>r.proposal) ?? targets[0];
  const example=sample && (sample.line+(sample.proposal?'행의 추천 근거를 알려 줘':'행의 용어를 추천해 줘'));
  const scope=again?'표시된 행 중 편집 가능한 모든 행을 다시 추천합니다.':'표시된 행 중 후보가 없거나 문서·지시가 바뀐 행을 추천합니다.';
  return <aside className="term-agent" aria-label="표준화 도우미">
    {dialog}
    <header><Sparkles size={17}/>표준화 도우미<span className="std-spacer"/>
      <button className="agent-context" disabled={editing || !!progress || saving} onClick={context}
        data-tip="추천에 참고할 업무 자료 선택" aria-label={'맥락 문서 '+view.documents.length+'개 · 업무 자료 선택'}>
        <FileText size={15}/>{view.documents.length?'업무 자료 '+view.documents.length:'자료 선택'}
      </button>
    </header>
    {view.prompt && <div className="agent-pin">
      <details className="agent-trace"><summary>고정 지시 · {view.prompt}</summary><p>{view.prompt}</p>
        <button className="text-button" disabled={!!progress || !!text || saving} onClick={()=>{setText(view.prompt);input.current?.focus();}}>입력창에서 수정</button></details>
      <button className="plain-icon" aria-label="고정 지시 해제" data-tip="고정 지시 해제" disabled={editing || !!progress || saving}
        onClick={()=>pin('')}><PinOff size={15}/></button></div>}
    <div className="agent-feed" ref={feed} role="log" aria-label="작업 대화"
      onScroll={e=>{const n=e.currentTarget;follow.current=n.scrollHeight-n.scrollTop-n.clientHeight<45;}}>
      {!messages.length && <div className="agent-welcome">
        <b>어떤 용어를 검토할까요?</b>
        <span>행 번호와 함께 질문하거나 추천 기준을 적어 보내세요.</span>
        {models.configured && example && <button disabled={disabled} onClick={()=>{setText(example);input.current?.focus();}}>{example}</button>}
        <small>단어·용어 사전은 항상 조회합니다. {view.documents.length?'업무 자료에서 일치하는 구간만 보냅니다.':'업무 자료를 선택하면 원문 인용도 확인할 수 있습니다.'}</small>
      </div>}
      {messages.map((m,i)=><p key={i} className={m.user?'from-user':m.error?'is-error':''}>
        {m.citation && <strong className="agent-verified" data-tip="인용한 글이 제공한 근거에 있는지 확인했습니다."><CheckCheck size={14}/>인용 확인 완료</strong>}
        {m.text}{m.citation && (m.target?<button className="text-button" onClick={()=>read(m.target!)}>{m.citation}</button>:<small>{m.citation}</small>)}</p>)}
      {draft && <div className="agent-draft" aria-live="off"><b>작성 중 · 인용 미확인</b>{draft}</div>}
    </div>
    {progress ? <div className="agent-progress" role="status">
      <div><b>{progress.total ? progress.done+' / '+progress.total+'행' : progress.stage}</b><Elapsed/></div>
      <progress aria-label="추천 진행" max={progress.total || 1} value={progress.total?progress.done:undefined}/>
      {progress.active.map(line=><span key={line}>{line}행 · {progress.steps[line] || '요청 전송 중'}</span>)}
      {stopping && <span>현재 요청이 끝나면 중지합니다.</span>}
    </div> : text.trim() ? <div className="agent-batch"><small>Enter로 이번 요청 보내기</small>
      <button disabled={saving || disabled || text.trim()===view.prompt} onClick={()=>pin(text.trim())}
        data-tip="이 작업의 다음 추천·질문에 계속 적용합니다. 모델을 호출하지 않습니다.">
        <Pin size={14}/>{view.prompt?'고정 지시 교체':'지시 고정'}</button></div> : <div className="agent-batch">
      <button disabled={saving || disabled || !targets.length} data-tip={scope}
        onClick={()=>{follow.current=true;void agent.run(targets);}}>
        <ListPlus size={16}/>{targets.length}개 행 일괄 {again?'재추천':'추천'}</button>
      <small>{again?'편집 가능한 행 전체':'미완료 · 맥락 변경 행'}</small>
    </div>}
    <div className="agent-compose">
      <textarea ref={input} disabled={disabled || saving} aria-label="표준화 도우미에게 요청" rows={2} maxLength={2000} value={text} onChange={e=>setText(e.target.value)}
        placeholder={models.configured?'질문 또는 특정 행 추천 요청':'생성 모델을 연결하면 사용할 수 있어요'} onKeyDown={e=>{
          if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault();send();}
        }}/>
      <div className="agent-tools">
        {!models.configured && (practice?<small>{setupHint}</small>:
          <a className="text-button" href="/?view=models&tab=chat" target="_blank" rel="noreferrer" data-tip={setupHint}>생성 모델 연결하기</a>)}
        <ModelPicker models={models} choice={agent.choice} change={agent.setChoice} disabled={editing || !!progress}/>
        {progress?<button className="button-primary" aria-label="중지" data-tip="진행 중인 요청 후 중지" disabled={stopping} onClick={agent.stop}><Square size={14}/></button>:
          <button className="button-primary" aria-label="요청 보내기" data-tip="요청 보내기 · Shift + Enter로 줄바꿈" disabled={disabled || saving || !text.trim()} onClick={send}><ArrowUp size={18}/></button>}
      </div>
    </div>
  </aside>;
}
