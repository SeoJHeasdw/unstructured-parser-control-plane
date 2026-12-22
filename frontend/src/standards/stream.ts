import { json, RequestError, standardsUrl } from './api';
import type { ModelChoice } from './ai';

export type LiveRequest = {
  choice:ModelChoice;
  signal:AbortSignal;
  stage:(value:string)=>void;
  delta:(value:string)=>void;
};

const stages:Record<string,string> = {
  combined:'후보 추천과 검토 중',retry_output:'출력 한도를 늘려 한 번 더 요청 중',
  load:'작업표 조회 중', plan:'요청 분석 중', search:'업무 자료 검색 중', dictionary:'사전 조회 중',
  question:'답변 작성 중', verify:'인용 원문 대조 중', standard:'표준 후보 생성 중',
  nonstandard:'업무 표현 생성 중', review:'후보 검토 중',
};

/** 한 행이 지나는 세 단계(조회 → 추천 → 검토) 중 지금 어디인지. 단계 이름이 없으면 아직 시작 전이다. */
const phases:Record<string,number> = {search:1,dictionary:1,combined:2,retry_output:2,standard:2,nonstandard:2,review:3,verify:3};
export const phaseOf = (label:string) => phases[Object.keys(stages).find(key=>stages[key]===label) ?? ''] ?? 0;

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

export async function registrationRequest<T>(root:string,path:string,body:object,live:LiveRequest):Promise<T> {
  const key=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  const {signal,stage,delta}=live;
  let cursor=0, retries=0, started=false, current='응답 대기 중';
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
        if(frame.event==='delta')delta(frame.data);
        if(frame.event==='result')return frame.data as T;
        if(frame.event==='failure')throw new RequestError(frame.data.message,frame.data.status);
      }
    } catch(e) {
      if(signal.aborted || e instanceof RequestError)throw e;
    }
    if(++retries>60)throw new Error('연결을 복구하지 못했습니다. 작업표에서 저장된 행을 확인하세요.');
    stage('연결 복구 중…');
    await new Promise(resolve=>setTimeout(resolve,Math.min(5000,500*2**(retries-1))));
  }
  throw new Error('화면을 닫았습니다.');
}
