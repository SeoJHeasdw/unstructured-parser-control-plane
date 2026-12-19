import { useEffect, useRef, useState } from 'react';
import { ArrowUp, FileText, Sparkles, Square } from 'lucide-react';
import { RequestError } from './api';
import { locked } from './designs';
import type { SourceTarget } from './governance';
import { planWork, suggestRow } from './register';
import type { Proposal, WorkRow, WorkView } from './register';

type Message = {user?:boolean; text:string; citation?:string; target?:SourceTarget; error?:boolean};
type Progress = {done:number; total:number; active:number[]; waiting:number[]; stage:string};

export function useRegistrationAgent(view:WorkView|undefined, active:boolean, update:(line:number, proposal:Proposal)=>void) {
  const [messages,setMessages] = useState<Message[]>([]);
  const [progress,setProgress] = useState<Progress>();
  const [stopping,setStopping] = useState(false);
  const [visible,setVisible] = useState<number[]>();
  const task = useRef<{stop:boolean} | null>(null);
  useEffect(()=>{
    setMessages([]); setProgress(undefined); setVisible(undefined); setStopping(false);
    return ()=>{task.current=null;};
  },[view?.id,active]);
  function stop() {
    if(task.current) {task.current.stop=true;setStopping(true);}
  }
  async function run(rows:WorkRow[], request?:string) {
    if(!view || !rows.length || task.current) return;
    const current={stop:false};
    task.current=current;
    const live=()=>task.current===current;
    const log=(message:Message)=>{if(live()) setMessages(prev=>[...prev,message]);};
    const text=request || (rows.length===1 ? rows[0].line+'행' : rows.length+'행')+'의 용어를 추천하고 검토해 주세요.';
    const history=messages.slice(-10).map(m=>(m.user?'담당자':'도우미')+' · '+m.text).join('\n').slice(-4000);
    log({user:true,text});
    setStopping(false);
    setProgress({stage:request?'요청 분석 및 근거 조회':'행별 검색어 선정',total:0,done:0,active:[],waiting:rows.map(r=>r.line)});
    try {
      const plan=await planWork(view.id,text,history,rows.map(r=>r.line),!request);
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
      log({text:targets.length+'행 · 선택 문서 '+view.documents.length+'개와 사전을 조회합니다.'+
        (queries.length?'\n검색어 · '+queries.join(', '):'')+(plan.instruction?'\n'+plan.instruction:'')});
      const instruction=[request,plan.instruction].filter(Boolean).join('\n');
      let next=0,done=0,failed=0,reviewed=0,hits=0,matches=0;
      const running=new Set<number>();
      const report=()=>{if(live()) setProgress({stage:'자료 검색 · 사전 대조 · 추천 및 자체 검토',total:targets.length,done,active:[...running],waiting:targets.slice(next).map(r=>r.line)});};
      async function worker() {
        while(live() && !current.stop && next<targets.length) {
          const row=targets[next++];
          running.add(row.line); report();
          try {
            const result=await suggestRow(view!.id,row,plan.queries[row.line] ?? [],instruction);
            if(!live()) return;
            update(row.line,result);
            hits+=result.hits ?? 0;
            matches+=result.matches ?? 0;
            if(result.review) reviewed++;
            if((done===0 || (done+1)%10===0) && targets.length>1 && result.hits!==undefined) {
              log({text:(done+1)+'행 처리 · 관련 구간 '+hits+'곳, 사전 일치 '+matches+'건을 찾았습니다. 완료된 행부터 검토할 수 있습니다.'});
            }
            if(!result.standard.length && !result.nonstandard.length) {
              failed++;
              log({error:true,text:row.line+'행 · '+Object.values(result.errors).join(' ')});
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
    finally {if(live()){task.current=null;setProgress(undefined);setStopping(false);}}
  }
  function duplicates() {
    const matches=(view?.rows ?? []).filter(r=>r.compare?.length ||
      [...(r.proposal?.standard ?? []),...(r.proposal?.nonstandard ?? [])].some(c=>c.compare?.length));
    setVisible(matches.map(r=>r.line));
    setMessages(prev=>[...prev,{user:true,text:'사전 중복 후보만 보기'},{text:'승인 용어와 이름 또는 약어가 같은 행이 '+matches.length+'개 있습니다.'}]);
  }
  return {messages,progress,stopping,visible,duplicates,reset:()=>setVisible(undefined),stop,run};
}

function Elapsed() {
  const [seconds,setSeconds]=useState(0);
  useEffect(()=>{
    const started=Date.now();
    const timer=window.setInterval(()=>setSeconds(Math.floor((Date.now()-started)/1000)),1000);
    return ()=>window.clearInterval(timer);
  },[]);
  return <span aria-hidden="true">{Math.floor(seconds/60)}분 {seconds%60}초 경과</span>;
}

export default function RegistrationAgent({agent,view,disabled,context,read}:{
  agent:ReturnType<typeof useRegistrationAgent>;view:WorkView;disabled:boolean;context:()=>void;read:(target:SourceTarget)=>void;
}) {
  const [text,setText]=useState('');
  const feed=useRef<HTMLDivElement>(null);
  const {messages,progress,stopping}=agent;
  useEffect(()=>{if(feed.current) feed.current.scrollTop=feed.current.scrollHeight;},[messages]);
  function send() {
    if(!text.trim() || disabled || progress) return;
    void agent.run(view.rows,text.trim());setText('');
  }
  return <aside className="term-agent" aria-label="표준화 도우미">
    <header><Sparkles size={16}/>표준화 도우미</header>
    <button className="button-secondary" disabled={!!progress} onClick={context}><FileText size={15}/>맥락 문서 {view.documents.length}개 · 지시 {view.prompt?'있음':'없음'}</button>
    <div className="agent-feed" ref={feed} role="log" aria-label="작업 대화">
      {view.prompt && <p className="agent-prompt"><b>기본 지시</b>{view.prompt}</p>}
      {!messages.length && <p>선택 문서와 사전을 찾아 용어를 추천합니다. 추천 근거를 묻거나 특정 행만 다시 검토할 수 있습니다.</p>}
      {messages.map((m,i)=><p key={i} className={m.user?'from-user':m.error?'is-error':''}>
        {m.text}{m.citation && (m.target?<button className="text-button" onClick={()=>read(m.target!)}>{m.citation}</button>:<small>{m.citation}</small>)}</p>)}
    </div>
    {progress && <div className="agent-progress" role="status">
      <b>{progress.total ? progress.done+' / '+progress.total+'행' : '요청 처리 중'}</b>
      <progress max={progress.total || 1} value={progress.total?progress.done:undefined}/>
      {stopping?'현재 요청이 끝나면 중지합니다.':progress.stage}
      {!!progress.active.length && <span>진행 중 · {progress.active.join(', ')}행</span>}
      <button className="text-button" disabled={stopping} onClick={agent.stop}><Square size={12}/>중지</button>
    </div>}
    <div className="agent-compose">
      <button className="text-button" disabled={!!progress} onClick={agent.duplicates}>사전 중복 후보만 보기</button>
      <textarea disabled={disabled} aria-label="표준화 도우미에게 요청" rows={3} maxLength={2000} value={text} onChange={e=>setText(e.target.value)}
        placeholder="행 번호와 함께 질문하거나 다시 추천할 기준을 적으세요." onKeyDown={e=>{
          if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault();send();}
        }}/>
      <button className="button-primary" aria-label="요청 보내기" disabled={disabled || !!progress || !text.trim()} onClick={send}><ArrowUp size={16}/></button>
    </div>
  </aside>;
}
