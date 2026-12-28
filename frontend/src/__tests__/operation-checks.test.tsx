import {cleanup,render,screen,fireEvent,waitFor,within} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import {ReviewChecks} from '../compare/ReviewChecks';
const json=(value:unknown,status=200)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json'}});
afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.restoreAllMocks();});
const run='a'.repeat(32);
const doc={id:'X',format:'XLSX',status:'completed'};
const spot=(i:number)=>({key:'S'+i,id:'F'+String(i).padStart(12,'0'),rank:i,severity:'low',kind:'cell_moved',message:'위치 '+i,page:null,sheet:'A',cell:'B'+i,line:i,line_end:i,source:'',result:'',source_hit:'',result_hit:'',ref:''});
const review=(i:number,status:string)=>({id:i,document_id:'X',run_id:run,note:'검수 메모 '+i,kind:'manual',status,source_text:'',result_text:'',line:1});
const response=(pool:any[],n=pool.length)=>({id:'X',run_id:run,is_latest:true,document_status:'completed',spots:pool,spots_total:n,spots_matched:n,notes:[],gate:{state:'needs_review',label:'검수 필요',unresolved:n,open_reviews:1,reasons:[]},summary:{low:n,medium:0,high:0,coverage:1}});
function view(check?:string){
  return render(<ReviewChecks doc={doc as Parameters<typeof ReviewChecks>[0]['doc']} runId={run} runs={[]} onRun={vi.fn()} pageUnit="page" show={vi.fn()} focus={{check}}/>);
}
it('a linked finding outside page 1 does not skip the first result on page two',async()=>{
  const pool=Array.from({length:441},(_,i)=>spot(i+1));
  const calls:number[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    if(url.includes('/reviews?'))return json({reviews:[],counts:{}});
    if(url.includes('/verify/spots/'))return json(pool[440]);
    const offset=Number(new URL(url,'http://localhost').searchParams.get('offset')??0);
    calls.push(offset);
    return json(response(pool.slice(offset,offset+400),pool.length));
  }));
  view('S441');
  await screen.findByText('위치 441');
  fireEvent.click(screen.getByRole('button',{name:'목록'}));
  const list=within(screen.getByRole('list'));
  const more=()=>screen.getByText(/자동 대조 다음/);
  fireEvent.click(more());
  await waitFor(()=>expect(list.getByText('위치 402')).toBeTruthy());
  expect(list.getByText('위치 401')).toBeTruthy();
  expect(calls).toEqual([0,400]);
  expect(screen.queryByText(/자동 대조 다음/)).toBeNull();
});
it('older open V1 remains visible beyond 500 decisions via a V1 link',async()=>{
  const rows=Array.from({length:500},(_,i)=>review(501-i,'correct'));
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    if(url.includes('/reviews?'))return json({reviews:url.includes('before=2')?[review(1,'open')]:rows,counts:{correct:500,open:1}});
    return json(response([]));
  }));
  view('V1');
  await screen.findByText('전체 501');
  expect(screen.getByText('판정 전 1')).toBeTruthy();
  expect(screen.getByText('검수 메모 1')).toBeTruthy();
});
it('after the last decision the gate reflects the saved decision',async()=>{
  let received=0;
  vi.stubGlobal('fetch',vi.fn(async(url:string,opt:any)=>{
    if(opt?.method==='POST')return json({...review(1,'correct'),created:true,finding_id:spot(1).id,spot:'S1'},201);
    if(url.includes('/reviews?'))return json({reviews:[],counts:{}});
    received++;
    if (received>1) return json({...response([]),gate:{state:'no_findings',label:'의심점 없음',unresolved:0,open_reviews:0,reasons:[]}});
    return json({...response([spot(1)]),gate:{state:'needs_review',label:'검수 필요',unresolved:1,open_reviews:0,reasons:[]}});
  }));
  view('S1');
  await screen.findByText('위치 1');
  fireEvent.click(screen.getByRole('button',{name:'맞음'}));
  await screen.findByText('V1');
  expect(screen.getByText('판정 전 0')).toBeTruthy();
  await waitFor(()=>expect(received).toBe(2));
  await waitFor(()=>expect(screen.queryByText('검수 필요')).toBeNull());
});
