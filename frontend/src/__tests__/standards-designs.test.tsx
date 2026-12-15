import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import StandardsMapping from '../standards/StandardsMapping';
import DesignGrid from '../standards/DesignGrid';
import type { Row } from '../standards/designs';
import { readSheetFile } from '../standards/api';

const rows:Row[] = [2,3].map(line=>({
  column:'TEST_'+line, line, version:1, system:'SHOP', schema:'', table:'ORD', name:'고객번호', abbr:'CUST_NO',
  datatype:'',sample:'',state:'ready',domain:'번호 V20',words:'고객+번호',candidates:[],korean:'',basis:'단어 조합',
}));
const json = (value:unknown)=>new Response(JSON.stringify(value));
afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.restoreAllMocks();});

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
  vi.spyOn(window,'confirm').mockReturnValue(true);
  render(<DesignGrid rows={rows} selected={[]} disabled={false} save={save} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={vi.fn()}/>);
  fireEvent.paste(screen.getByLabelText('2행 용어 설명'),{clipboardData:{getData:()=> '구매자, 주문자 식별 번호'}});
  expect(save).toHaveBeenCalledWith([{line:2,version:1,values:{definition:'구매자, 주문자 식별 번호'}}]);
});

it('Excel 2행을 한 번에 붙이고 페이지 경계를 넘으면 일부만 쓰지 않는다',async()=>{
  const save=vi.fn(async()=>true), error=vi.fn();
  vi.spyOn(window,'confirm').mockReturnValue(true);
  render(<DesignGrid rows={rows} selected={[]} disabled={false} save={save} select={vi.fn()} detail={vi.fn()} editing={vi.fn()} error={error}/>);
  const data={clipboardData:{getData:()=> '설명1\tA_NO\r\n설명2\tB_NO\r\n'}};
  fireEvent.paste(screen.getByLabelText('2행 용어 설명'),data);
  expect(save).toHaveBeenCalledWith([{line:2,version:1,values:{definition:'설명1',abbr:'A_NO'}},
    {line:3,version:1,values:{definition:'설명2',abbr:'B_NO'}}]);
  fireEvent.paste(screen.getByLabelText('3행 용어 설명'),data);
  expect(error).toHaveBeenCalled();
  expect(save).toHaveBeenCalledTimes(1);
});

it('다른 PC에서 만든 작업표를 열어 선택한 행만 용어 신청한다',async()=>{
  const user=userEvent.setup(), design={id:7,area:'',label:'테스트 원천',revision:3,total:30050,created:'2026-12-15'};
  const sent:unknown[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/designs'))return json([design]);
    if(url.includes('/designs/7?')) return json({design,matched:30050,ready:2000,systems:{SHOP:2000},counts:{ready:2000},rows});
    if(url.endsWith('/requests')) {sent.push(JSON.parse(String(init?.body)));return json({batch:13,count:1});}
    return json({});
  }));
  render(<StandardsMapping active onNavigate={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:/테스트 원천/}));
  await user.click(await screen.findByLabelText('2행 선택'));
  await user.click(screen.getByRole('button',{name:'선택 1건 용어 신청'}));
  const dialog=within(screen.getByRole('dialog'));
  await user.type(dialog.getByLabelText('요청자'),'모델링');
  await user.click(dialog.getByRole('button',{name:'1행 신청하기'}));
  expect(sent).toEqual([{author:'모델링',note:'',revision:3,lines:[2]}]);
  expect((await screen.findByText('신청 #13 보기')).getAttribute('href')).toContain('view=candidates&batch=13');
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

it('가져오기 형식에 따라 예시만 바꾸고 작업표나 모델 요청은 만들지 않는다',async()=>{
  const u=userEvent.setup(),fetch=vi.fn(async(url:string)=>url.endsWith('/designs')?json([]):json({sources:[],connected:true}));
  vi.stubGlobal('fetch',fetch);
  render(<StandardsMapping active onNavigate={vi.fn()}/>);
  expect(screen.getByText('컬럼 목록 · 입력 형식 예시')).toBeTruthy();
  expect(screen.getByText('고객 번호')).toBeTruthy();
  await u.click(screen.getByText('조회 결과 행'));
  expect(screen.getByText('조회 결과 행 · 입력 형식 예시')).toBeTruthy();
  expect(screen.getByText('C028')).toBeTruthy();
  expect(screen.getByRole('button',{name:'사전으로 이름 찾기'})).toHaveProperty('disabled',true);
  expect(fetch.mock.calls.some(([url])=>url.includes('/columns')||url.includes('/suggest'))).toBe(false);
});
