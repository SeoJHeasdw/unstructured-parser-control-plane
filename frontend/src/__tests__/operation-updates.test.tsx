import {cleanup, render, screen,waitFor,act,within} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import LiveWorkspace from '../LiveWorkspace';
import {useContained} from '../ContainedFiles';
const json = (value:unknown,status=200)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json'}});
afterEach(()=>{cleanup();vi.useRealTimers();vi.unstubAllGlobals();vi.restoreAllMocks();window.history.replaceState(null,'','/');});
const start={id:'report',seq:1,name:'doc.txt',format:'TXT',size_bytes:12,status:'processing',parser:'python-text',created_at:'2026-01-01T00:00:00Z',updated_at:'2026-01-01T00:00:01Z',error:null};
const stop={...start,status:'completed',updated_at:'2026-01-01T00:00:03Z',qc:{state:'no_findings',label:'의심점 없음',previous:false,unresolved:0,wrong:0}};
it('summary filter updates after parsing ends',async()=>{
  vi.useFakeTimers();
  let done=false;const stamp=()=>done?'new':'old';let summaries=0;
  vi.stubGlobal('fetch',vi.fn(async(input:any)=>{
    const path=String(input);
    if(path==='/api/live/changes')return json({documents:stamp()});
    if(path==='/api/live/qc-summary'){summaries++;return json({documents:1,parsed:+done,qc_done:+done,states:{no_findings:+done},not_parsed:{}});}
    if(path.split('?')[0]==='/api/live/documents')return json({documents:[done?stop:start],total:1,next_cursor:null,facets:{statuses:{[done?'completed':'processing']:1},formats:{TXT:1}},stamp:stamp()});
    return json({},404);
  }));
  render(<LiveWorkspace/>);
  await act(async()=>await vi.advanceTimersByTimeAsync(100));
  expect(screen.getByRole('button',{name:'의심점 없음 0건'})).toHaveProperty('disabled',true);
  done=true;
  await act(async()=>await vi.advanceTimersByTimeAsync(2200));
  await act(async()=>await vi.advanceTimersByTimeAsync(45000));
  expect(within(document.querySelector('.live-list')!).getByText('의심점 없음')).toBeTruthy();
  expect(summaries).toBeGreaterThan(1);
  expect(screen.getByRole('button',{name:'의심점 없음 1건'})).toHaveProperty('disabled',false);
});
it('a transient failure allows subsequent attachment polls',async()=>{
  vi.useFakeTimers();
  let hits=0;
  vi.stubGlobal('fetch',vi.fn(async()=>{
    hits++;
    if(hits===2)throw new Error('temporary disconnect');
    return json({working:hits===1?1:0,unread:hits===1?1:0,files:[],inside:[]});
  }));
  function Panel(){
    const data=useContained({...stop,format:'EML'} as Parameters<typeof useContained>[0],()=>{});
    return <span>remaining={data?.working}</span>
  }
  render(<Panel/>);
  await act(async()=>await vi.advanceTimersByTimeAsync(50));
  await act(async()=>await vi.advanceTimersByTimeAsync(2050));
  await act(async()=>await vi.advanceTimersByTimeAsync(60000));
  expect(hits).toBeGreaterThanOrEqual(3);expect(screen.getByText('remaining=0')).toBeTruthy();
});
it('an open document outside current results updates after server stamp changes',async()=>{
  const doc={id:'test-old',name:'old.txt',format:'TXT',size_bytes:12,status:'processing',parser:'python-text',created_at:'2026-01-01T00:00:00Z',updated_at:'2026-01-01T00:00:01Z'};
  let done=false;const stamp=()=>done?'new':'old';let queried=0;let lists=0;
  const url='/api/live/documents';
  vi.stubGlobal('fetch',vi.fn(async(input:any)=>{
    const path=String(input);
    if(path==='/api/live/changes')return json({documents:stamp()});
    if(path.startsWith(url+'?ids='))return json({documents:[{...doc,status:'completed'}]});
    if(path.split('?')[0]===url){lists++;return json({documents:[],total:0,next_cursor:null,facets:{statuses:{},formats:{}},stamp:stamp()});}
    if(path===url+'/test-old'){queried++;return json({...doc,status:done?'completed':'processing'});}
    if(path.endsWith('/result')&&done)return json({id:doc.id,parser:'python-text',parser_version:'1',markdown:'새 결과',warnings:[],is_stale:false});
    return json({detail:'완료된 파싱 결과가 없습니다.'},409);
  }));
  window.history.replaceState({inbox:{query:'another'}},'','/?view=live&doc=test-old');
  render(<LiveWorkspace route={{page:'live',doc:doc.id}}/>);
  expect(await screen.findByRole('button',{name:'처리 중 / 대기'})).toBeTruthy();
  const first=lists;
  done=true;
  await act(async()=>{window.dispatchEvent(new Event('focus'));await new Promise(r=>setTimeout(r,120));});
  expect(lists).toBeGreaterThan(first); expect(queried).toBeGreaterThan(1);
  await waitFor(()=>expect(screen.queryByRole('button',{name:'처리 중 / 대기'})).toBeNull());
});
