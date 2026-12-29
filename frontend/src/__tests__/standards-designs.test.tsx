import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import StandardsMapping from '../standards/StandardsMapping';
import DesignGrid from '../standards/DesignGrid';
import type { Row } from '../standards/designs';
import { readSheetFile, rememberName } from '../standards/api';
import { ToastLayer } from '../ui';

const rows:Row[] = [2,3].map(line=>({
  column:'TEST_'+line, line, version:1, system:'SHOP', table:'ORD', name:'고객번호', abbr:'CUST_NO',
  datatype:'',sample:'',state:'ready',domain:'번호 V20',words:'고객+번호',candidates:[],korean:'',basis:'단어 조합',
}));
const json = (value:unknown)=>new Response(JSON.stringify(value));
afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.restoreAllMocks();});

it('원천 마스터 검색은 대기 없이 시작하고 이전 조회를 취소한다',async()=>{
  const pending:AbortSignal[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/designs/master')) return json({design:1});
    if(!url.includes('/designs/1?')) return json({});
    const q=new URL(url,'http://localhost').searchParams.get('q');
    if(q==='T') {
      pending.push(init!.signal!);
      return new Promise<Response>(()=>{});
    }
    return json({design:{id:1,total:4300,revision:1},matched:1,ready:1,systems:{},counts:{},rows:[q ? rows[1] : rows[0]]});
  }));
  render(<StandardsMapping active onNavigate={vi.fn()}/>);
  const search=await screen.findByLabelText('컬럼 검색');
  fireEvent.change(search,{target:{value:'T'}});
  expect(pending[0]?.aborted).toBe(false);
  expect(screen.getByLabelText('2행 선택')).toHaveProperty('disabled',true);
  fireEvent.change(search,{target:{value:'TEST_3'}});
  expect(pending[0].aborted).toBe(true);
  expect(await screen.findByLabelText('3행 선택')).toHaveProperty('disabled',false);
});

it.each([false,true])('다른 사람의 동기화로 목록이 바뀌면 알리고, 불러와도 바뀌지 않은 행의 선택은 유지한다 (대량 선택 %s)',async bulk=>{
  let revision=1;
  const synced:Row={...rows[0],line:4,column:'TEST_4',state:'linked'};
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    const design={id:1,total:2,revision};
    if(url.endsWith('/designs/master')) return json({design:1});
    if(url.endsWith('/designs')) return json([design]);
    if(!url.includes('/designs/1?')) return json({});
    return json({design,matched:2,ready:2,systems:{},counts:{},rows:revision===1 ? rows : [rows[0],{...rows[1],version:2},synced]});
  }));
  render(<StandardsMapping active onNavigate={vi.fn()}/>);
  if(bulk) await userEvent.click(await screen.findByRole('button',{name:'대량 추천 준비'}));
  for(const line of [2,3]) await userEvent.click(await screen.findByLabelText(line+'행 선택'));
  revision=2;
  document.dispatchEvent(new Event('visibilitychange'));
  await userEvent.click(await screen.findByRole('button',{name:'최신 값 불러오기'}));
  expect(await screen.findByLabelText('4행 선택')).toHaveProperty('checked',false);
  expect(screen.getByLabelText('2행 선택')).toHaveProperty('checked',true);
  expect(screen.getByLabelText('3행 선택')).toHaveProperty('checked',bulk);
  expect(screen.queryByText(/팀원이 원천 마스터를 변경했습니다/)).toBeNull();
});

it('검색 결과를 나누어 그릴 때도 현재 페이지 전체를 선택하고 뒤쪽 행까지 보여 준다',async()=>{
  const select=vi.fn();
  const page=Array.from({length:100},(_,i)=>({...rows[0],line:i+1}));
  const props={selected:[],disabled:false,save:vi.fn(),select,detail:vi.fn(),editing:vi.fn(),error:vi.fn()};
  const view=render(<DesignGrid rows={rows} {...props}/>);
  view.rerender(<DesignGrid rows={page} query="test" {...props}/>);
  expect(screen.getByLabelText('1행 선택')).toBeTruthy();
  expect(screen.queryByLabelText('100행 선택')).toBeNull();
  fireEvent.click(screen.getByLabelText('현재 페이지 선택'));
  expect(select).toHaveBeenCalledWith(page.map(row=>row.line));
  expect(await screen.findByLabelText('100행 선택')).toBeTruthy();
});

it('셀을 두 번 눌러 편집하고 Esc로 취소하거나 Enter로 행 버전과 함께 저장한다',async()=>{
  const user=userEvent.setup(), save=vi.fn(async()=>true);
  render(<DesignGrid rows={rows} selected={[]} disabled={false} save={save} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={vi.fn()}/>);
  const cell=screen.getByLabelText('2행 용어 설명');
  await user.dblClick(cell);
  await user.type(screen.getByLabelText('용어 설명 편집'),'취소{Escape}');
  expect(save).not.toHaveBeenCalled();
  cell.focus();
  await user.keyboard('{F2}');
  await user.type(screen.getByLabelText('용어 설명 편집'),'구매자 식별 번호{Enter}');
  expect(save).toHaveBeenCalledWith([{line:2,version:1,values:{definition:'구매자 식별 번호'}}]);
});

it('한글 조합 중 Esc, 키를 뗄 때만 온 Esc, 표로 초점을 옮긴 뒤 Esc 모두 원래 셀로 돌아간다',async()=>{
  const user=userEvent.setup(),save=vi.fn(async()=>true);
  render(<DesignGrid rows={rows} selected={[]} disabled={false} save={save} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={vi.fn()}/>);
  const cell=screen.getByLabelText('2행 용어 설명');
  for(const mode of ['composition','keyup','away']) {
    await user.dblClick(cell);
    const editor=screen.getByLabelText('용어 설명 편집');
    fireEvent.change(editor,{target:{value:'변경'}});
    if(mode==='composition') fireEvent.keyDown(editor,{key:'Process',code:'Escape',isComposing:true,keyCode:229});
    if(mode==='keyup') fireEvent.keyUp(editor,{key:'Escape'});
    if(mode==='away') {
      await user.click(screen.getByLabelText('3행 용어 설명'));
      await user.keyboard('{Escape}');
    }
    expect(screen.queryByLabelText('용어 설명 편집')).toBeNull();
    expect(document.activeElement).toBe(cell);
    expect(save).not.toHaveBeenCalled();
  }
});

it('편집 중 다른 사람이 같은 행을 저장해도 편집을 시작할 때의 버전으로 충돌을 검사한다',async()=>{
  const user=userEvent.setup(), save=vi.fn(async()=>false);
  const props={selected:[],disabled:false,save,select:vi.fn(),detail:vi.fn(),editing:vi.fn(),error:vi.fn()};
  const view=render(<DesignGrid rows={rows} {...props}/>);
  await user.dblClick(screen.getByLabelText('2행 용어 설명'));
  await user.type(screen.getByLabelText('용어 설명 편집'),'새 설명');
  view.rerender(<DesignGrid rows={[{...rows[0],version:2,definition:'먼저 쓴 설명'}]} {...props}/>);
  await user.keyboard('{Enter}');
  expect(save).toHaveBeenCalledWith([{line:2,version:1,values:{definition:'새 설명'}}]);
  expect(screen.getByDisplayValue('새 설명')).toBeTruthy();
});

it('설명 셀에 붙여넣은 쉼표는 다음 열의 약어를 바꾸지 않는다',()=>{
  const save=vi.fn(async()=>true);
  render(<DesignGrid rows={rows} selected={[]} disabled={false} save={save} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={vi.fn()}/>);
  fireEvent.paste(screen.getByLabelText('2행 용어 설명'),{clipboardData:{getData:()=> '구매자, 주문자 식별 번호'}});
  expect(save).toHaveBeenCalledWith([{line:2,version:1,values:{definition:'구매자, 주문자 식별 번호'}}]);
});

it('Excel 2행을 한 번에 붙이고 페이지 경계를 넘으면 일부만 쓰지 않는다',async()=>{
  const user=userEvent.setup(), save=vi.fn(async()=>true), error=vi.fn();
  render(<DesignGrid rows={rows} selected={[]} disabled={false} save={save} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={error}/>);
  const data={clipboardData:{getData:()=> '설명1\tA_NO\r\n설명2\tB_NO\r\n'}};
  fireEvent.paste(screen.getByLabelText('2행 용어 설명'),data);
  const ask=within(await screen.findByRole('dialog',{name:'여러 칸 붙여넣기'}));
  expect(save).not.toHaveBeenCalled();
  expect(ask.getByText(/2행 · 2열을 2행 용어 설명 칸부터/)).toBeTruthy();
  await user.click(ask.getByRole('button',{name:'2행에 붙여넣고 저장'}));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(save).toHaveBeenCalledWith([{line:2,version:1,values:{definition:'설명1',abbr:'A_NO'}},
    {line:3,version:1,values:{definition:'설명2',abbr:'B_NO'}}]);
  fireEvent.paste(screen.getByLabelText('3행 용어 설명'),data);
  expect(error).toHaveBeenCalled();
  expect(save).toHaveBeenCalledTimes(1);
});

it('원천 매핑 현황 한 목록을 열어 선택한 행만 용어 신청하고, 빈 행은 용어 등록 신청으로 넘긴다',async()=>{
  const user=userEvent.setup(), design={id:7,area:'',label:'원천 매핑 현황',revision:3,total:30050,created:'2026-12-15'};
  const sent:unknown[]=[], handed:unknown[]=[], navigate=vi.fn();
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/designs/master'))return json({design:7});
    if(url.endsWith('/designs'))return json([design]);
    if(url.includes('/designs/7?')) return json({design,matched:30050,ready:2000,empty:12,systems:{SHOP:2000,ERP:5},counts:{ready:2000},rows});
    if(url.endsWith('/requests')) {sent.push(JSON.parse(String(init?.body)));return json({batch:13,count:1});}
    if(url.endsWith('/registrations')) {handed.push(JSON.parse(String(init?.body)));return json({id:5,count:2,skipped:0});}
    return json({});
  }));
  render(<><StandardsMapping active onNavigate={navigate}/><ToastLayer/></>);
  const system=await screen.findByRole('combobox',{name:'원천 시스템 필터'});
  expect(screen.queryByRole('button',{name:/\d행 삭제/})).toBeNull();
  expect(screen.queryByRole('button',{name:/검색 결과.*삭제/})).toBeNull();
  expect(within(system).getAllByRole('option').map(o=>o.textContent)).toEqual(['전체 시스템 · 2,005','ERP · 5','SHOP · 2,000']);
  expect(screen.getByLabelText(/용어가 빈 행만/).closest('label')!.textContent).toContain('12');
  await user.click(await screen.findByLabelText('2행 선택'));
  await user.click(screen.getByRole('button',{name:'선택 1건 용어 신청 검토'}));
  const dialog=within(screen.getByRole('dialog'));
  expect(dialog.getByText('TEST_2')).toBeTruthy();
  expect(dialog.queryByText('TEST_3')).toBeNull();
  expect(sent).toHaveLength(0);
  await user.clear(dialog.getByLabelText('요청자'));
  await user.type(dialog.getByLabelText('요청자'),'모델링');
  await user.click(dialog.getByRole('button',{name:'1행 신청하기'}));
  expect(sent).toEqual([{author:'모델링',note:'',revision:3,lines:[2]}]);
  expect((await screen.findByText('신청 #13 보기')).getAttribute('href')).toContain('view=candidates&batch=13');
  await user.click(screen.getByLabelText(/용어가 빈 행만/));
  await waitFor(()=>expect(screen.getByRole('button',{name:/앞 100행 용어 등록 신청/})).toHaveProperty('disabled',false));
  expect(screen.getByRole('button',{name:/앞 100행 용어 등록 신청/}).dataset.tip).toContain('아직 매핑되지 않은 행을 앞에서부터 최대 100행');
  await user.click(screen.getByRole('button',{name:/앞 100행 용어 등록 신청/}));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(handed).toEqual([{filters:{q:'',state:'',system:'',column_filter:'',empty:true},author:'모델링'}]);
  expect(navigate).toHaveBeenCalledWith({page:'register',work:5});
});

it('목록에서 고른 행은 DEL_YN으로 지우고 삭제 상태에서 관리자 키로 복원한다',async()=>{
  const user=userEvent.setup(), design={id:7,area:'',label:'원천 매핑 현황',revision:3,total:2,created:''};
  const calls:[string,RequestInit|undefined][]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    calls.push([url,init]);
    if(url.endsWith('/designs/master'))return json({design:7});
    if(url.endsWith('/designs'))return json([design]);
    if(url.includes('/designs/7?')) {
      const deleted=new URL(url,'http://x').searchParams.get('state')==='deleted';
      return json({design,matched:deleted?1:2,ready:0,systems:{},counts:{ready:2,deleted:1},rows:deleted?[{...rows[0],state:'deleted'}]:rows});
    }
    if(url.endsWith('/remove')) return json({count:1});
    if(url.endsWith('/restore')) return json({count:1});
    return json({});
  }));
  render(<><StandardsMapping active onNavigate={vi.fn()}/><ToastLayer/></>);
  await user.click(await screen.findByLabelText('2행 선택'));
  await user.click(screen.getByRole('button',{name:'선택 1행 삭제'}));
  let dialog=within(screen.getByRole('dialog'));
  await user.clear(dialog.getByLabelText('요청자'));
  await user.type(dialog.getByLabelText('요청자'),'모델링');
  await user.click(dialog.getByRole('button',{name:'1행 삭제'}));
  expect(JSON.parse(String(calls.find(([url])=>url.endsWith('/remove'))![1]!.body))).toEqual({revision:3,author:'모델링',lines:[2]});
  await user.selectOptions(screen.getByRole('combobox',{name:'처리 상태'}),'deleted');
  await user.click(await screen.findByLabelText('2행 선택'));
  await user.click(screen.getByRole('button',{name:'선택 1행 복원'}));
  dialog=within(screen.getByRole('dialog'));
  await user.type(dialog.getByLabelText('관리자 키'),'secret');
  await user.click(dialog.getByRole('button',{name:'1행 복원'}));
  const [,init]=calls.find(([url])=>url.endsWith('/restore'))!;
  expect((init!.headers as Record<string,string>)['X-Standards-Key']).toBe('secret');
});

it('큰 파일도 바이트 본문으로 전송하며 실제 전송률과 서버 처리 단계를 표시한다',async()=>{
  const receive=vi.fn();
  class Upload {
    status=200;
    responseText=JSON.stringify({sheets:[],selected:0});
    upload={onprogress:(_:unknown)=>{},onload:()=>{}};
    onload=()=>{};
    open=vi.fn();
    getResponseHeader=()=> 'application/json';
    setRequestHeader=receive;
    send(bytes:ArrayBuffer) {
      receive(bytes.byteLength);
      this.upload.onprogress({loaded:32768,total:65536});
      this.upload.onload();
      this.onload();
    }
  }
  vi.stubGlobal('XMLHttpRequest',Upload);
  const progress=vi.fn();
  await readSheetFile(new File([new Uint8Array(65536)],'source.xlsx'),progress);
  expect(receive).toHaveBeenCalledWith('Content-Type','application/octet-stream');
  expect(receive).toHaveBeenCalledWith(65536);
  expect(progress).toHaveBeenCalledWith({stage:'파일 전송 중',percent:50});
  await waitFor(()=>expect(progress).toHaveBeenCalledWith({stage:expect.stringContaining('전송 100%')}));
});

it('빈 원천 매핑 현황도 목록 화면이고, 행 추가 창에서 고정 열 양식을 받아 넣기 전에 새 행·이미 있는 행 수를 센다',async()=>{
  const u=userEvent.setup(), design={id:7,area:'',label:'원천 매핑 현황',revision:1,total:0,created:''};
  const fetch=vi.fn(async(url:string)=>url.endsWith('/designs/master')?json({design:7}):url.endsWith('/designs')?json([design]):
    url.includes('/designs/7?')?json({design,matched:0,ready:0,systems:{},counts:{},rows:[]}):
    url.endsWith('/rows')?json({added:2,same:1,deleted:1,invalid:[],invalid_count:0,sample:[]}):
    url.includes('/columns/shape')?json({headers:['시스템','테이블','컬럼'],has_header:true,columns:{system:0,table:1,column:2},fields:[]}):
    json({sources:[],connected:true}));
  vi.stubGlobal('fetch',fetch);
  render(<><StandardsMapping active onNavigate={vi.fn()}/><ToastLayer/></>);
  expect(await screen.findByRole('heading',{name:'원천 컬럼이 아직 없습니다'})).toBeTruthy();
  expect(screen.queryByText('컬럼 목록 · 입력 형식 예시')).toBeNull();
  expect(screen.getByRole('link',{name:'추가 양식 내려받기'}).getAttribute('href')).toContain('/designs/template?mode=add');
  await u.click(screen.getAllByRole('button',{name:'행 추가'})[0]);
  const dialog = within(await screen.findByRole('dialog',{name:'원천 컬럼 더하기'}));
  expect(dialog.getByText(/고정 열 · 원천 시스템 · 원천 테이블 · 원천 컬럼 · 자료형 · 기존 한글명 · 기존 설명/)).toBeTruthy();
  expect(dialog.getByText('컬럼 목록 · 입력 형식 예시')).toBeTruthy();
  await u.click(dialog.getByText('조회 결과 행'));
  expect(dialog.getByText('조회 결과 행 · 입력 형식 예시')).toBeTruthy();
  await u.click(dialog.getByText('컬럼 목록'));
  expect(dialog.getByRole('button',{name:/0행 더하기/})).toHaveProperty('disabled',true);
  await u.click(dialog.getByRole('button',{name:'Excel에서 복사해 붙여 넣기'}));
  fireEvent.change(dialog.getByLabelText('원천 목록'),{target:{value:'시스템\t테이블\t컬럼\nSHOP\tORD\tA\nSHOP\tORD\tB'}});
  expect(await dialog.findByText(/이미 있음 1행/)).toBeTruthy();
  expect(dialog.getByText(/삭제된 원천 1행/)).toBeTruthy();
  expect(dialog.getByRole('button',{name:/2행 더하기/})).toHaveProperty('disabled',false);
  expect(fetch.mock.calls.some(([url])=>url.includes('apply=true')||url.includes('/suggest'))).toBe(false);
});

it('검색 결과 신청 검토는 서버가 거른 대상만 페이지별로 읽고 취소하면 신청하지 않는다',async()=>{
  const user=userEvent.setup(), design={id:7,revision:3,total:400};
  const fetch=vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/designs/master'))return json({design:7});
    if(url.includes('/designs/7?')) {
      const params=new URL(url,'http://x').searchParams;
      const preview=params.has('ready_only');
      return json({design,matched:preview?101:400,ready:101,systems:{},counts:{},rows:preview?[rows[params.get('offset')==='100'?1:0]]:rows});
    }
    return json({sources:[]});
  });
  vi.stubGlobal('fetch',fetch);
  render(<><StandardsMapping active onNavigate={vi.fn()}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button',{name:'신청 가능 101건 용어 신청 검토'}));
  const dialog=within(screen.getByRole('dialog'));
  expect(await dialog.findByText('TEST_2')).toBeTruthy();
  expect(dialog.queryByText('TEST_3')).toBeNull();
  await user.click(dialog.getByRole('button',{name:'다음'}));
  expect(await dialog.findByText('TEST_3')).toBeTruthy();
  await user.click(dialog.getByRole('button',{name:'돌아가기'}));
  expect(fetch.mock.calls.some(([url,init])=>url.includes('/suggest')||init?.method==='POST' && !url.endsWith('/requests/check'))).toBe(false);
});

it('상단 용어 등록 신청 탭도 선택한 행으로 팝업 없이 등록 작업만 연다', async()=>{
  const {default: Shell}=await import('../standards/StandardsShell');
  const user=userEvent.setup(), previous=window.location.href;
  const design={id:7,revision:3,total:2};
  rememberName('모델링');
  let configured=false;
  const writes:unknown[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/designs/master')) return json({design:7});
    if(url.includes('/designs/7?')) return json({design,matched:2,ready:2,systems:{},counts:{},rows});
    if(init?.method==='POST') {
      writes.push([url,JSON.parse(String(init.body))]);
      return json({id:4,count:1,skipped:0,reused:true});
    }
    if(url.endsWith('/registrations/4'))return json({id:4,author:'담당',created:'',documents:[],rows:[rows[1]]});
    return json({sources:[],configured});
  }));
  try {
    window.history.replaceState({},'', '?view=mapping');
    render(<Shell/>);
    await user.click(await screen.findByLabelText('3행 선택'));
    await user.click(screen.getByRole('link',{name:'용어 등록 신청'}));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByRole('button',{name:'작업 #4 이름 바꾸기'})).toBeTruthy();
    expect(screen.getByText('같은 행으로 하던 작업 #4이 있어 이어서 엽니다.')).toBeTruthy();
    expect(await screen.findByRole('button',{name:/1개 행 일괄 추천/})).toHaveProperty('disabled',true);
    configured=true;
    fireEvent.focus(window);
    await waitFor(()=>expect(screen.getByRole('button',{name:/1개 행 일괄 추천/})).toHaveProperty('disabled',false));
    expect(writes).toEqual([['/api/standards/designs/7/registrations',{lines:[3],author:'모델링'}]]);
  } finally { window.history.replaceState({},'',previous); }
});

it('시스템 필터를 연속 체크해도 창이 유지되고 늦게 도착한 이전 결과는 무시한다', async()=>{
  const user=userEvent.setup(), design={id:7,area:'',label:'원천 매핑 현황',revision:1,total:14,created:''};
  const page={design,matched:14,ready:2,systems:{'':10,ERP:2,SHOP:2},counts:{ready:2},rows};
  let release:(response:Response)=>void=()=>{};
  const slow=new Promise<Response>(resolve=>{release=resolve;});
  const calls:string[][]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    if(url.endsWith('/designs/master')) return json({design:7});
    if(!url.includes('/designs/7?')) return json({});
    const params=new URL(url,'http://x').searchParams;
    if(params.has('facet')) return json({values:['','ERP','SHOP'],partial:false});
    const values=JSON.parse(params.get('column_filter')||'{}').system?.values ?? [];
    calls.push(values);
    if(values.length===1 && values[0]==='ERP') return slow;
    return json({...page,matched:values.length===2?4:values[0]===''?10:14});
  }));
  render(<><StandardsMapping active onNavigate={vi.fn()}/><ToastLayer/></>);
  const select=await screen.findByRole('combobox',{name:'원천 시스템 필터'});
  expect(within(select).getByText('전체 시스템 · 14')).toBeTruthy();
  await user.click(screen.getByRole('button',{name:'원천 시스템 필터'}));
  const dialog=within(screen.getByRole('dialog'));
  await user.click(await dialog.findByLabelText('ERP'));
  await waitFor(()=>expect(calls.at(-1)).toEqual(['ERP']));
  await user.click(dialog.getByLabelText('SHOP'));
  expect(await screen.findByText('4행')).toBeTruthy();
  release(json({...page,matched:2}));
  await user.click(dialog.getByText('닫기'));
  expect(screen.getByText('4행')).toBeTruthy();
  await user.selectOptions(select,within(select).getByText('미지정 · 10'));
  expect(await screen.findByText('10행')).toBeTruthy();
  expect(calls.at(-1)).toEqual(['']);
});

function bulkFixture(many=false) {
  const design={id:7,revision:4,total:50000};
  const previews:Record<string,unknown>[]=[], saved:Record<string,unknown>[]=[];
  const summary={matched:327,excluded:1,locked:1,linked:82,retained:82,target:243,groups:3,group_size:100,
    documents:[1],with_evidence:160,without_evidence:83,estimate:{logical_calls_before_retries:649},
    scope_digest:'digest',revision:4,linked_documents:[{id:1,rows:160}]};
  const job={...summary,id:17,created:'2026-12-19T00:00:00Z',prompt:'확인 지시'};
  let conflict=false;
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/designs/master'))return json({design:7});
    if(url.endsWith('/designs'))return json([design]);
    if(url.endsWith('/sources'))return json({sources:[{id:1,folder:'',domain:'설비',title:'설계서'}]});
    if(url.includes('/designs/7?')) {
      const offset=Number(new URL(url,'http://test').searchParams.get('offset'));
      return json({design,matched:327,ready:0,counts:{},systems:{SHOP:327},rows:rows.map(r=>({...r,line:r.line+offset}))});
    }
    if(url.endsWith('/recommendations/preview')) {
      const body=JSON.parse(String(init?.body));previews.push(body);
      if(many) return json({...summary,documents:body.documents ?? [],requires_document_choice:!body.documents,
        linked_documents:Array.from({length:61},(_,i)=>({id:i+1,rows:2}))});
      return json({...summary,documents:body.documents ?? [1],requires_document_choice:false});
    }
    if(url.endsWith('/recommendations') && init?.method==='POST') {
      saved.push(JSON.parse(String(init.body)));
      if(conflict)return new Response(JSON.stringify({detail:'원천 판 변경'}),{status:409});
      return json(job);
    }
    if(url.endsWith('/recommendations')) return json([job]);
    if(url.endsWith('/recommendations/17'))return json(job);
    if(url.includes('recommendations/17/rows?'))return json({rows:[{...rows[0],column:url.includes('after_line=2')?'다음 컬럼':'첫 컬럼'}]});
    return json({});
  }));
  render(<><StandardsMapping active onNavigate={vi.fn()}/><ToastLayer/></>);
  return {previews,saved,conflict:()=>{conflict=true;}};
}

it('대량 선택은 여러 페이지에서 누적하고 필터 전체 전환과 제외를 구분한다',async()=>{
  const user=userEvent.setup(), {previews,saved}=bulkFixture();
  await user.click(await screen.findByLabelText('2행 선택'));
  await user.click(screen.getByRole('button',{name:'대량 추천 준비'}));
  expect(screen.queryByRole('button',{name:/\d행 삭제/})).toBeNull();
  await user.click(screen.getByRole('button',{name:'다음'}));
  await user.click(await screen.findByLabelText('102행 선택'));
  await user.click(screen.getByRole('button',{name:'2행 미리보기'}));
  await screen.findByText('원천 160행 연결');
  expect(previews[0]).toMatchObject({lines:[2,102],revision:4});
  await user.click(screen.getByRole('button',{name:'취소'}));
  await user.click(screen.getByRole('button',{name:'필터 전체 선택'}));
  await user.click(screen.getByLabelText('102행 선택'));
  await user.click(screen.getByRole('button',{name:'326행 미리보기'}));
  await screen.findByText('원천 160행 연결');
  expect(previews[1]).toMatchObject({filters:{empty:false},exclude_lines:[102]});
  expect(previews[1]).not.toHaveProperty('lines');
  await user.click(screen.getByLabelText('설계서'));
  await user.type(screen.getByLabelText('대량 작업에 고정할 지시 (선택)'),'확인 지시');
  expect(screen.queryByRole('button',{name:/행 초안 저장/})).toBeNull();
  await user.click(screen.getByRole('button',{name:'대상 다시 계산'}));
  await user.click(await screen.findByRole('button',{name:'243행 초안 저장'}));
  expect(saved).toEqual([{...previews[2],documents:[],prompt:'확인 지시',scope_digest:'digest',request_key:expect.any(String)}]);
  await screen.findByText(/초안 #17에 243행을 저장/);
  expect(screen.getByRole('link',{name:'작업표 열기'}).getAttribute('href')).toContain('view=register&bulk=17');
});

it('필터 변경은 전체 선택을 해제하고 판 충돌 뒤에는 다시 계산해야 저장할 수 있다',async()=>{
  const user=userEvent.setup(), state=bulkFixture();
  await user.click(await screen.findByRole('button',{name:'대량 추천 준비'}));
  await user.click(screen.getByRole('button',{name:'필터 전체 선택'}));
  await user.click(screen.getByLabelText(/용어가 빈 행만/));
  await waitFor(()=>expect(screen.getByRole('button',{name:'0행 미리보기'})).toHaveProperty('disabled',true));
  await user.click(screen.getByLabelText('현재 페이지 선택'));
  await user.click(screen.getByRole('button',{name:'2행 미리보기'}));
  await user.click(await screen.findByLabelText(/이미 매핑된 행도 재검토/));
  await user.click(screen.getByRole('button',{name:'대상 다시 계산'}));
  state.conflict();
  await user.click(await screen.findByRole('button',{name:'243행 초안 저장'}));
  expect(state.saved[0]).toMatchObject({lines:[2,3],include_linked:true,documents:[1]});
  await screen.findByText('원천 판 변경');
  expect(screen.queryByRole('button',{name:/행 초안 저장/})).toBeNull();
});

it('연결 문서 60개 초과 시 문서 범위를 명시해야 초안을 저장할 수 있다',async()=>{
  const user=userEvent.setup(), state=bulkFixture(true);
  await user.click(await screen.findByRole('button',{name:'대량 추천 준비'}));
  await user.click(screen.getByLabelText('현재 페이지 선택'));
  await user.click(screen.getByRole('button',{name:'2행 미리보기'}));
  await screen.findByText(/연결 문서가 61개/);
  expect(screen.getByRole('button',{name:/행 초안 저장/})).toHaveProperty('disabled',true);
  await user.type(screen.getByLabelText('대량 작업에 고정할 지시 (선택)'),'기준');
  await user.click(screen.getByRole('button',{name:'대상 다시 계산'}));
  expect(await screen.findByRole('button',{name:/행 초안 저장/})).toHaveProperty('disabled',true);
  await user.click(screen.getByLabelText('설계서'));
  await user.click(screen.getByRole('button',{name:'대상 다시 계산'}));
  await user.click(await screen.findByRole('button',{name:'243행 초안 저장'}));
  expect(state.saved[0]).toMatchObject({documents:[1]});
});

it('신청 전에 어긋난 용어를 모두 보이고, 그 행으로 가거나 보류한 채 나머지만 신청한다',async()=>{
  const user=userEvent.setup(), design={id:7,revision:3,total:400}, sent:Record<string,unknown>[]=[];
  const fetch=vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/designs/master'))return json({design:7});
    if(url.endsWith('/requests/check'))return json({dictionary_version:7,rows:101,ready:99,terms:40,held:2,held_lines:[2,3],conflicts_total:1,conflicts:[{name:'고객번호',message:'2행과 3행의 용어 설명·약어·도메인이 다릅니다.',
      lines:[2,3],count:2,fields:[{label:'용어 설명',total:2,values:[{value:'거래 고객 번호',count:1,line:2},{value:'고객 등급 번호',count:1,line:3}]}]}]});
    if(url.endsWith('/requests')){sent.push(JSON.parse(String(init?.body)));return json({batch:9,count:40});}
    if(url.includes('/designs/7?'))return json({design,matched:new URL(url,'http://x').searchParams.has('ready_only')?101:400,ready:101,systems:{},counts:{},rows});
    return json({sources:[]});
  });
  vi.stubGlobal('fetch',fetch);
  rememberName('담당자');
  render(<><StandardsMapping active onNavigate={vi.fn()}/><ToastLayer/></>);
  const open=()=>user.click(screen.getByRole('button',{name:'신청 가능 101건 용어 신청 검토'}));
  await screen.findByRole('button',{name:'신청 가능 101건 용어 신청 검토'});
  await open();
  let panel=within(await screen.findByRole('region',{name:'함께 신청할 수 없는 행'}));
  expect(panel.getByText('고객 등급 번호')).toBeTruthy();
  expect(screen.getByRole('button',{name:'101행 신청하기'})).toHaveProperty('disabled',true);
  await user.click(panel.getByRole('button',{name:'이 용어 행 보기'}));
  expect(screen.queryByRole('dialog')).toBeNull();
  await waitFor(()=>expect(fetch.mock.calls.some(([url])=>url.includes('/designs/7?') && new URL(url,'http://x').searchParams.get('q')==='고객번호')).toBe(true));
  await user.click(await screen.findByRole('button',{name:'전체 필터 해제'}));
  await waitFor(()=>expect(screen.getByRole('button',{name:'신청 가능 101건 용어 신청 검토'})).toHaveProperty('disabled',false));
  await open();
  panel=within(await screen.findByRole('region',{name:'함께 신청할 수 없는 행'}));
  await user.click(panel.getByRole('checkbox',{name:/2행은 보류하고 나머지 99행만 신청/}));
  const review=within(screen.getByRole('table',{name:'신청 가능 용어'}));
  expect(review.getAllByText('보류').map(mark=>mark.closest('td')?.textContent?.slice(0,2))).toEqual(rows.filter(row=>[2,3].includes(row.line)).map(row=>row.line+'행'));
  await user.click(screen.getByRole('button',{name:'99행 신청하기'}));
  await waitFor(()=>expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({count:101,held:2,held_lines:[2,3],dictionary_version:7});
  expect(await screen.findByText(/확인이 필요한 2행은 보류했습니다/)).toBeTruthy();
});

it('열 구성을 바꾸면 보이는 칸만 키보드로 오가고, 붙여넣기는 숨긴 열을 건너뛴다',async()=>{
  const save=vi.fn(async()=>true), user=userEvent.setup();
  render(<DesignGrid rows={rows} selected={[]} disabled={false} save={save} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={vi.fn()} hide={['definition','words','basis','english']}/>);
  expect(screen.queryByLabelText('2행 용어 설명')).toBeNull();
  screen.getByLabelText('2행 용어').focus();
  await user.keyboard('{ArrowRight}');
  expect(document.activeElement).toBe(screen.getByLabelText('2행 영문 컬럼명 / 약어'));
  fireEvent.paste(screen.getByLabelText('2행 용어'),{clipboardData:{getData:()=> '주문번호\tORD_NO'}});
  await user.click(await screen.findByRole('button',{name:'1행에 붙여넣고 저장'}));
  expect(save).toHaveBeenCalledWith([{line:2,version:1,values:{name:'주문번호',abbr:'ORD_NO'}}]);
});
