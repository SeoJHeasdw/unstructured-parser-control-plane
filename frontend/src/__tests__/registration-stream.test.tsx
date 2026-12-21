import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import Register from '../standards/StandardsRegister';
import { registrationRequest } from '../standards/stream';
import { useProgress } from '../standards/RecommendationAgent';

const packet=(id:number,event:string,value:unknown)=>'id: '+id+'\r\nevent: '+event+'\r\ndata: '+JSON.stringify(value)+'\r\n\r\n';
const sse=(body:BodyInit)=>new Response(body,{headers:{'Content-Type':'text/event-stream; charset=utf-8'}});
const json=(value:unknown)=>new Response(JSON.stringify(value));

afterEach(()=>{cleanup();vi.unstubAllGlobals();});

it.each([true,false])('인용 대조가 끝날 때까지 초안만 표시하고 실패하면 지운다 · 성공 %s',async valid=>{
  const user=userEvent.setup();
  const encoder=new TextEncoder();
  let stream:ReadableStreamDefaultController<Uint8Array>;
  const body=new ReadableStream<Uint8Array>({start(controller){stream=controller;}});
  const fetch=vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:true,connections:['primary','secondary'].map(key=>({key,model_id:key,label:key,reasoning:'auto'}))});
    if(url.endsWith('/agent'))return sse(body);
    return json({id:7,prompt:'',created:'',documents:[1],rows:[{line:23,column:'EQUIP',state:'missing',name:'',table:'T'}]});
  });
  vi.stubGlobal('fetch',fetch);
  render(<Register active work={7} onNavigate={()=>{}}/>);
  const separator=await screen.findByRole('separator',{name:'대화창 너비'});
  fireEvent.keyDown(separator,{key:'ArrowRight'});
  expect(separator.getAttribute('aria-valuenow')).toBe('384');
  await user.click(screen.getByRole('button',{name:'도우미 접기'}));
  expect(screen.queryByRole('separator',{name:'대화창 너비'})).toBeNull();
  expect(screen.queryByRole('combobox',{name:'생성 모델'})).toBeNull();
  await user.click(screen.getByRole('button',{name:'도우미 열기'}));
  expect(screen.getByRole('separator',{name:'대화창 너비'})).toBe(separator);
  expect(separator.getAttribute('aria-valuenow')).toBe('384');
  fireEvent.keyDown(separator,{key:'Enter'});
  await user.selectOptions(screen.getByLabelText('생성 모델'),'secondary');
  await user.selectOptions(screen.getByLabelText('추론 강도'),'high');
  await user.type(screen.getByLabelText('표준화 도우미에게 요청'),'23행 근거는?{Enter}');
  const sent=JSON.parse(String(fetch.mock.calls.find(([url])=>url.endsWith('/agent'))?.[1]?.body));
  expect(sent).toMatchObject({connection:'secondary',effort:'high',initial:false,lines:[23]});
  expect(sent.stream_key).toMatch(/^[a-f0-9]{32}$/);
  const bytes=encoder.encode(packet(1,'stage','question')+packet(2,'delta','잠정 답변'));
  act(()=>{for(const n of bytes)stream.enqueue(Uint8Array.of(n));});
  await screen.findByText('작성 중 · 인용 미확인');
  expect(screen.getByText('잠정 답변')).toBeTruthy();
  expect(screen.queryByText('인용 확인 완료')).toBeNull();
  act(()=>{
    stream.enqueue(encoder.encode(valid?packet(3,'result',{action:'answer',message:'최종 답변',citation:'문서 1'}):
      packet(3,'failure',{status:422,message:'검증 실패'})));
    stream.close();
  });
  await screen.findByText(valid?'최종 답변':'검증 실패');
  expect(!!screen.queryByText('인용 확인 완료')).toBe(valid);
  expect(screen.queryByText('잠정 답변')).toBeNull();
});

it('끊긴 답변은 같은 키로 GET만 하고 중복 조각을 버린다',async()=>{
  const fetch=vi.fn(async(url:string,init?:RequestInit)=>init?.method==='POST'?
    sse(packet(1,'delta','첫')):sse(packet(1,'delta','첫')+packet(2,'delta','째')+packet(3,'result','완료')));
  vi.stubGlobal('fetch',fetch);
  const delta=vi.fn(),stage=vi.fn();
  const value=await registrationRequest('/work','/agent',{},{choice:{},signal:new AbortController().signal,delta,stage});
  const key=JSON.parse(String(fetch.mock.calls[0][1]?.body)).stream_key;
  expect(value).toBe('완료');
  expect(fetch.mock.calls[1][0]).toBe('/work/streams/'+key+'?after=1');
  expect(delta.mock.calls).toEqual([['첫'],['째']]);
  expect(stage).toHaveBeenCalledWith('연결 복구 중…');
});

it('대량 사건을 받으면 작업표를 갱신하고 탭을 떠나면 구독을 닫는다',async()=>{
  let seq=5;
  class Source extends EventTarget {
    constructor(public url:string){super();sources.push(this);}
    close=vi.fn();
  }
  const sources:Source[]=[];
  vi.stubGlobal('EventSource',Source);
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>url.includes('/events?')?json({events:[]}):json({last_seq:seq})));
  function Live(){
    const {job,events}=useProgress(9);
    return <span>{job?.last_seq} · {events.at(-1)?.kind}</span>;
  }
  const {unmount}=render(<Live/>);
  await waitFor(()=>expect(sources[0]?.url).toContain('/9/stream?after=5'));
  seq=6;
  act(()=>{sources[0].dispatchEvent(new MessageEvent('progress',{data:JSON.stringify([{seq,kind:'done'}])}));});
  await screen.findByText('6 · done');
  unmount();
  expect(sources[0].close).toHaveBeenCalled();
});
