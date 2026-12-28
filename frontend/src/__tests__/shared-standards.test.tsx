import {cleanup, fireEvent, render, screen, waitFor, within,act} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach,expect,it,vi} from 'vitest';
import StandardsMapping from '../standards/StandardsMapping';
import StandardsRegister from '../standards/StandardsRegister';
import StandardsShell from '../standards/StandardsShell';
import FinalReview from '../standards/FinalReview';
import SimilarWords from '../standards/SimilarWords';
import StandardsReview from '../standards/StandardsReview';
import {useState} from 'react';
const json = (value:unknown,status=200)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json'}});
afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.restoreAllMocks();localStorage.clear();window.history.replaceState(null,'','/');});
const design={id:1,area:'',label:'원천 마스터',revision:2,total:1,created:'2026-12-20'};
const row={line:1,version:1,system:'OPS',schema:'',column:'EQ_NO',table:'ASSET',name:'설비 번호',definition:'기준 설명',abbr:'EQUIP_NO',english:'Equipment Number',datatype:'',basis:'원천 매핑 일치',state:'linked',words:'설비+번호',domain:'번호 V10',candidates:[],korean:''};
it('explicitly transferred linked rows stay visible',async()=>{
  const user=userEvent.setup(),requests:any[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/designs/master'))return json({design:1});
    if(url.includes('/designs/1?'))return json({design,matched:1,ready:0,available:0,systems:{OPS:1},counts:{linked:1},rows:[row]});
    if(url.endsWith('/registrations')){requests.push(JSON.parse(String(init?.body)));return json({id:1,count:1,skipped:0});}
    if(url.endsWith('/registrations/1'))return json({design,id:1,author:'',created:'2026-12-28',prompt:'',documents:[],linked:[],names:{},rows:[{...row,revisit:true}]});
    return json({});
  }));
  function Jump(){
    const [to,setTo]=useState<any>();
    return to?<StandardsRegister active work={to.work} onNavigate={vi.fn()}/>:<StandardsMapping active onNavigate={setTo}/>;
  }
  render(<Jump/>);
  await user.click(await screen.findByLabelText('1행 선택'));
  await user.click(screen.getByRole('button',{name:'선택 1행 용어 등록 신청'}));
  expect(await screen.findByLabelText('1행 비표준 용어 추천')).toBeTruthy();
  expect(requests[0].lines).toEqual([1]);
});
it('a name shared across different domains preserves unchecked rows on blur', async()=>{
  const user=userEvent.setup(), sent:any[]=[];
  const rows=[{...row,state:'reviewed'}, {...row,state:'reviewed',line:2,column:'ALT_NO',domain:'번호 V20',definition:'다른 원천의 수동 정의'}];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    const r=rows[url.includes('/rows/1')?0:1];
    if(init?.method==='PATCH'){
      const patch=JSON.parse(String(init.body));sent.push([r.line,patch.field,patch.value]);return json({...r,[patch.field]:patch.value,version:2});
    }
    return json(r);
  }));
  function Editor(){
    const [saved,setSaved]=useState<any[]>(rows);
    return <FinalReview work={1} choice={{}} rows={saved} replace={r=>setSaved(prev=>prev.map(s=>s.line===r.line?r:s))}
      confirm={vi.fn()} error="" busy={false} by="a" setBy={vi.fn()} note="" setNote={vi.fn()} close={vi.fn()}/>;
  }
  render(<Editor/>);
  const field=await screen.findByLabelText('1행 용어 설명');
  fireEvent.change(field,{target:{value:'취소할 설명'}});
  fireEvent.keyDown(field,{key:'Escape',isComposing:true});
  expect(field).toHaveProperty('value','기준 설명');
  expect(sent).toEqual([]);
  await user.click(screen.getByLabelText('2행 신청 포함'));
  await user.clear(field); await user.type(field,'다른 설명');await user.tab();
  await waitFor(()=>expect(sent).toEqual([[1,'definition','다른 설명']]));
  expect(screen.getByLabelText('2행 신청 포함')).toHaveProperty('checked',false);
  expect(screen.getByLabelText('2행 용어 설명')).toHaveProperty('value','다른 원천의 수동 정의');
});
it('Ctrl Enter in rejection memo keeps the decision open',async()=>{
  window.history.replaceState(null, '', '/?view=candidates');
  const user = userEvent.setup(), sent:any[]=[];
  const batch = {id:7,kind:'terms',count:50,additions:50,edits:0,deletions:0,warnings:0,author:'신청자',label:'일괄'};
  const items = Array.from({length:50},(_,i)=>({id:i+1,batch:7,kind:'terms',name:'고객'+i,action:'add',before:null,after:{name:'고객'+i},warnings:[]}));
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/batches'))return json([batch]);
    if(url.includes('/changes?'))return json({total:50,items});
    if(url.endsWith('/review/impact'))return json({terms:[],domains:[],choices:{},version:'v1'});
    if(url.endsWith('/review')){sent.push(JSON.parse(String(init?.body)));return json({count:50});}
    return json({});
  }));
  render(<StandardsShell/>);
  await user.click(await screen.findByRole('button',{name:'요청 #7 전체 50건 처리'}));
  const dialog=within(screen.getByRole('dialog'));
  await user.type(dialog.getByLabelText('관리자 이름'),'리뷰');
  await user.type(dialog.getByLabelText('관리자 키'),'test-key');
  await user.type(dialog.getByLabelText(/검토 의견/),'반려. 정의 재작성 부탁드립니다.');
  await user.keyboard('{Control>}{Enter}{/Control}');
  expect(screen.getByRole('dialog')).toBeTruthy();
  expect(sent).toHaveLength(0);
});
it('a pending request from Excel shows its source schema in the schema column',async()=>{
  const batch={id:42,kind:'terms',count:1,additions:1,deletions:0,edits:0,warnings:0,author:'review',label:''};
  const items=[{id:1,batch:42,name:'설비 번호',kind:'terms',action:'add',status:'pending',before:null,after:{id:'Z2',name:'설비 번호',abbr:'EQUIP_NO',sources:[{system:'OPS',schema:'B',table:'REPORT',column:'NO'}]},warnings:[]}];
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    if(url.endsWith('/batches'))return json([batch]);
    if(url.includes('/changes?'))return json({total:1,items});
    return json({});
  }));
  render(<StandardsReview onNavigate={vi.fn()}/>);
  const trigger=await screen.findByRole('button',{name:'설비 번호 검토'});
  const row=trigger.closest('tr')!;
  const table=within(row.closest('table')!);
  const index=table.getAllByRole('columnheader').findIndex(t=>t.textContent?.includes('스키마'));
  expect(index).toBeGreaterThan(0);
  expect(within(row).getAllByRole('cell')[index].textContent).toBe('B');
  await userEvent.click(screen.getByRole('button',{name:/NO OPS.REPORT/}));
  expect(await screen.findByText('OPS.B.REPORT.NO')).toBeTruthy();
});
it('stop pressed while the last response is pending prevents approval requests',async()=>{
  const sent:any[]=[];
  let resume:any;
  const wait=new Promise<Response>(resolve=>{resume=resolve});
  vi.stubGlobal('fetch',vi.fn(async(url:string,init:RequestInit)=>{
    if(url.endsWith('/ai/similar'))return wait;
    if(url.endsWith('proposals')){sent.push(JSON.parse(String(init.body)));return json({count:2,batch:2});}
    throw Error(url);
  }));
  const done=vi.fn();
  render(<SimilarWords base="v1" words={[{line:1,name:'출고',abbr:'OUT'},{line:2,name:'출하',abbr:'SHP'}]} done={done} close={vi.fn()}/>);
  const user=userEvent.setup();
  await user.type(screen.getByLabelText('요청자'),'리뷰어');
  await user.click(screen.getByRole('button',{name:/추천받기/}));
  await user.click(await screen.findByRole('button',{name:'중지'}));
  expect(screen.getByText('현재 요청 후 중지합니다')).toBeTruthy();
  await act(async()=>resume(json({fingerprint:'v1',pairs:[{word:'출고',line:1,other:'출하',other_line:2,similar:[],other_similar:[],reason:'보내는 것'}],skipped:[]})));
  expect(sent).toHaveLength(0);
  expect(done).not.toHaveBeenCalled();
});
it('same named recommendation requires confirmation before replacing a manual definition',async()=>{
  const cand={name:'설비 번호',definition:'자동 설명',origin:'nonstandard',english:'Equipment Number',abbr:'EQ_NO',words:'설비+번호',domain:'',compare:[],unknown:[],domains:[]};
  const row={system:'FIN',table:'PAYROLL',column:'EQ_NO',line:1,version:3,state:'reviewed',basis:'직접 수정',name:cand.name,abbr:'EQ_NO',definition:'직접 고친 정의',origins:{definition:'manual'},proposal:{context:'same',version:1,documents:[],prompt:'',standard:[],nonstandard:[cand],errors:{},at:'2026-12-28'}};
  const sent:any[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init:RequestInit)=>{
    if(url.endsWith('/registrations/1'))return json({id:1,design:{id:1},context:'same',prompt:'',created:'2026-12-28',linked:[],names:{},documents:[],rows:[row]});
    if(url.endsWith('/choose')){sent.push(JSON.parse(String(init.body)));return json({...row,...cand});}
    return json({configured:false,connections:[]});
  }));
  render(<StandardsRegister active work={1} onNavigate={vi.fn()}/>);
  await screen.findByLabelText('1행 비표준 용어 추천');
  const button=screen.getByLabelText('1행 비표준 용어 추천').querySelector('button');
  expect(button?.disabled).toBe(false);
  fireEvent.click(button!,{detail:1});
  const dialog = await screen.findByRole('dialog');
  expect(sent).toHaveLength(0);
  await userEvent.click(within(dialog).getByRole('button',{name:/로 바꾸기/}));
  await waitFor(()=>expect(sent[0]).toMatchObject({version:3,confirm_replace:true,definition:'자동 설명',context:'same'}));
});
