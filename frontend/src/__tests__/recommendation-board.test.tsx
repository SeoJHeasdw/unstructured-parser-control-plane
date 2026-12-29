import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import Board from '../standards/RecommendationBoard';
import { CommandDialog } from '../standards/RecommendationAgent';
import { MetricsDialog, RowReview, SubmitReview } from '../standards/RecommendationReview';
import type { Detail } from '../standards/recommendations';
import { workspaceHref } from '../navigation';

const json=(value:unknown,status=200)=>new Response(JSON.stringify(value),{status});
const job={id:9,job_revision:11,revision:50,status:'completed',target:2,groups:1,last_seq:23,counts:{completed:2},
  budget:{},usage:{attempts:7,request_bytes:450,seconds:2,reserved:0},remaining:{},retryable:[],progress:[],group_scopes:[]} as unknown as Detail;
const names={name:'설비 번호',abbr:'EQ_NO',english:'Equipment Number',domain:'번호 V25',definition:'설비 식별 번호'};
const applied=[185,186].map(line=>({...names,line,system:'A',table:'EQUIPMENT',column:'EQ_'+line,words:'설비+번호',
  basis:'원문 인용',citation:'근거',applied_version:line-180}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.restoreAllMocks();});

it('대량 주소로 복원하면 최근 사건과 행 요약만 읽고 질문에서 재추천을 실행하지 않는다',async()=>{
  const user=userEvent.setup(), paths:string[]=[];
  expect(workspaceHref({page:'register',bulk:9})).toContain('view=register&bulk=9');
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    paths.push(url);
    if(url.endsWith('/messages'))return json({action:'suggest',rows:[{line:185,path:'A.EQUIPMENT.EQ_185'}],estimate:3,job_revision:11});
    if(url.includes('/events?'))return json({after:23,events:[{seq:23,kind:'completed'}]});
    if(url.includes('/board?'))return json({rows:applied.map(r=>({...r,standard:[r.name],nonstandard:[],execution_state:'completed'})),total:2});
    return json(job);
  }));
  render(<Board id={9} onNavigate={vi.fn()}/>);
  await screen.findByRole('button',{name:'185행 후보 비교'});
  await user.type(screen.getByLabelText('작업 질문 또는 추가 지시'),'185행 다시 추천{Enter}');
  await user.click(await screen.findByText('재추천 확인'));
  expect(screen.getByRole('dialog').textContent).toContain('최대 3회');
  await user.keyboard('{Escape}');
  expect(paths.some(s=>s.includes('events?after=11'))).toBe(true);
  expect(paths.some(s=>/resuggest|start|rows\//.test(s))).toBe(false);
});

it('전송 미확인 단계는 비용 확인 후에만 현재 작업 판과 재전송한다',async()=>{
  const user=userEvent.setup(), fetch=vi.fn(async(_url:string,_init:RequestInit)=>json({}));
  vi.stubGlobal('fetch',fetch);
  render(<CommandDialog command={{path:'retry',risk:true,title:'단계 재시도',revision:11,data:{line:185,group_id:1,stage:'standard'}}}
    job={job} refresh={vi.fn()} close={vi.fn()}/>);
  const button=screen.getByRole('button',{name:'단계 재시도'});
  expect(button).toHaveProperty('disabled',true);
  await user.click(screen.getByRole('checkbox'));
  await user.click(button);
  expect(JSON.parse(String(fetch.mock.calls[0][1].body))).toMatchObject({job_revision:11,line:185,confirm_delivery_risk:true});
});

it('직접값 교체는 차이 확인 뒤 같은 후보와 원천 판으로 적용한다',async()=>{
  const user=userEvent.setup(), done=vi.fn(), bodies:Record<string,unknown>[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(!url.endsWith('/choose'))return json({input:{...applied[0],version:3},steps:[],state:'completed',candidate_revision:'v',
      proposal:{standard:[{...names,origin:'standard',draft_fields:{english:'추정'}}],nonstandard:[],errors:{}}});
    const body=JSON.parse(String(init?.body));bodies.push(body);
    return body.confirm_replace?json({...names,applied_version:4}):
      json({detail:{message:'교체 확인',differences:{name:{before:'관리 번호',after:'설비 번호'}}}},409);
  }));
  render(<RowReview id={9} line={185} close={vi.fn()} applied={done} again={vi.fn()} read={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'설비 번호'}));
  const apply=screen.getByRole('button',{name:'선택 적용'});
  await user.click(apply);
  await screen.findByText(/관리 번호 → 설비 번호/);
  expect(apply).toHaveProperty('disabled',true);
  await user.click(screen.getByLabelText(/직접 편집한 값/));
  await user.click(apply);
  expect(bodies[1]).toMatchObject({version:3,candidate_revision:'v',confirm_replace:true,accept_estimates:false});
  expect(done).toHaveBeenCalledWith(expect.objectContaining({applied_version:4}));
});

it('후보 창은 단어 조합을 비표준 용어 추천에 두고, 비표준 단어를 누르면 지금 사전 판으로 단어 신청 창을 연다',async()=>{
  const user=userEvent.setup(), bodies:Record<string,unknown>[]=[];
  const word=(name:string)=>({text:name,kind:'word',name});
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/rows/185'))return json({input:{...applied[0],version:3},steps:[],state:'completed',candidate_revision:'v',proposal:{standard:[],errors:{},
      dictionary:[{...names,origin:'dictionary',basis:'단어 조합',pieces:[word('설비'),word('번호')]}],
      nonstandard:[{...names,name:'배송지 번호',origin:'nonstandard',pieces:[{text:'배송지',kind:'unknown',name:''},word('번호')]}]}});
    if(url.endsWith('/dictionary'))return json({words:{fingerprint:'w7'}});
    if(url.endsWith('/words/check'))return json({conflict:'',notice:''});
    if(url.endsWith('/proposals')){bodies.push(JSON.parse(String(init?.body)));return json({batch:4,count:1});}
    return json({sources:[],folders:[]});
  }));
  render(<RowReview id={9} line={185} close={vi.fn()} applied={vi.fn()} again={vi.fn()} read={vi.fn()}/>);
  const composed=await screen.findByRole('button',{name:'설비 번호'});
  expect(composed.closest('.bulk-comparison > div')!.textContent).toContain('비표준 용어 추천');
  await user.click(screen.getByRole('button',{name:'배송지 번호'}));
  expect(screen.getByText(/적용해도 바로 신청할 수 없습니다/)).toBeTruthy();
  await user.click(screen.getByRole('button',{name:'배송지 단어 신청'}));
  const dialog=within(await screen.findByRole('dialog',{name:'단어 신청'}));
  await user.type(dialog.getByLabelText(/요청자/),'모델링');
  await user.click(dialog.getByRole('button',{name:'추가 요청'}));
  expect(await screen.findByText('배송지 승인 대기')).toBeTruthy();
  expect(bodies[0]).toMatchObject({mode:'add',base:'w7',label:'EQUIPMENT.EQ_185'});
});

it('원천을 합치는 것과 승인된 용어에 더하는 것을 각각 확인하고 페이지를 넘는 신청을 한 번에 보낸다',async()=>{
  const user=userEvent.setup(), done=vi.fn(), bodies:Record<string,unknown>[]=[];
  vi.stubGlobal('fetch',vi.fn(async(_url:string,init:RequestInit)=>{
    const body=JSON.parse(String(init.body));bodies.push(body);
    if(!body.merge_groups.length)return json({detail:{message:'병합 확인',merge_groups:[[185,186]]}},409);
    if(!body.existing_terms[185])return json({detail:{message:'기존 확인',existing_terms:{185:2,186:2}}},409);
    return json({batch:33,count:1,rows:2});
  }));
  render(<SubmitReview id={9} rows={applied} close={vi.fn()} done={done} unfinished={3}/>);
  await user.type(screen.getByLabelText('요청자'),'검토자');
  const submit=screen.getByRole('button',{name:'2행 신청하기'});
  await user.click(submit);
  const merge=await screen.findByLabelText(/한 건으로 합칩니다/);
  expect(submit).toHaveProperty('disabled',true);
  await user.click(merge);await user.click(submit);
  const existing=await screen.findByLabelText(/승인된 용어에 원천을 더하는/);
  expect(submit).toHaveProperty('disabled',true);
  await user.click(existing);await user.click(submit);
  await waitFor(()=>expect(done).toHaveBeenCalledWith({batch:33,count:1,rows:2}));
  expect(bodies[2]).toMatchObject({versions:{185:5,186:6},merge_groups:[[185,186]],existing_terms:{185:2,186:2}});
});

it('사람 채택률은 검토자가 입력한 표본만으로 계산한다',async()=>{
  const user=userEvent.setup();
  vi.stubGlobal('fetch',vi.fn(async()=>json({rows:5,status:'completed',first_review_ms:80,usage:job.usage,
    stages:{},states:{},outcomes:{},conflict_reasons:{},choices:{standard:3},latency_ms:{p50:10,p95:15,p99:22}})));
  render(<MetricsDialog id={9} close={vi.fn()}/>);
  const dialog=within(screen.getByRole('dialog'));
  await dialog.findByText('미측정');
  await user.type(dialog.getByLabelText('직접 검토한 행 수'),'4');
  expect(dialog.getByRole('button',{name:'집계 JSON 저장'})).toHaveProperty('disabled',true);
  await user.type(dialog.getByLabelText('그중 수정 없이 채택한 행 수'),'2');
  await dialog.findByText('50.0%');
});

it('반려된 대량 신청은 번호를 남기고 현재 원천으로 등록을 이어 간다',async()=>{
  const navigate=vi.fn(), user=userEvent.setup(), requests:unknown[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.includes('/events?'))return json({after:23,events:[]});
    if(url.includes('/board?'))return json({rows:[{...applied[0],design:8,standard:[],nonstandard:[],
      execution_state:'completed',selected:applied[0],batch:12,ready:false,blocked:'반려'}],total:1});
    if(url.endsWith('/designs/8/registrations')){
      requests.push(JSON.parse(String(init?.body)));
      return json({id:42,count:1,skipped:0});
    }
    return json(job);
  }));
  render(<Board id={9} onNavigate={navigate}/>);
  await screen.findByText('반려');
  expect(screen.getByText('신청 #12')).toBeTruthy();
  expect(screen.getByRole('button',{name:'0행 신청 검토'})).toHaveProperty('disabled',true);
  await user.click(screen.getByRole('button',{name:'현재 원천으로 등록 계속'}));
  expect(requests).toEqual([{lines:[185]}]);
  expect(navigate).toHaveBeenCalledWith({page:'register',work:42});
});
