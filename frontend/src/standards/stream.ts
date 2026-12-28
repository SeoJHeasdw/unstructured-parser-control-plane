import { json, RequestError, standardsUrl } from './api';
import type { ModelChoice } from './ai';
import type { Proposal } from './register';

/** 모델을 부르기 전에 서버가 확인한 사실. evidence는 찾은 자료 구간, dictionary는 맞은 사전 항목이다. */
export type Found = {kind:'evidence'|'dictionary'; total:number; items:{title?:string;location?:string;source?:number;passage?:number;text?:string;mark?:string;
  name?:string;abbr?:string;term?:boolean}[]};
/** 아직 검사하지 않은 후보 이름. result가 오면 버린다. */
export type Draft = {kind:'standard'|'nonstandard'; name:string};

/** 모델에 보낸 요청 하나의 시간 내역(초). 토큰은 받은 조각으로 어림한 수다. */
export type Spent = {wait:number; thinking:{tokens:number;seconds:number}; answer:{tokens:number;seconds:number}};
/** 모델의 추론 글. spent가 있으면 그 요청은 끝났다. */
export type Thought = {text:string; tokens:number; seconds:number; spent?:Spent};
type ThoughtPart = Pick<Thought,'text'|'tokens'|'seconds'>;
/** 추론 조각을 잇는다. 앞 요청이 끝났으면 새로 시작한다. */
export const think = (prev:Thought|undefined, part:ThoughtPart):Thought => ({...part,text:(prev && !prev.spent ? prev.text : '')+part.text});
export const settled = (prev:Thought|undefined, spent:Spent):Thought => ({text:'',tokens:0,seconds:0,...(prev?.spent ? {} : prev),spent});

export type LiveRequest = {
  choice:ModelChoice;
  signal:AbortSignal;
  stage:(value:string)=>void;
  delta?:(value:string)=>void;
  say?:(value:string)=>void;
  found?:(value:Found)=>void;
  draft?:(value:Draft)=>void;
  thinking?:(value:ThoughtPart)=>void;
  spent?:(value:Spent)=>void;
  /** 모델을 부르기 전에 사전만으로 낸 후보 */
  early?:(value:Proposal)=>void;
};
/** 출력 한도까지 추론만 했다. 다음 행도 같을 수 있다. */
export const outOfRoom = (error:unknown) => error instanceof RequestError && error.detail==='limit';

/** 다시 받기 시작한 단계. 앞서 받은 후보 이름을 버린다. */
export const RETRYING='추론만 하고 답이 없어 한 번 더 받는 중';
export const RETRY_FORMAT='답변 형식을 읽지 못해 후보 하나만 다시 요청하는 중';
/** 담당자가 중지했다. 화면을 닫은 것과 달리 서버의 요청도 멈춘다. */
export const STOPPED='stopped';
const stages:Record<string,string> = {
  load:'작업표를 읽는 중', plan:'요청을 살펴보는 중', search:'업무 자료에서 찾는 중', dictionary:'사전과 맞추는 중', retry_format:RETRY_FORMAT,
  combined:'후보를 쓰는 중', waiting:'모델의 첫 응답을 기다리는 중', retry_thinking:RETRYING, describe:'용어 설명을 쓰는 중', thinking:'모델이 추론하는 중', question:'답을 쓰는 중', verify:'인용을 원문과 대조하는 중',
  standard:'인용할 후보를 쓰는 중', nonstandard:'업무 표현을 쓰는 중', review:'후보를 검토하는 중',
};

async function* frames(body:ReadableStream<Uint8Array>) {
  const reader=body.getReader(), decoder=new TextDecoder();
  let buffer='';
  try {
    while(true) {
      const {value,done}=await reader.read();
      if(done)return;
      buffer+=decoder.decode(value,{stream:true});
      const parts=buffer.split(/\r?\n\r?\n/);
      buffer=parts.pop()!;
      for(const part of parts) {
        if(part.startsWith(':'))continue;
        const fields=Object.fromEntries(part.split(/\r?\n/).map(line=>{
          const cut=line.indexOf(':');
          return [line.slice(0,cut),line.slice(cut+1).trimStart()];
        }));
        yield {id:Number(fields.id),event:fields.event,data:JSON.parse(fields.data)};
      }
    }
  } finally {await reader.cancel().catch(()=>{});}
}

export const pause=(ms:number,signal:AbortSignal)=>new Promise<void>(resolve=>{
  if(signal.aborted)return resolve();
  const timer=setTimeout(done,ms);
  function done(){clearTimeout(timer);signal.removeEventListener('abort',done);resolve();}
  signal.addEventListener('abort',done);
});

export async function registrationRequest<T>(root:string,path:string,body:object,live:LiveRequest):Promise<T> {
  const key=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  const {signal}=live;
  const cancel=()=>{
    if(signal.reason===STOPPED)void fetch(standardsUrl(root+'/streams/'+key),{method:'DELETE',keepalive:true}).catch(()=>{});
  };
  signal.addEventListener('abort',cancel);
  try {return await receive<T>(root,path,body,live,key);}
  finally {signal.removeEventListener('abort',cancel);}
}

async function receive<T>(root:string,path:string,body:object,live:LiveRequest,key:string):Promise<T> {
  const {signal,stage}=live;
  let cursor=0, retries=0, started=false, current='응답을 기다리는 중';
  while(!signal.aborted) {
    const url=started ? root+'/streams/'+key+'?after='+cursor : root+path;
    const init=started ? {} : json('POST',{...body,...live.choice,stream_key:key});
    started=true;
    try {
      const response=await fetch(standardsUrl(url),{...init,signal});
      if([502,503,504].includes(response.status))throw new Error();
      if(!response.ok) {
        const detail=(await response.json().catch(()=>null))?.detail;
        throw new RequestError(typeof detail==='string'?detail:'요청을 처리할 수 없습니다.',response.status);
      }
      if(!response.headers.get('content-type')?.includes('text/event-stream'))return await response.json();
      if(!response.body)throw new Error();
      stage(current);
      for await(const frame of frames(response.body)) {
        if(frame.id<=cursor)continue;
        if(frame.id!==cursor+1)throw new Error();
        cursor=frame.id;retries=0;
        if(frame.event==='stage')stage(current=stages[frame.data] ?? '처리 중');
        if(frame.event==='delta')live.delta?.(frame.data);
        if(frame.event==='say')live.say?.(frame.data);
        if(frame.event==='found')live.found?.(frame.data);
        if(frame.event==='draft')live.draft?.(frame.data);
        if(frame.event==='thinking')live.thinking?.(frame.data);
        if(frame.event==='spent')live.spent?.(frame.data);
        if(frame.event==='early')live.early?.(frame.data);
        if(frame.event==='result')return frame.data as T;
        if(frame.event==='failure')throw new RequestError(frame.data.message,frame.data.status,frame.data.code);
      }
    } catch(e) {
      if(signal.aborted || e instanceof RequestError)throw e;
    }
    if(++retries>60)throw new Error('연결을 복구하지 못했습니다. 작업표에서 저장된 행을 확인하세요.');
    stage('연결을 복구하는 중');
    await pause(Math.min(5000,500*2**(retries-1)),signal);
  }
  throw new Error('화면을 닫았습니다.');
}
