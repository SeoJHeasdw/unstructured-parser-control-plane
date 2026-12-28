import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
  expect(screen.queryByRole('button',{name:'도우미 접기'})).toBeNull();
  const reopen=screen.getByRole('button',{name:'표준화 도우미 열기'});
  expect(document.activeElement).toBe(reopen);
  await user.click(reopen);
  expect(document.activeElement).toBe(within(screen.getByRole('complementary',{name:'표준화 도우미'})).getByRole('button',{name:'도우미 접기'}));
  expect(screen.queryByRole('button',{name:'표준화 도우미 열기'})).toBeNull();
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
  await screen.findByText('작성 중, 인용 확인 전');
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
  expect(stage).toHaveBeenCalledWith('연결을 복구하는 중');
});

const candidate=(name:string,origin='standard')=>({origin,name,unknown:[],domains:[],compare:[],abbr:'NO',english:'',definition:'뜻',origins:{}});

it('여는 말, 찾은 근거, 맞은 사전 항목, 쓰는 중인 이름을 온 순서대로 보이고 검사가 끝난 후보로 바꾼다',async()=>{
  const user=userEvent.setup(), encoder=new TextEncoder();
  const live:Record<string,ReadableStreamDefaultController<Uint8Array>>={}, ids:Record<string,number>={};
  const open=(key:string)=>sse(new ReadableStream<Uint8Array>({start(controller){live[key]=controller;}}));
  const send=(key:string,...frames:[string,unknown][])=>act(()=>{
    for(const [event,value] of frames)live[key].enqueue(encoder.encode(packet(ids[key]=(ids[key] ?? 0)+1,event,value)));
  });
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    if(url.endsWith('/ai/status'))return json({configured:true});
    if(url.endsWith('/agent'))return open('plan');
    if(url.endsWith('/suggest'))return open(url.split('/rows/')[1].split('/')[0]);
    return json({id:7,prompt:'',created:'',documents:[1],linked:[],rows:[23,24].map(line=>({line,column:'COL'+line,state:'missing',name:'',table:'T',version:1}))});
  }));
  render(<Register active work={7} onNavigate={()=>{}}/>);
  await user.type(await screen.findByLabelText('표준화 도우미에게 요청'),'두 행을 자산 기준으로 추천{Enter}');
  await waitFor(()=>expect(live.plan).toBeTruthy());
  send('plan',['stage','plan'],['say','두 행을 자산 기준으로 다시 보겠습니다.']);
  expect(await screen.findByText('두 행을 자산 기준으로 다시 보겠습니다.')).toBeTruthy();
  send('plan',['result',{action:'suggest',lines:[23,24],queries:{},instruction:''}]);
  await waitFor(()=>expect(live['23'] && live['24']).toBeTruthy());
  const log=screen.getByRole('log',{name:'작업 대화'}), table=screen.getByRole('table');
  send('23',['found',{kind:'evidence',total:2,items:[{title:'인터뷰.md',location:'3줄',source:1,passage:4,text:'COL23은 자산 번호다',mark:'COL23'}]}],
    ['found',{kind:'dictionary',total:1,items:[{name:'자산',abbr:'ASST',term:false}]}],['stage','combined'],['draft',{kind:'standard',name:'자산 번호'}]);
  await waitFor(()=>expect(log.querySelector('mark')?.textContent).toBe('COL23'));
  expect(log.textContent).toContain('인터뷰.md · 3줄 외 1곳');
  expect(log.querySelector('.agent-word')?.textContent).toBe('자산');
  expect(table.querySelector('.term-writing')?.textContent).toContain('자산 번호');
  expect(screen.queryByRole('button',{name:'자산 번호'})).toBeNull();
  send('23',['result',{standard:[candidate('자산 관리 번호')],nonstandard:[],errors:{},hits:2,matches:1}]);
  expect(await within(table).findByRole('button',{name:/자산 관리 번호/})).toBeTruthy();
  expect(document.body.textContent).not.toContain('자산 번호');
  send('24',['found',{kind:'evidence',total:0,items:[]}]);
  await waitFor(()=>expect(log.textContent).toContain('업무 자료에 나오지 않아'));
  send('24',['result',{standard:[],nonstandard:[],errors:{},hits:0,matches:0}]);
  expect(await screen.findByText(/2행 중 1행에 후보를 냈습니다. 사전으로 확인한 이름입니다. 단서가 부족한 행은 COL24입니다/)).toBeTruthy();
  const work=within(screen.getByRole('region',{name:'작업 기록'})).getAllByRole('button')[0];
  expect(work.getAttribute('aria-expanded')).toBe('false');
  await user.click(work);
  await user.click(screen.getByRole('button',{name:'23행 COL23 작업표에서 보기'}));
  await waitFor(()=>expect(table.querySelector('[data-line="23"]')?.className).toContain('is-spot'));
  await user.click(screen.getByRole('button',{name:'단서 부족 1행 보기'}));
  await waitFor(()=>expect(table.querySelector('[data-line="23"]')).toBeNull());
  expect(table.querySelector('[data-line="24"]')).toBeTruthy();
});

const row=(line:number,extra={})=>({line,column:'COL'+line,state:'missing',name:'',table:'T',version:1,...extra});
const connections=(reasoning:string)=>[{key:'primary',label:'기본',model_id:'m',reasoning}];

it('단어 경계가 모호한 구간은 통째로 신청하지 않고 확정 용어에서 띄어 쓴다',async()=>{
  const user=userEvent.setup();
  const first=row(1,{name:'주문미처리',pieces:[{text:'주문미처리',kind:'unknown',name:'',uncertain:true}]});
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:false});
    if(init?.method==='PATCH')return json({...first,name:JSON.parse(String(init.body)).value,version:2,
      pieces:[{text:'주문',kind:'word',name:'주문'},{text:'미처리',kind:'unknown',name:''}]});
    return json({id:7,prompt:'',created:'',documents:[],linked:[],rows:[first]});
  }));
  render(<Register active work={7} onNavigate={()=>{}}/>);
  expect(await screen.findByText(/1행 ·/)).toHaveProperty('textContent',expect.stringContaining('단어 경계 확인'));
  expect(screen.getByLabelText('1행 신청 선택')).toHaveProperty('disabled',true);
  expect(screen.queryByRole('button',{name:'주문미처리 단어 신청'})).toBeNull();
  const rule=screen.getByRole('link',{name:'분절 규칙 보기 (새 탭)'});
  expect(rule.getAttribute('href')).toContain('view=rules&rule=single-syllable');
  expect(rule.getAttribute('target')).toBe('_blank');
  await user.click(screen.getByRole('button',{name:'1행 확정 용어 고치기'}));
  const editor=screen.getByRole('textbox',{name:'1행 확정 용어 편집'});
  await user.clear(editor);
  await user.type(editor,'주문 미처리{Enter}');
  expect(await screen.findByRole('button',{name:'미처리 단어 신청'})).toBeTruthy();
});

it.each([true,false])('형식 재시도를 마친 행은 다시 보내지 않고 직접 확인으로 안내한다 · 사전 후보 %s',async known=>{
  const user=userEvent.setup();
  const asked:number[]=[];
  const dictionary=known?[{...candidate('자산 번호','dictionary'),basis:'단어 조합'}]:[];
  const base={standard:[],nonstandard:[],context:'c',documents:[],hits:0,matches:dictionary.length};
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:true,connections:connections('low')});
    if(url.endsWith('/agent'))return json({action:'suggest',lines:JSON.parse(String(init?.body)).lines,queries:{},instruction:''});
    if(url.endsWith('/suggest')){
      const line=Number(url.split('/rows/')[1].split('/')[0]);
      asked.push(line);
      if(line===2 && asked.filter(n=>n===2).length===1)return sse(packet(1,'early',{...base,dictionary})+
        packet(2,'draft',{kind:'nonstandard',name:'폐기할 후보'})+packet(3,'stage','retry_format')+
        packet(4,'failure',{status:422,code:'format',message:'간단한 형식으로도 답변을 읽지 못했습니다.'}));
      return json({...base,errors:{},nonstandard:[candidate('새 이름 '+line,'nonstandard')]});
    }
    return json({id:7,prompt:'',created:'',context:'c',documents:[],linked:[],rows:[1,2,3].map(line=>row(line))});
  }));
  render(<Register active work={7} onNavigate={()=>{}}/>);
  await user.click(await screen.findByRole('button',{name:'3개 행 일괄 추천'}));
  const inspect=await screen.findByRole('button',{name:'직접 확인 1행 보기'});
  expect(screen.queryByRole('button',{name:/실패한 .*다시 추천/})).toBeNull();
  expect(screen.queryByRole('button',{name:'1개 행 일괄 추천'})).toBeNull();
  await user.click(inspect);
  const table=within(screen.getByRole('table'));
  expect(asked).toEqual([1,2,3]);
  expect(table.queryByText('COL1')).toBeNull();
  expect(table.queryByText('폐기할 후보')).toBeNull();
  if(known)expect(table.getByRole('button',{name:'자산 번호'})).toHaveProperty('disabled',false);
  else expect(table.getByRole('button',{name:'2행 확정 용어 직접 입력'})).toHaveProperty('disabled',false);
  await user.click(table.getByRole('button',{name:'COL2 다시 추천'}));
  expect(await table.findByText('새 이름 2')).toBeTruthy();
  expect(asked).toEqual([1,2,3,2]);
});

it('추론하는 동안 마지막 한 줄과 양을 보이고, 누르면 전체를 펼치며, 끝나면 시간 내역을 남긴다',async()=>{
  const user=userEvent.setup(), encoder=new TextEncoder();
  let live:ReadableStreamDefaultController<Uint8Array>|undefined, id=0;
  const send=(...frames:[string,unknown][])=>act(()=>{for(const [event,value] of frames)live!.enqueue(encoder.encode(packet(++id,event,value)));});
  const fetch=vi.fn(async(url:string,_init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:true,connections:connections('auto')});
    if(url.endsWith('/agent'))return json({action:'suggest',lines:[23],queries:{},instruction:''});
    if(url.endsWith('/suggest'))return sse(new ReadableStream<Uint8Array>({start(controller){live=controller;}}));
    return json({id:7,prompt:'',created:'',documents:[],linked:[],rows:[row(23)]});
  });
  vi.stubGlobal('fetch',fetch);
  render(<Register active work={7} onNavigate={()=>{}}/>);
  await user.click(await screen.findByRole('button',{name:/1개 행 일괄 추천/}));
  await waitFor(()=>expect(live).toBeTruthy());
  const body=JSON.parse(String(fetch.mock.calls.find(([url])=>url.endsWith('/suggest'))![1]?.body));
  expect(body.effort).toBe('high');
  const log=screen.getByRole('log',{name:'작업 대화'}), table=screen.getByRole('table');
  send(['early',{standard:[],nonstandard:[],dictionary:[{...candidate('설비 번호','dictionary'),basis:'용어 사전'}],context:'c',documents:[]}],
    ['stage','thinking'],['thinking',{text:'먼저 식별자를 본다.\n설비를 가리키는 ',tokens:900,seconds:20}],['thinking',{text:'번호로 보인다',tokens:1200,seconds:30}]);
  expect(await within(log).findByText('설비를 가리키는 번호로 보인다')).toBeTruthy();
  expect(log.textContent).toContain('확인 전 · 약 1,200토큰 30초 · 초당 40');
  expect(log.textContent).not.toContain('먼저 식별자를 본다');
  expect(within(table).getByRole('button',{name:/설비 번호/})).toHaveProperty('disabled',true);
  await user.click(within(log).getByRole('button',{name:'모델의 추론 펼치기'}));
  expect(within(log).getByLabelText('모델의 추론').textContent).toContain('먼저 식별자를 본다');
  send(['spent',{wait:12,thinking:{tokens:6200,seconds:123},answer:{tokens:180,seconds:4}}],
    ['result',{standard:[candidate('자산 번호')],nonstandard:[],errors:{},hits:0,matches:1}]);
  expect(await within(log).findByText('첫 글자까지 12초, 추론 약 6,200토큰 2분 3초, 답 약 180토큰 4초')).toBeTruthy();
});

it('추론에 한도를 다 쓴 행이 잇따르면 멈추고, 사전 후보는 남겨 다시 추천할 수 있게 한다',async()=>{
  const user=userEvent.setup();
  const asked:string[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    if(url.endsWith('/ai/status'))return json({configured:true,connections:connections('low')});
    if(url.endsWith('/agent'))return json({action:'suggest',lines:[1,2,3,4,5],queries:{},instruction:''});
    if(url.endsWith('/suggest')){
      asked.push(url);
      return sse(packet(1,'early',{standard:[],nonstandard:[],dictionary:[{...candidate('설비 번호','dictionary'),basis:'용어 사전'}],context:'c',documents:[]})+
        packet(2,'failure',{status:422,code:'limit',message:'추론에 출력 한도를 다 썼습니다.'}));
    }
    return json({id:7,prompt:'',created:'',context:'c',documents:[],linked:[],rows:[1,2,3,4,5].map(line=>row(line))});
  }));
  render(<Register active work={7} onNavigate={()=>{}}/>);
  await user.click(await screen.findByRole('button',{name:/5개 행 일괄 추천/}));
  expect(await screen.findByRole('button',{name:'남은 5행 이어서 추천'})).toBeTruthy();
  expect(asked.length).toBeLessThanOrEqual(3);
  const table=screen.getByRole('table');
  expect(within(table).getAllByRole('button',{name:/설비 번호/})).toHaveLength(asked.length);
  expect(within(table).getAllByText('모델의 추천을 받지 못함')).toHaveLength(asked.length);
  expect(screen.getByRole('button',{name:/5개 행 일괄 추천/})).toBeTruthy();
});

it.each([[[24],'승인된 용어와 이름이나 약어가 같은 1개 행을 찾았습니다.'],[[],'승인된 용어와 이름이나 약어가 같은 행이 없습니다.']] as const)('겹치는 행을 물으면 그 행만 보이고, 없으면 작업표를 비우지 않는다 · %j',async(lines,message)=>{
  const user=userEvent.setup();
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    if(url.endsWith('/ai/status'))return json({configured:true});
    if(url.endsWith('/agent'))return json({action:'filter',lines,queries:{},instruction:'',message});
    return json({id:7,prompt:'',created:'',documents:[],rows:[23,24].map(line=>({line,column:'C'+line,state:'missing',name:'',table:'T'}))});
  }));
  const {container}=render(<Register active work={7} onNavigate={()=>{}}/>);
  await user.type(await screen.findByLabelText('표준화 도우미에게 요청'),'승인된 용어와 겹치는 행만 보여 줘{Enter}');
  await screen.findByText(text=>text.startsWith(message));
  expect([...container.querySelectorAll('tr[data-line]')].map(row=>Number(row.getAttribute('data-line')))).toEqual(lines.length?[24]:[23,24]);
  expect(!!screen.queryByText(/작업표에는 그 행만/)).toBe(!!lines.length);
});

it('위로 올려 읽는 동안에만 따라가기를 멈춘다',async()=>{
  const observers=new Set<()=>void>(), grow=()=>observers.forEach(call=>call());
  vi.stubGlobal('ResizeObserver',class {constructor(call:()=>void){observers.add(call);}observe(){}disconnect(){}});
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>url.endsWith('/ai/status')?json({configured:true}):
    json({id:7,prompt:'',created:'',documents:[],linked:[],rows:[{line:23,column:'EQUIP',state:'missing',name:'',table:'T'}]})));
  render(<Register active work={7} onNavigate={()=>{}}/>);
  const log=await screen.findByRole('log',{name:'작업 대화'});
  let height=500;
  Object.defineProperty(log,'scrollHeight',{configurable:true,get:()=>height});
  Object.defineProperty(log,'clientHeight',{configurable:true,get:()=>300});
  const scroll=(top:number)=>{log.scrollTop=top;fireEvent.scroll(log);};
  scroll(200);height=900;scroll(210);
  act(()=>grow());
  expect(log.scrollTop).toBe(900);
  expect(screen.queryByRole('button',{name:'최근 내용'})).toBeNull();
  scroll(100);height=1200;
  act(()=>grow());
  expect(log.scrollTop).toBe(100);
  fireEvent.click(screen.getByRole('button',{name:'최근 내용'}));
  expect(log.scrollTop).toBe(1200);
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
