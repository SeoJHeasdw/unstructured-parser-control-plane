import { useEffect, useRef, useState } from 'react';
import { ArrowUp, BookA, BookOpenCheck, CheckCheck, CircleAlert, FileSearch, FileText, ListPlus, LoaderCircle, MessageCircleQuestion, Pin, PinOff, Plug, Search, Sparkles, Square, Timer } from 'lucide-react';
import { toast, useConfirm } from '../ui';
import { AgentHead, Citation, ModelPicker } from './AgentPanel';
import type { ModelChoice, ModelStatus } from './ai';
import { setupHint } from './ai';
import { practice, RequestError } from './api';
import { locked } from './designs';
import type { SourceTarget } from './governance';
import { configureWork, planWork, suggestRow } from './register';
import type { Proposal, WorkRow, WorkView } from './register';
import { phaseOf } from './stream';

type Result = {done:number; reviewed:number; failed:number; left:number; stopped:boolean};
type Message = {context?:string; user?:boolean; text:string; citation?:string; target?:SourceTarget; error?:boolean;
  /** 모델에 보내는 대화에는 text를 쓰고, 화면은 아래 값이 있으면 그것으로 그린다. */
  plan?:{lead:string; queries:string[]; instruction:string}; result?:Result};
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
      const lead=targets.length+'행 · '+(view.documents.length?'업무 자료 '+view.documents.length+'개에서 관련 구간을 찾고 사전을 조회합니다.':'원천 정보와 사전으로 추천합니다.');
      log({text:lead+(queries.length?'\n검색어 · '+queries.join(', '):'')+(plan.instruction?'\n'+plan.instruction:''),
        plan:{lead,queries,instruction:plan.instruction}});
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
      const left=targets.length-done;
      log({text:(current.stop?'중지 · ':'')+'추천 '+(done-failed)+'행 · 자체 검토 '+reviewed+'행'+(failed?' · 후보 없음 또는 실패 '+failed+'행':'')+
        (left?' · 미처리 '+left+'행':''),result:{done:done-failed,reviewed,failed,left,stopped:current.stop}});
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

function Outcome({text,result}:{text:string;result:Result}) {
  const cells:[string,number,string][]=[['추천',result.done,'is-ok'],['자체 검토',result.reviewed,''],['후보 없음·실패',result.failed,'is-warn'],['미처리',result.left,'is-warn']];
  return <div className="agent-result" role="group" aria-label={text}>
    <strong>{result.stopped?<Square size={13} aria-hidden="true"/>:<BookOpenCheck size={15} aria-hidden="true"/>}{result.stopped?'중지했습니다':'추천을 마쳤습니다'}</strong>
    <dl>{cells.filter(([,n],i)=>n || i<2).map(([label,n,tone])=><div key={label} className={n?tone:''}><dt>{label}</dt><dd>{n}<small>행</small></dd></div>)}</dl>
    {!!result.done && <p>작업표에서 후보를 누르면 신청 용어로 들어갑니다.</p>}
  </div>;
}

function Turn({message:m,read}:{message:Message;read:(target:SourceTarget)=>void}) {
  if(m.user)return <p className="from-user">{m.text}</p>;
  if(m.error)return <p className="is-error"><CircleAlert size={14} aria-hidden="true"/><span>{m.text}</span></p>;
  if(m.result)return <Outcome text={m.text} result={m.result}/>;
  if(m.plan)return <div className="agent-plan"><p><Search size={14} aria-hidden="true"/>{m.plan.lead}</p>
    {!!m.plan.queries.length && <ul aria-label="검색어">{m.plan.queries.map(q=><li key={q}>{q}</li>)}</ul>}
    {m.plan.instruction && <small>이번 기준 · {m.plan.instruction}</small>}</div>;
  if(m.citation)return <div className="agent-answer">
    <strong className="agent-verified" data-tip="인용한 글이 제공한 근거에 있는지 확인했습니다."><CheckCheck size={14}/>인용 확인 완료</strong>
    <p>{m.text}</p><Citation text={m.citation} open={m.target && (()=>read(m.target!))}/></div>;
  return <p className="agent-note">{m.text}</p>;
}

const FLOW=[{icon:FileSearch,label:'자료 검색'},{icon:BookA,label:'사전 대조'},{icon:Sparkles,label:'후보·검토'}];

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
  const done=view.rows.find(r=>r.proposal);
  const sample=done ?? targets[0];
  const asks=[sample && (sample.line+(sample.proposal?'행의 추천 근거를 알려 줘':'행의 용어를 추천해 줘')), done && '승인된 용어와 겹치는 행만 보여 줘']
    .filter((item):item is string=>!!item);
  const scope=again?'표시된 행 중 편집 가능한 모든 행을 다시 추천합니다.':'표시된 행 중 후보가 없거나 문서·지시가 바뀐 행을 추천합니다.';
  const column=(line:number)=>view.rows.find(r=>r.line===line)?.column;
  const batch=<button className={messages.length?'agent-batch-button':again?'button-secondary':'button-primary'} disabled={saving || disabled || !targets.length} data-tip={scope}
    onClick={()=>{follow.current=true;void agent.run(targets);}}>
    <ListPlus size={16}/>{targets.length}개 행 일괄 {again?'재추천':'추천'}</button>;
  return <aside className="term-agent" aria-label="표준화 도우미">
    {dialog}
    <AgentHead state={progress?(stopping?'중지하는 중':'작업 중'):models.configured?'대기 중':'모델 연결 필요'} tone={progress?'is-busy':models.configured?'is-ready':'is-off'}/>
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
      onScroll={e=>{const n=e.currentTarget;follow.current=n.scrollHeight-n.scrollTop-n.clientHeight<45;}}>
      {!messages.length && !progress && <div className="agent-welcome">
        <h3>{!targets.length?'어떤 용어를 검토할까요?':again?targets.length+'행의 추천이 준비됐습니다':targets.length+'행이 추천을 기다립니다'}</h3>
        <p>{again?'작업표에서 후보를 누르면 신청 용어로 들어갑니다. 근거가 궁금한 행은 아래에서 물어보세요.':'컬럼의 뜻을 업무 자료에서 찾아 인용하고, 사전과 대조한 용어를 추천합니다.'}</p>
        <div className="agent-task">
          <ol>{FLOW.map(({icon:Icon,label})=><li key={label}><Icon size={16} aria-hidden="true"/>{label}</li>)}</ol>
          {batch}
          <small>{again?'편집 가능한 행 전체를 다시 추천합니다.':'후보가 없거나 자료·지시가 바뀐 행만 추천합니다.'}</small>
        </div>
        {models.configured ? !!asks.length && <div className="agent-asks"><b>물어볼 수 있는 것</b>{asks.map(item=>
          <button key={item} disabled={disabled} onClick={()=>{setText(item);input.current?.focus();}}><MessageCircleQuestion size={15} aria-hidden="true"/>{item}</button>)}</div> :
          <div className="agent-setup"><Plug size={16} aria-hidden="true"/><p><b>생성 모델이 연결되지 않았습니다.</b> 사전값 확인과 직접 입력은 지금도 할 수 있습니다.
            {practice?<small>{setupHint}</small>:<a href="/?view=models&tab=chat" target="_blank" rel="noreferrer" data-tip={setupHint}>생성 모델 연결하기</a>}</p></div>}
      </div>}
      {messages.map((m,i)=><Turn key={i} message={m} read={read}/>)}
      {draft && <div className="agent-draft" aria-live="off"><b>작성 중 · 인용 미확인</b>{draft}</div>}
    </div>
    {progress && <div className="agent-run" role="status">
      <div className="agent-run-head"><LoaderCircle size={15} className="ui-spin" aria-hidden="true"/><b>{progress.total ? progress.done+' / '+progress.total+'행' : progress.stage}</b><Elapsed/></div>
      <progress aria-label="추천 진행" max={progress.total || 1} value={progress.total?progress.done:undefined}/>
      {!!progress.active.length && <ul>{progress.active.map(line=>{
        const step=progress.steps[line] || '요청 전송 중';
        return <li key={line}><code>{column(line)}</code><span>{line}행 · {step}</span>
          <i aria-hidden="true" className={'agent-track is-'+phaseOf(step)}><s/><s/><s/></i></li>;})}</ul>}
      {stopping && <small>현재 요청이 끝나면 중지합니다.</small>}
    </div>}
    {!progress && !!messages.length && !text.trim() && <div className="agent-batch">{batch}<small>{again?'편집 가능한 행 전체':'미완료 · 맥락 변경 행'}</small></div>}
    <div className="agent-compose">
      <textarea ref={input} disabled={disabled || saving} aria-label="표준화 도우미에게 요청" rows={1} maxLength={2000} value={text} onChange={e=>setText(e.target.value)}
        placeholder={models.configured?'행 번호와 함께 묻거나 추천 기준을 적으세요':'생성 모델을 연결하면 사용할 수 있어요'} onKeyDown={e=>{
          if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault();send();}
        }}/>
      <div className="agent-tools">
        <ModelPicker models={models} choice={agent.choice} change={agent.setChoice} disabled={editing || !!progress}/>
        <span className="std-spacer"/>
        {!progress && !!text.trim() && <button className="agent-pin-button" disabled={saving || disabled || text.trim()===view.prompt} onClick={()=>pin(text.trim())}
          data-tip="이 작업의 다음 추천·질문에 계속 적용합니다. 모델을 호출하지 않습니다."><Pin size={14}/>{view.prompt?'고정 지시 교체':'지시 고정'}</button>}
        {progress?<button className="agent-send is-stop" aria-label="중지" data-tip="진행 중인 요청 후 중지" disabled={stopping} onClick={agent.stop}><Square size={12} fill="currentColor"/></button>:
          <button className="agent-send" aria-label="요청 보내기" data-tip="요청 보내기" data-tip-key="Enter" disabled={disabled || saving || !text.trim()} onClick={send}><ArrowUp size={17}/></button>}
      </div>
    </div>
  </aside>;
}
