import { useEffect, useRef, useState } from 'react';
import { Send } from 'lucide-react';
import { Modal } from '../ui';
import { practice, RequestError } from './api';
import type { SourceTarget } from './governance';
import * as api from './recommendations';

export type Command = {path:string;title:string;revision:number;data?:object;risk?:boolean;description?:string};
type Ask = {question:string;answer:api.Answer};
const budgetLabels = {attempts:'전송 횟수',request_bytes:'요청 바이트',seconds:'실행 초'};
const limits = Object.keys(budgetLabels) as (keyof api.Budget)[];

export function CommandDialog({job,command,close,refresh}:{job:api.Detail;command:Command;close:()=>void;refresh:()=>void}) {
  const [budget,setBudget]=useState(job.budget);
  const [confirmed,setConfirmed]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [key,setKey]=useState(api.key);
  const cancel=command.path==='cancel';
  async function run() {
    setBusy(true);setError('');
    try {
      await api.post(job.id,command.path,{job_revision:command.revision,request_key:key,...command.data,
        ...(!cancel && {budget}),...(command.risk && {confirm_delivery_risk:confirmed})});
      close();
    } catch(e) {setError((e as Error).message);setBusy(false);}
    finally {refresh();}
  }
  return <Modal open title={command.title} subtitle={command.description}
    onClose={()=>{if(!busy)close();}} footer={<div className="std-dialog-foot">
      {error && <p role="alert" className="std-error">{error}</p>}<span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>돌아가기</button>
      <button className={'button-primary'+(cancel?' gov-danger':'')} disabled={busy || (command.risk && !confirmed) ||
        Object.values(budget).some(v=>v!==undefined && (!Number.isSafeInteger(v)||v<1))} onClick={run}>{command.title}</button>
    </div>}>
    {cancel ? <p>남은 실행을 취소합니다. 완료한 결과는 남으며 이미 전송한 요청의 비용은 취소되지 않습니다.</p> :
      <div className="bulk-review">
        {command.path==='start' && <p>{job.target}행 · 문서 {job.documents.length}개 · 예상 {job.estimate.logical_calls_before_retries}회 (재시도 제외)</p>}
        <p>서버가 작업을 이어갑니다. 탭을 닫아도 실행되며 재전송 시 비용이 추가될 수 있습니다.</p>
        <fieldset className="bulk-fields gov-form" disabled={busy}>
          <legend>작업 전체 한도 · 비우면 기존 한도 유지</legend>
          {limits.map(k=><label key={k}>{budgetLabels[k]} · 현재 {Math.ceil(job.usage[k]).toLocaleString()}
            <input type="number" min={1} value={budget[k] ?? ''} placeholder={String(job.budget[k] ?? '미설정')}
              onChange={e=>{setKey(api.key());setBudget({...budget,[k]:e.target.value ? Number(e.target.value):undefined});}}/></label>)}
        </fieldset>
        {command.risk && <label className="std-check"><input type="checkbox" checked={confirmed} disabled={busy}
          onChange={e=>setConfirmed(e.target.checked)}/>전송 여부가 불분명합니다. 중복 전송과 추가 비용 가능성을 확인했습니다.</label>}
      </div>}
  </Modal>;
}

const active = (status:string)=>['queued','running','pausing'].includes(status);
export function useProgress(id:number) {
  const [job,setJob]=useState<api.Detail>();
  const [events,setEvents]=useState<api.Event[]>([]);
  const [error,setError]=useState('');
  const [revision,setRevision]=useState(0);
  const refresh=()=>setRevision(n=>n+1);
  useEffect(()=>{
    let live=true, cursor=0, timer:number;
    async function update(initial:boolean) {
      try {
        let data=initial ? await api.view(id) : undefined;
        if(!live)return;
        if(data) cursor=Math.max(0,data.last_seq-12);
        let batch=await api.events(id,cursor);
        if(!live)return;
        if(batch.events.length || initial) {
          const gap=batch.events.some((event,i)=>event.seq!==cursor+i+1);
          if(!data || batch.after>data.last_seq || gap) {
            data=await api.view(id);
          }
          if(!live)return;
          if(gap || data.last_seq>batch.after) batch=await api.events(id,Math.max(0,data.last_seq-12));
          if(!live)return;
          cursor=Math.min(data.last_seq,batch.after);
          setEvents(old=>[...(initial || gap?[]:old.filter(e=>e.seq<(batch.events[0]?.seq ?? Infinity))),...batch.events.filter(e=>e.seq<=cursor)].slice(-12));
          setJob(data);
        }
        setError('');
        if(!data || active(data.status)) timer=window.setTimeout(()=>update(false),1200);
      } catch(e) {
        if(!live)return;
        setError((e as Error).message);
        if(!(e instanceof RequestError && e.status<500))timer=window.setTimeout(()=>update(true),3000);
      }
    }
    void update(true);
    window.addEventListener('focus',refresh);window.addEventListener('online',refresh);
    return ()=>{live=false;clearTimeout(timer);window.removeEventListener('focus',refresh);window.removeEventListener('online',refresh);};
  },[id,revision]);
  return {job,events,error,refresh};
}

type Props = {
  job:api.Detail; events:api.Event[]; lines:number[]; filter:(value:string)=>void;
  command:(c:Command)=>void; read:(target:SourceTarget)=>void; open:(line:number)=>void;
};
export function RecommendationAgent({job,events,lines,filter,command,read,open}:Props) {
  const [text,setText]=useState('');
  const [history,setHistory]=useState<Ask[]>([]);
  const [busy,setBusy]=useState(false);
  const feed=useRef<HTMLDivElement>(null);
  useEffect(()=>{if(feed.current)feed.current.scrollTop=feed.current.scrollHeight;},[history]);
  async function ask() {
    const question=text.trim();
    if(!question || busy)return;
    setBusy(true);setText('');
    try {
      const explicit=/\d+\s*(행|번)/.test(question);
      const answer=await api.message(job.id,question,explicit?[]:lines);
      setHistory(old=>[...old,{question,answer}]);
      if(answer.action==='filter')filter(answer.filter);
    } catch(e) {
      setHistory(old=>[...old,{question,answer:{action:'clarify',message:(e as Error).message}}]);
    } finally {setBusy(false);}
  }
  const done=job.counts.completed || 0;
  const last=events.at(-1);
  return <aside className="term-agent bulk-agent" aria-label="대량 표준화 도우미">
    <header>표준화 도우미</header>
    <div className="agent-progress">
      <b>{done} / {job.target}행 완료 · 진행 {job.counts.running || 0} · 대기 {job.counts.queued || 0}</b>
      <progress aria-label="추천 완료" max={job.target} value={done}/>
      <span>{job.usage.attempts.toLocaleString()}회 전송 · 응답 대기 {job.usage.reserved}회 · {Math.floor(job.usage.seconds)}초</span>
      {limits.map(k=>job.remaining[k]!==undefined && <small key={k}>남은 {budgetLabels[k]} {Math.floor(job.remaining[k]!).toLocaleString()}</small>)}
    </div>
    <details className="agent-trace"><summary>묶음 {job.groups}개 · 사용량과 지시</summary>
      <p>입력 {job.usage.request_bytes.toLocaleString()}바이트 · 입력 / 출력 토큰 {job.usage.prompt_tokens ?? '미확인'} / {job.usage.completion_tokens ?? '미확인'}</p>
      <p>담당자 지시 · {job.prompt || '없음'}</p>
      {job.group_scopes.map((g,i)=><p key={g.group_id}>#{g.group_id} {g.area} {g.table} · {job.progress[i]?.done}/{job.progress[i]?.total} · 자료 {g.documents.join(', ') || '없음'}</p>)}
    </details>
    <details className="agent-trace"><summary>작업 기록 {last && '· #'+last.seq+' '+api.label(last.kind)}</summary>
      {events.map(e=><p key={e.seq}>#{e.seq} {e.group_id && '묶음 '+e.group_id} {e.line ? e.line+'행':''} {api.label(e.stage)} {api.label(e.kind)} {api.label(e.reason)}</p>)}
    </details>
    <div className="agent-feed" ref={feed} aria-label="현재 탭 대화">
      {!history.length && <p>원천 행 번호로 질문하거나, 체크한 행에 추가 지시를 적으세요. 재추천 전에 대상과 예상 전송 횟수를 확인할 수 있습니다.</p>}
      {history.map(({question,answer},i)=><div key={i}>
        <p className="from-user">{question}</p>
        <p>{answer.message}</p>
        {answer.action==='answer' && answer.rows.map(row=><div key={row.line} className="bulk-answer">
          <button className="text-button" onClick={()=>open(row.line)}>{row.line}행 · {row.path}</button>
          {[...row.standard,...row.nonstandard].map((c,n)=><div key={n}>
            <b>{c.target?'원문 인용':'AI 추정'} · {c.name}</b>
            {c.definition} {c.reason}
            {c.target && <button className="text-button" onClick={()=>read(c.target!)}>{c.citation}</button>}
          </div>)}
          <small>AI 검토 · {row.review}</small>
        </div>)}
        {answer.action==='suggest' && <div className="bulk-answer">
          <b>{answer.rows.length}행 · 최대 {answer.estimate}회 (재시도 제외)</b>
          {answer.rows.map(r=><small key={r.line}>{r.line}행 · {r.path} {r.applied_version && '· 적용값 유지'}</small>)}
          <button className="button-secondary" disabled={practice || job.job_revision!==answer.job_revision}
            onClick={()=>command({title:'재추천 실행',path:'resuggest',revision:answer.job_revision,
              description:question+' · '+answer.rows.length+'행 · 최대 '+answer.estimate+'회',
              data:{message:question,lines:answer.rows.map(r=>r.line),scope_digest:answer.scope_digest}})}>
            {job.job_revision!==answer.job_revision?'판 변경 · 다시 질문하세요':'재추천 확인'}</button>
        </div>}
      </div>)}
    </div>
    <small>대화는 이 화면을 떠나면 사라집니다. 실행한 지시는 공유됩니다.</small>
    <div className="agent-compose">
      <textarea aria-label="작업 질문 또는 추가 지시" placeholder={'중복만 보여 줘\n'+(lines.length?lines.length+'행 선택 · 다시 추천':'행 번호를 적고 추천 이유 묻기')}
        value={text} maxLength={2000} onChange={e=>setText(e.target.value)}
        onKeyDown={e=>{if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing){e.preventDefault();void ask();}}}/>
      <button className="button-primary" aria-label="질문 보내기" disabled={!text.trim() || busy} onClick={ask}><Send size={16}/></button>
    </div>
  </aside>;
}
