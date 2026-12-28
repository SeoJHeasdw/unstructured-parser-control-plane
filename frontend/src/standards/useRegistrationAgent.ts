import { useEffect, useRef, useState } from 'react';
import { RequestError } from './api';
import { thorough } from './ai';
import type { ModelChoice, ModelStatus } from './ai';
import { locked } from './designs';
import type { SourceTarget } from './governance';
import { planWork, suggestRow } from './register';
import type { Candidate, Proposal, WorkRow, WorkView } from './register';
import { outOfRoom, pause, RETRY_FORMAT, RETRYING, settled, STOPPED, think } from './stream';
import type { Draft, Found, Thought } from './stream';

/** 이만큼 잇따라 연결에 실패하면 나머지 행을 보내지 않고 멈춘다. */
const GIVE_UP = 3;
/** 이만큼 잇따라 추론에 한도를 다 쓰면 멈춘다. 한 행에 몇 분씩 걸리고 다음 행도 같기 쉽다. */
const NO_ANSWER = 2;

export type Basis = 'cited' | 'term' | 'words' | 'ai';
export type RowRun = {
  line:number; column:string; state:'waiting'|'active'|'done'|'empty'|'failed'|'review'; step:string;
  evidence?:Found; dictionary?:Found; drafts:Draft[]; pick?:{name:string;from:Basis;overlap:boolean}; note?:string;
  thought?:Thought; early?:Proposal;
};
/** 끝난 뒤 이어서 할 일. lines만 있으면 작업표를 그 행으로 좁히고, run이면 그 행을 추천한다. */
export type Offer = {label:string; lines:number[]; run?:boolean};
/** 요청 하나와 그에 대한 도우미의 말·기록·답 */
export type Turn = {
  id:number; context?:string; user:string; say:string; step:string; state:'running'|'done'|'stopped'|'failed'; started:number; ended?:number;
  rows:RowRun[]; sources?:Found; queries:string[]; instruction:string;
  answer:string; verified?:boolean; citation?:string; target?:SourceTarget; closing:string; offers:Offer[]; error:string; thought?:Thought;
};

const names = (items:string[], unit='행') => items.slice(0,3).join(', ')+(items.length>3?' 외 '+(items.length-3)+unit:'');

/** 여는 말: 이번에 볼 테이블과 참고할 자료. 모델을 부르지 않고 작업표에서 읽는다. */
export function opening(targets:WorkRow[], view:Pick<WorkView,'documents'|'prompt'>) {
  const tables = new Map<string,number>();
  for (const row of targets) tables.set(row.table || '테이블 미지정', (tables.get(row.table || '테이블 미지정') ?? 0)+1);
  const scope = targets.length===1 ? targets[0].column+'의' :
    names([...tables].map(([table,count])=>table+' '+count+'행'),'개 테이블')+'의';
  return scope+' 뜻을 찾아보겠습니다. '+(view.documents.length ? '업무 자료 '+view.documents.length+'개를 먼저 읽고 단어·용어 사전과 맞춥니다.' :
    '고른 업무 자료가 없어 원천 정보와 사전에서 단서를 찾습니다.')+(view.prompt ? ' 고정한 지시도 반영합니다.' : '');
}

const best = (result:Proposal):Candidate|undefined => result.standard[0] ?? result.dictionary?.[0] ?? result.nonstandard[0];
const basisOf = (item:Candidate):Basis => item.target ? 'cited' : item.origin==='standard' || item.basis==='용어 사전' ? 'term' : item.origin==='dictionary' ? 'words' : 'ai';
/** 승인된 용어 사전에 이미 있는 이름인가. 단어를 조합하거나 새로 지은 이름은 아니다. */
export const existing = (item:Candidate) => item.origin==='standard' || item.basis==='용어 사전';

const ONE:Record<Basis,string> = {
  cited:'업무 자료의 문장을 인용했습니다.', term:'승인된 용어 사전에 있는 이름입니다.', words:'표준 단어를 조합한 이름입니다.',
  ai:'인용할 자료가 없어 추정한 표현입니다. 뜻을 확인해 주세요.',
};

/** 마무리 말: 받은 결과를 세어 무엇이 확실하고 어디를 봐야 하는지 적는다. */
export function wrapUp(rows:RowRun[], stopped:boolean) {
  const of = (...from:Basis[]) => rows.filter(r=>r.pick && from.includes(r.pick.from));
  const picked=rows.filter(r=>r.pick), missed=rows.filter(r=>r.state==='empty'), failed=rows.filter(r=>r.state==='failed'), left=rows.filter(r=>r.state==='waiting');
  const review=rows.filter(r=>r.state==='review');
  const cited=of('cited'), dictionary=of('term','words'), guessed=of('ai');
  const text:string[]=[];
  if(stopped)text.push('멈췄습니다. '+(rows.length-left.length-failed.length)+'행을 마쳤고 '+left.length+'행이 남았습니다.');
  if(rows.length===1 && picked[0]?.pick)text.push('첫 후보는 ‘'+picked[0].pick.name+'’입니다. '+ONE[picked[0].pick.from]);
  else if(picked.length) {
    if(!stopped)text.push(picked.length===rows.length ? rows.length+'행 모두 후보를 냈습니다.' : rows.length+'행 중 '+picked.length+'행에 후보를 냈습니다.');
    const kinds=[cited.length && '문서 인용 '+cited.length+'행',dictionary.length && '사전 값 '+dictionary.length+'행',guessed.length && '추정 '+guessed.length+'행'].filter(Boolean);
    text.push(kinds.length>1 ? kinds.join(', ')+'입니다.' : (stopped ? '후보를 낸 '+picked.length+'행은 ' : '')+(picked.length>1 && (stopped || picked.length<rows.length) ? '모두 ' : '')+(cited.length ? '업무 자료의 문장을 인용했습니다.' :
      dictionary.length ? '사전으로 확인한 이름입니다.' : '인용할 자료가 없어 추정한 표현이니 뜻을 확인해 주세요.'));
  }
  if(missed.length)text.push('단서가 부족한 행은 '+names(missed.map(r=>r.column))+'입니다. 원천 설명이나 업무 자료를 더하면 다시 찾을 수 있습니다.');
  if(review.length)text.push(names(review.map(r=>r.column))+'의 모델 답변을 두 번 모두 읽지 못했습니다. '+
    (review.some(r=>r.early?.dictionary?.length)?'사전 후보를 확인하거나 확정 용어를 직접 입력하세요.':'확정 용어를 직접 입력하거나 단서를 추가해 주세요.'));
  if(failed.length)text.push('처리하지 못한 행은 '+names(failed.map(r=>r.column))+'입니다. '+(failed[0].note ?? ''));
  const overlap=picked.filter(r=>r.pick!.overlap);
  if(rows.length>1 && overlap.length)text.push('승인된 용어와 겹치는 행이 '+overlap.length+'개 있어 비교해 보는 편이 좋습니다.');
  const lines=(items:RowRun[])=>items.map(r=>r.line);
  const offers:Offer[]=[];
  const rest=[...left,...failed];
  if(left.length)offers.push({label:'남은 '+rest.length+'행 이어서 추천',lines:lines(rest),run:true});
  if(failed.length && !left.length)offers.push({label:'실패한 '+failed.length+'행 다시 추천',lines:lines(failed),run:true});
  if(review.length)offers.push({label:'직접 확인 '+review.length+'행 보기',lines:lines(review)});
  if(rows.length>1)for(const [label,items] of [['문서 인용',cited],['추정',guessed],['단서 부족',missed]] as const)
    if(items.length && items.length<rows.length)offers.push({label:label+' '+items.length+'행 보기',lines:lines(items)});
  return {closing:text.join(' ').trim(),offers:offers.slice(0,3)};
}

export function useRegistrationAgent(view:WorkView|undefined, active:boolean, models:ModelStatus, update:(line:number, proposal:Proposal)=>void) {
  const [turns,setTurns] = useState<Turn[]>([]);
  const [visible,setVisible] = useState<number[]>();
  const [picked,setChoice]=useState<ModelChoice>({});
  const choice=thorough(models,picked);
  const task = useRef<{stop:boolean;controller:AbortController} | null>(null);
  const latest=useRef(view), serial=useRef(0);
  latest.current=view;
  useEffect(()=>{
    setTurns([]); setVisible(undefined); setChoice({});
    return ()=>{task.current?.controller.abort();task.current=null;};
  },[view?.id,active]);
  function stop() {
    if(task.current) {task.current.stop=true;task.current.controller.abort(STOPPED);}
  }
  async function run(rows:WorkRow[], request?:string) {
    if(!view || !rows.length || task.current) return;
    const current={stop:false,controller:new AbortController()};
    task.current=current;
    const live=()=>task.current===current;
    const user=request || (rows.length===1 ? rows[0].line+'행' : rows.length+'개 행')+'의 용어를 추천하고 검토해 주세요.';
    const history=turns.filter(t=>t.state!=='failed' && t.context===view.context).slice(-5)
      .flatMap(t=>['담당자 · '+t.user,(t.answer || t.closing) && '도우미 · '+(t.answer || t.closing)]).filter(Boolean).join('\n').slice(-4000);
    const turn:Turn={id:++serial.current,context:view.context,user,say:request?'':opening(rows,view),step:'요청을 보내는 중',state:'running',started:Date.now(),
      rows:[],queries:[],instruction:'',answer:'',closing:'',offers:[],error:''};
    const patch=(change:Partial<Turn>|((turn:Turn)=>Partial<Turn>))=>{
      if(live())setTurns(prev=>prev.map(t=>t.id===turn.id?{...t,...(typeof change==='function'?change(t):change)}:t));
    };
    const patchRow=(line:number,change:(row:RowRun)=>Partial<RowRun>)=>patch(t=>({rows:t.rows.map(r=>r.line===line?{...r,...change(r)}:r)}));
    const end=(change:Partial<Turn>)=>patch({state:'done',ended:Date.now(),step:'',...change});
    setTurns(prev=>[...prev,turn]);
    const signal=current.controller.signal, options={choice,signal};
    try {
      const plan=await planWork(view.id,user,history,rows.map(r=>r.line),!request,{...options,
        stage:step=>patch({step}),say:say=>patch({say}),found:sources=>patch({sources}),
        thinking:part=>patch(t=>({thought:think(t.thought,part)})),spent:value=>patch(t=>({thought:settled(t.thought,value)})),
        delta:value=>patch(t=>({answer:t.answer+value}))},view.context);
      if(!live()) return;
      if(current.stop) {end({state:'stopped',answer:'',closing:'멈췄습니다.'});return;}
      if(plan.action==='answer') {
        end({answer:plan.message,verified:!!plan.citation,citation:plan.citation,target:plan.target});
        return;
      }
      if(plan.action==='filter') {
        if(!plan.lines.length) {end({closing:plan.message});return;}
        setVisible(plan.lines); end({closing:plan.message+' 작업표에는 그 행만 표시했습니다.'}); return;
      }
      const targets=(latest.current?.rows ?? rows).filter(r=>plan.lines.includes(r.line) && !locked(r));
      if(!targets.length) {end({closing:'추천할 수 있는 행이 없습니다.'});return;}
      setVisible(undefined);
      const queries=[...new Set(Object.values(plan.queries).flat())].slice(0,6);
      const log=new Map<number,RowRun>(targets.map(r=>[r.line,{line:r.line,column:r.column,state:'waiting',step:'',drafts:[]}]));
      patch(t=>({say:t.say || opening(targets,view),queries,instruction:plan.instruction,step:'',rows:[...log.values()]}));
      const settle=(line:number,change:Partial<RowRun>)=>{log.set(line,{...log.get(line)!,...change});patchRow(line,()=>change);};
      const instruction=[...new Set([request,plan.instruction].filter(Boolean))].join('\n');
      const queue=[...targets], again=new Set<number>();
      let limit=2, running=0, missed=0, silent=0;
      async function worker() {
        running++;
        while(live() && !current.stop && queue.length && running<=limit) {
          const row=queue.shift()!;
          let early:Proposal|undefined;
          settle(row.line,{state:'active',step:'요청을 보내는 중'});
          try {
            const result=await suggestRow(view!.id,row,plan.queries[row.line] ?? [],instruction,{...options,
              stage:step=>patchRow(row.line,()=>step===RETRYING || step===RETRY_FORMAT?{step,drafts:[]}:{step}),
              found:value=>patchRow(row.line,()=>({[value.kind]:value})),
              thinking:part=>patchRow(row.line,r=>({thought:think(r.thought,part)})),
              spent:value=>patchRow(row.line,r=>({thought:settled(r.thought,value)})),
              early:value=>{early=value;patchRow(row.line,()=>({early:value}));},
              draft:value=>patchRow(row.line,r=>({drafts:[...r.drafts,value]}))},view!.context);
            if(!live()) return;
            missed=silent=0;
            update(row.line,result);
            const item=best(result);
            settle(row.line,item ? {state:'done',pick:{name:item.name,from:basisOf(item),overlap:!existing(item) && !!item.compare?.length},
              note:result.errors.review} : {state:'empty',note:result.errors.nonstandard || '맞는 표준 용어나 추천 단서가 부족합니다.'});
          } catch(e) {
            if(signal.aborted) {settle(row.line,{state:'waiting',step:'',drafts:[]});break;}
            const status=e instanceof RequestError ? e.status : 0;
            // 502는 게이트웨이와의 연결 실패다. 한 번에 하나씩 보내고 이 행은 맨 뒤에서 한 번 더 한다.
            if(status===502) {
              limit=1;
              if(++missed>=GIVE_UP)current.stop=true;
              else if(!again.has(row.line)) {
                again.add(row.line);queue.push(row);
                settle(row.line,{state:'waiting',step:'',drafts:[]});
                await pause(1000*missed,signal);
                continue;
              }
            } else if(status!==422 || outOfRoom(e) && ++silent>=NO_ANSWER) current.stop=true;
            const before=latest.current?.rows.find(r=>r.line===row.line)?.proposal;
            const formatError=e instanceof RequestError && e.detail==='format';
            if(status!==409 && early && (early.dictionary?.length || formatError) && (!before || before.context!==early.context || before.errors.model))
              update(row.line,{...early,at:'',format_error:formatError,errors:{model:(e as Error).message}});
            settle(row.line,{state:formatError?'review':'failed',drafts:[],early,note:(e as Error).message});
          }
        }
        running--;
      }
      await Promise.all([worker(),worker()]);
      const rest=[...log.values()];
      const stopped=current.stop && rest.some(r=>r.state==='waiting');
      end({state:stopped?'stopped':'done',...wrapUp(rest,stopped)});
    } catch(e) {
      if(signal.aborted)end({state:'stopped',answer:'',closing:'멈췄습니다.'});
      else end({state:'failed',answer:'',error:(e as Error).message});
    }
    finally {if(live())task.current=null;}
  }
  const last=turns.at(-1);
  const progress=last?.state==='running' ? last : undefined;
  return {choice,setChoice,turns,progress,visible,show:setVisible,reset:()=>setVisible(undefined),stop,run};
}
