import { useState } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import StandardsEvidence from '../standards/StandardsEvidence';
import StandardsReview from '../standards/StandardsReview';
import type { WorkRow } from '../standards/register';
import { memoryStorage } from './testEnv';
import { ToastLayer } from '../ui';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {status});
const source = {id:7, title:'판매.xlsx', domain:'판매', folder:'원천', format:'xlsx', size:100, links:0, pages:0, created:''};
const memo = {...source,id:9,title:'인터뷰',folder:'참고',format:'note'};
const left = {source:7,title:source.title,id:10,location:'컬럼 3행',quote:'CUST_NO'};
const right = {source:9,title:memo.title,id:11,location:'메모',quote:'고객 식별 번호'};
const catalog = {sources:[source,memo],connected:true};
const click = async (u: ReturnType<typeof userEvent.setup>, name: string | RegExp) =>
  u.click(await screen.findByRole('button',{name}));
const evidence = () => render(<><StandardsEvidence active route={{page:'evidence'}} onNavigate={() => {}}/><ToastLayer/></>);
const open = async (u: ReturnType<typeof userEvent.setup>, name: string) => u.click(await screen.findByRole('button',{name:'폴더 ' + name}));

afterEach(() => {cleanup();vi.unstubAllGlobals();});

it('미설정 상태에서도 질문과 분석 위치를 알려 주고 모델은 호출하지 않는다', async () => {
  const u = userEvent.setup();
  const fetch = vi.fn(async (url: string) => url.endsWith('/sources') ? json({...catalog,connected:false}) :
    url.includes('/links?') ? json([]) : json({}));
  vi.stubGlobal('fetch',fetch);
  evidence();
  await open(u,'참고');
  await click(u,'인터뷰 AI 분석');
  const modal = within(await screen.findByRole('dialog'));
  expect(modal.getByText(/생성 모델 미설정/)).toBeTruthy();
  expect((modal.getByRole('button',{name:'요약·사전 후보 찾기'}) as HTMLButtonElement).disabled).toBe(true);
  expect(fetch.mock.calls.every(([url]) => !url.includes('/analysis') && !url.includes('/ai/'))).toBe(true);
});

it('업무 자료 질문에서 원문을 열고, 연결 추천은 양쪽을 확인한 후에만 저장한다', async () => {
  const u = userEvent.setup();
  const posts: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') posts.push(url);
    if (url.endsWith('/sources')) return json(catalog);
    if (url.includes('/links?')) return json([]);
    if (url.endsWith('/ai/question')) {
      expect(JSON.parse(String(init?.body))).toEqual({domain:'판매',question:'CUST_NO란?'});
      return json({answer:'구매자를 구분합니다.',citations:[right],searched:2});
    }
    if (url.endsWith('/9/reader?passage=11')) return json({item:memo,focus:{location:'메모',body:right.quote},sheets:[]});
    if (url.endsWith('/7/relations?offset=0')) return json({offset:0,end:1,total:1,links:[{left,right,reason:'고객 식별 기준'}]});
    if (url.endsWith('/7/links')) {
      expect(JSON.parse(String(init?.body))).toEqual({target:9,enabled:true});
      return json({saved:true});
    }
    return json({});
  }));
  evidence();
  await open(u,'원천');
  await screen.findByRole('button',{name:'판매.xlsx'});
  await u.type(screen.getByLabelText('업무 자료에 질문'),'CUST_NO란?');
  expect(posts).toEqual([]);
  await click(u,'AI에게 묻기');
  await click(u,/인터뷰 · 메모 · 원문 열기/);
  const reader = within(await screen.findByRole('dialog',{name:'인터뷰'}));
  await u.click(reader.getByRole('button',{name:'닫기'}));
  await click(u,'판매.xlsx AI 분석');
  await click(u,'문서 연결 추천');
  await screen.findByText('고객 식별 기준');
  expect(within(screen.getByRole('dialog')).getAllByRole('button',{name:/원문 열기/})).toHaveLength(2);
  expect(posts).toHaveLength(2);
  await click(u,'두 문서 연결');
  expect(await screen.findByText('연결됨')).toBeTruthy();
  expect(posts[2]).toBe('/api/standards/sources/7/links');
});

it('미등록 개념은 정의를 옮기고 충돌하는 영문 약어도 보여 주되 직접 요청하기 전에는 저장하지 않는다', async () => {
  memoryStorage();
  const u = userEvent.setup();
  const writes: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json(catalog);
    if (url.endsWith('/dictionary')) return json({words:{fingerprint:'word-base'}});
    if (url.includes('/links?')) return json([]);
    if (url.endsWith('/9/analysis?offset=0')) return json({offset:0,end:1,total:1,topic:'온라인 판매',summary:'회원 구분',
      citation:right,concepts:[{kind:'words',name:'식별',known:false,definition:'서로 구별하기',citation:right}]});
    if (url.endsWith('/ai/word')) return json({options:[{english:'Identification',abbr:'ID',reason:'식별자',used:['아이디']}]});
    if (url.endsWith('/words/check')) return json({conflict:''});
    if (init?.method === 'POST') writes.push(url);
    return json({});
  }));
  evidence();
  await open(u,'참고');
  await click(u,'인터뷰 AI 분석');
  await click(u,'요약·사전 후보 찾기');
  await click(u,'등록 요청 작성');
  expect((screen.getByLabelText('단어 정의') as HTMLTextAreaElement).value).toBe('서로 구별하기');
  await waitFor(() => expect((screen.getByRole('button',{name:'AI 영문명·약어 추천'}) as HTMLButtonElement).disabled).toBe(false));
  await click(u,'AI 영문명·약어 추천');
  expect(await screen.findByText(/같은 약어 사용 중 · 아이디/)).toBeTruthy();
  await click(u,'입력란에 넣기');
  expect((screen.getByLabelText('영문 약어') as HTMLInputElement).value).toBe('ID');
  expect((screen.getByLabelText('영문') as HTMLInputElement).value).toBe('Identification');
  expect(writes).toHaveLength(0);
});

it('선택한 후보만 다섯 건씩 나눠 의견을 붙이며 관리자의 승인 API는 호출하지 않는다', async () => {
  const u = userEvent.setup();
  const calls: number[][] = [];
  const items = Array.from({length:6}, (_,i) => ({id:i+1,batch:5,kind:'words',action:'add',name:'고객'+i,after:{name:'고객'+i},warnings:[]}));
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/ai/status')) return json({configured:true,connections:[
      {key:'primary',label:'기본',model_id:'a',reasoning:'auto'},
      {key:'secondary',label:'검토용',model_id:'b',reasoning:'low'}]});
    if (url.endsWith('/batches')) return json([{id:5,kind:'words',author:'검토자',count:6,additions:6,edits:0,deletions:0}]);
    if (url.includes('/changes?')) return json({total:6,items});
    expect(url).toBe('/api/standards/ai/review');
    const {ids,connection,effort} = JSON.parse(String(init?.body));
    expect([connection,effort]).toEqual(['secondary','high']);
    calls.push(ids);
    return json({reviews:ids.map((id: number) => ({id,note:'중복 의견 '+id,attention:true,comparison:{name:'고객',abbr:'CUST'}}))});
  }));
  render(<><StandardsReview onNavigate={() => {}}/><ToastLayer/></>);
  await u.click(await screen.findByLabelText('현재 페이지 모두 선택'));
  expect(calls).toHaveLength(0);
  await u.selectOptions(screen.getByLabelText('생성 모델'),'secondary');
  await u.selectOptions(screen.getByLabelText('추론 강도'),'high');
  await click(u,'선택 6건 AI 검토');
  expect(await screen.findByText(/중복 의견 6/)).toBeTruthy();
  expect(calls).toEqual([[1,2,3,4,5],[6]]);
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('용어 등록 신청은 추천 전 행만 AI에 묻고 표준·비표준 후보를 나눠 보이며 고른 후보를 확정 용어에 적는다', async () => {
  const u = userEvent.setup();
  const base = {version:1,system:'MNT',schema:'',table:'EQUIPMENT',korean:'',datatype:'',sample:'',basis:'',candidates:[],domain:'',words:'',abbr:'',name:''};
  const candidate = (name: string, origin: string, extra = {}) => ({name,origin,definition:name+' 설명',reason:'',words:'',abbr:origin==='standard'?'EQUIP_AST_NO':'',
    english:origin==='standard'?'Equipment Asset Number':'',unknown:origin==='standard'?[]:['장비'],pieces:origin==='standard'?[]:[{text:'장비',kind:'unknown',name:''},{text:'고유',kind:'word',name:'고유'},{text:'번호',kind:'word',name:'번호'}],domain:'번호 V25',domains:['번호 V25'],compare:[],...extra});
  const rows = [{...base,line:1,column:'EQNO',state:'missing',proposal:null},
    {...base,line:2,column:'MEMO_TXT',state:'missing',proposal:{standard:[],nonstandard:[],errors:{standard:'없음'},at:'',documents:[9]}}];
  const asked: number[] = [], chosen: Record<string, unknown>[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/ai/status')) return json({configured:true});
    if (url.endsWith('/registrations/5')) return json({id:5,design:{id:7,revision:1,total:2},author:'모델링',created:'2026-12-18T00:00:00+00:00',
      prompt:'',documents:[9],linked:[{id:9,tokens:['EQNO'],rows:1,자료:'인터뷰/정비'}],names:{9:'인터뷰/정비'},rows});
    if (url.endsWith('/agent')) {
      const body=JSON.parse(String(init?.body));
      if (!body.initial) return json({action:'answer',message:'번호의 목적입니다.',citation:'1행 · 설비 자산 번호'});
      return json({action:'suggest',lines:[1],queries:{1:['설비']},instruction:'정비'});
    }
    if (url.endsWith('/suggest')) {
      expect(JSON.parse(String(init?.body))).toMatchObject({queries:['설비'],version:1,instruction:'정비'});
      asked.push(Number(url.split('/rows/')[1].split('/')[0]));
      return json({standard:[candidate('설비 자산 번호','standard',{citation:'정비 · 1~8줄 “순서대로”',target:{source:9,passage:3,quote:'순서대로'}})],
        nonstandard:[candidate('장비 고유 번호','nonstandard')],errors:{},at:'',documents:[9],version:1});
    }
    if (url.endsWith('/choose')) {
      const body = JSON.parse(String(init?.body));
      chosen.push(body);
      return json({...rows[0],...body,abbr:'EQUIP_AST_NO',state:'reviewed',basis:'AI 표준 용어 추천',version:2});
    }
    return json({sources:[],connected:true});
  }));
  const {default: Register} = await import('../standards/StandardsRegister');
  render(<><Register active work={5} onNavigate={() => {}}/><ToastLayer/></>);
  await click(u,/1개 행 일괄 추천/);
  await waitFor(() => expect(asked).toEqual([1]));
  const standard = await screen.findByRole('button',{name:'설비 자산 번호'});
  expect(screen.getByRole('button',{name:'장비 고유 번호'}).closest('.term-choice')!.className).toContain('is-inferred');
  expect(standard.closest('td')!.className).toContain('term-col is-standard');
  expect(screen.getByRole('button',{name:'장비 고유 번호'}).closest('td')!.className).toContain('term-col is-nonstandard');
  expect(screen.getByRole('columnheader',{name:/^표준 용어 추천/}).className).toContain('is-standard');
  expect(screen.getByRole('columnheader',{name:/^비표준 용어 추천/}).className).toContain('is-nonstandard');
  expect(screen.getByRole('button',{name:'장비 고유 번호'}).querySelector('.is-nonstandard')?.textContent).toBe('장비');
  expect(screen.getByRole('button',{name:'장비 단어 신청'})).toBeTruthy();
  await u.click(standard);
  await waitFor(() => expect(chosen).toHaveLength(1));
  expect(chosen[0]).toMatchObject({line:1,version:1,name:'설비 자산 번호',origin:'standard',english:'Equipment Asset Number',
    domain:'번호 V25',target:{source:9,passage:3,quote:'순서대로'}});
  await waitFor(()=>expect(screen.getByLabelText('1행 확정 용어').textContent).toContain('설비 자산 번호'));
  for(const name of [/영문명/,/영문 약어/,/용어 설명/])expect(screen.queryByRole('columnheader',{name})).toBeNull();
  expect(screen.getByRole('button',{name:'설비 자산 번호'}).getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('button',{name:/1행 신청/})).toHaveProperty('disabled',false);
  await u.type(screen.getByLabelText('표준화 도우미에게 요청'),'1행 추천 이유가 뭐야?{Enter}');
  expect(await screen.findByText(/번호의 목적입니다/)).toBeTruthy();
  expect(asked).toEqual([1]);
  expect(chosen).toHaveLength(1);
});

it('빈 자료실에는 예시 폴더 구성을 보여 주고, 누르면 그 구성대로 폴더와 설명을 만든다', async () => {
  const u = userEvent.setup();
  const saved: {domain: string; path: string; note: string}[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[],folders:saved,connected:false});
    if (url.endsWith('/folders')) {const body = JSON.parse(String(init?.body)); saved.push(body); return json(body);}
    return json({});
  }));
  evidence();
  const guide = within(await screen.findByRole('region',{name:'폴더 구성 예시'}));
  expect(guide.getByText('설비관리 / 인터뷰')).toBeTruthy();
  expect(guide.getByText(/5_업무메모\.txt/)).toBeTruthy();
  await u.clear(guide.getByLabelText('최상위 폴더'));
  await u.type(guide.getByLabelText('최상위 폴더'),'품질');
  await u.click(guide.getByRole('button',{name:'이 구성으로 폴더 만들기'}));
  expect(await screen.findByText(/폴더 5개를 만들었습니다/)).toBeTruthy();
  expect(saved.map(f => f.domain + ':' + f.path)).toEqual(['품질:','품질:설계','품질:설계/원천','품질:정의서','품질:인터뷰','품질:코드']);
  expect(await screen.findByRole('button',{name:'폴더 정의서'})).toBeTruthy();
});

it('트리에서 폴더를 오른쪽 클릭해 하위 폴더를 만들고 이름 칸에서 Enter로 저장한다', async () => {
  const u = userEvent.setup();
  const saved: {domain: string; path: string; note: string}[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[source],folders:[],root:'/표준/업무자료',connected:true});
    if (url.endsWith('/folders') && init?.method === 'POST') {const body = JSON.parse(String(init.body)); saved.push(body); return json(body);}
    return json({});
  }));
  evidence();
  fireEvent.contextMenu(await screen.findByLabelText('트리에서 판매 선택'));
  const menu = within(await screen.findByRole('menu'));
  expect(menu.getByRole('menuitem',{name:'여기에 파일 올리기'})).toBeTruthy();
  expect(menu.queryByRole('menuitem',{name:'빈 폴더 지우기'})).toBeNull();
  await u.click(menu.getByRole('menuitem',{name:'새 하위 폴더'}));
  const create = within(await screen.findByRole('dialog',{name:'새 폴더'}));
  await u.type(create.getByLabelText('폴더 이름'),'정의서{Enter}');
  await waitFor(() => expect(saved.length).toBe(1));
  expect(saved[0]).toMatchObject({domain:'판매',path:'정의서'});
});

it('탐색기에서 끌어온 파일을 폴더 위에 놓으면 그 폴더에 올린다', async () => {
  const uploads: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[source],folders:[],root:'/표준/업무자료',connected:true});
    if (url.includes('/sources/file?')) {
      const query = new URLSearchParams(url.split('?')[1]);
      uploads.push(query.get('domain') + '|' + query.get('folder') + '|' + query.get('filename'));
      expect(init?.headers).toMatchObject({'Content-Type':'application/octet-stream'});
      return json({id:20,duplicate:false,size:1,empty:0});
    }
    return json({});
  }));
  evidence();
  const row = await screen.findByRole('button',{name:'폴더 원천'});
  const file = new File(['abc'],'정의.pdf',{type:'application/pdf'});
  const hidden = new File(['x'],'.임시.txt');
  fireEvent.drop(row,{dataTransfer:{types:['Files'],files:[file,hidden],items:[]}});
  expect(await screen.findByText(/건 올렸습니다/)).toBeTruthy();
  expect(uploads).toHaveLength(1);
  expect(uploads).toEqual(['판매|원천|정의.pdf']);
});

it('자료를 폴더로 끌어다 옮기거나 메뉴로 옮기고, 확인한 뒤에만 지운다', async () => {
  const u = userEvent.setup();
  const calls: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[source,memo],folders:[{domain:'판매',path:'코드',note:''}],root:'/표준/업무자료',connected:true});
    if (url.endsWith('/move')) {calls.push('move ' + url.split('/').slice(-2)[0] + ' ' + init?.body); return json({id:7,path:'판매/코드/판매.xlsx',moved:true});}
    if (init?.method === 'DELETE') {calls.push('delete ' + url.split('/').pop()); return json({removed:1});}
    return json({});
  }));
  evidence();
  const target = await screen.findByRole('button',{name:'폴더 코드'});
  const store = new Map<string,string>();
  const transfer = {types:['application/x-standards-source'],getData:(type: string) => store.get(type) ?? '',setData:(type: string,value: string) => {store.set(type,value);},files:[],items:[]};
  await open(u,'원천');
  const row = (await screen.findByRole('button',{name:'판매.xlsx'})).closest('.fi-file')!;
  fireEvent.dragStart(row,{dataTransfer:transfer});
  await u.click(screen.getByRole('button',{name:'상위 폴더'}));
  fireEvent.drop(await screen.findByRole('button',{name:'폴더 코드'}),{dataTransfer:transfer});
  expect(await screen.findByText('판매.xlsx 파일을 판매 / 코드(으)로 옮겼습니다.')).toBeTruthy();
  expect(calls).toEqual(['move 7 {"domain":"판매","folder":"코드"}']);
  expect(target).toBeTruthy();

  await open(u,'원천');
  await u.click(screen.getByRole('button',{name:'판매.xlsx 더보기'}));
  await u.click(await screen.findByRole('menuitem',{name:'지우기'}));
  const confirm = within(await screen.findByRole('dialog',{name:'파일 지우기'}));
  expect(calls).toHaveLength(1);
  await u.click(confirm.getByRole('button',{name:'지우기'}));
  expect(await screen.findByText('판매.xlsx 파일을 지웠습니다.')).toBeTruthy();
  expect(calls[1]).toBe('delete 7');
});

it('메뉴의 폴더 선택으로도 자료를 옮긴다', async () => {
  const u = userEvent.setup();
  const bodies: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[source],folders:[{domain:'판매',path:'코드',note:''}],root:'/표준/업무자료',connected:true});
    if (url.endsWith('/move')) {bodies.push(String(init?.body)); return json({id:7,path:'x',moved:true});}
    return json({});
  }));
  evidence();
  await open(u,'원천');
  await u.click(await screen.findByRole('button',{name:'판매.xlsx 더보기'}));
  await u.click(await screen.findByRole('menuitem',{name:'다른 폴더로 옮기기'}));
  const dialog = within(await screen.findByRole('dialog',{name:'다른 폴더로 옮기기'}));
  await u.selectOptions(dialog.getByRole('combobox'),'판매 / 코드');
  await u.click(dialog.getByRole('button',{name:'옮기기'}));
  expect(await screen.findByText('판매.xlsx 파일을 판매 / 코드(으)로 옮겼습니다.')).toBeTruthy();
  expect(bodies).toEqual(['{"domain":"판매","folder":"코드"}']);
});

function explorer(calls: string[]) {
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    const folders = [{domain:'판매',path:'원천',note:''},{domain:'판매',path:'코드',note:''}];
    if (url.endsWith('/sources')) return json({sources:[source,{...memo,folder:'원천'}],folders,root:'/표준/업무자료',connected:true});
    if (url.includes('/sources/') && init?.method === 'POST') {calls.push(url.split('/').slice(-1)[0] + ' ' + url.split('/').slice(-2)[0] + ' ' + init.body); return json({id:1,path:'x',moved:true});}
    if (url.includes('/folders/move')) {calls.push('folder ' + init?.body); return json({domain:'판매',path:'코드/원천',moved:true});}
    if (init?.method === 'DELETE') {calls.push('delete ' + url.split('/').pop()); return json({removed:1});}
    return json({});
  }));
}
const rowOf = async (name: string) => (await screen.findByRole('button',{name})).closest('.fi-file')!;
const region = () => screen.getByRole('region',{name:'업무 자료 폴더'});

it('Ctrl 클릭으로 여러 파일을 고르고 잘라내기·붙여넣기로 다른 폴더에 옮긴다', async () => {
  const u = userEvent.setup();
  const calls: string[] = [];
  explorer(calls);
  evidence();
  await open(u,'원천');
  fireEvent.click(await rowOf('판매.xlsx'));
  fireEvent.click(await rowOf('인터뷰'),{ctrlKey:true});
  expect(screen.getByText('2개 선택')).toBeTruthy();
  fireEvent.keyDown(await rowOf('판매.xlsx'),{key:'x',ctrlKey:true});
  expect(screen.getByText('잘라낸 파일 2개')).toBeTruthy();
  await u.click(screen.getByRole('button',{name:'상위 폴더'}));
  await open(u,'코드');
  fireEvent.keyDown(region(),{key:'v',ctrlKey:true});
  expect(await screen.findByText('파일 2개를 판매 / 코드(으)로 옮겼습니다.')).toBeTruthy();
  expect(calls).toEqual(['move 7 {"domain":"판매","folder":"코드"}','move 9 {"domain":"판매","folder":"코드"}']);
  expect(screen.queryByText('잘라낸 파일 2개')).toBeNull();
});

it('복사한 파일은 붙여넣어도 클립보드가 남아 여러 번 붙여넣을 수 있다', async () => {
  const u = userEvent.setup();
  const calls: string[] = [];
  explorer(calls);
  evidence();
  await open(u,'원천');
  const row = await rowOf('판매.xlsx');
  fireEvent.click(row);
  fireEvent.keyDown(row,{key:'c',metaKey:true});
  fireEvent.keyDown(region(),{key:'v',metaKey:true});
  expect(await screen.findByText(/판매.xlsx 파일을 판매 \/ 원천에 복사했습니다/)).toBeTruthy();
  expect(screen.getByText('복사한 파일 1개')).toBeTruthy();
  expect(calls).toEqual(['copy 7 {"domain":"판매","folder":"원천"}']);
});

it('Delete 키나 Ctrl+D로 고른 파일을 확인 창을 거쳐 한꺼번에 지운다', async () => {
  const u = userEvent.setup();
  const calls: string[] = [];
  explorer(calls);
  evidence();
  await open(u,'원천');
  fireEvent.click(await rowOf('판매.xlsx'));
  fireEvent.click(await rowOf('인터뷰'),{shiftKey:true});
  fireEvent.keyDown(await rowOf('판매.xlsx'),{key:'d',ctrlKey:true});
  const confirm = within(await screen.findByRole('dialog',{name:'파일 2개 지우기'}));
  expect(calls).toEqual([]);
  await u.click(confirm.getByRole('button',{name:'지우기'}));
  expect(await screen.findByText('파일 2개를 지웠습니다.')).toBeTruthy();
  expect(calls).toEqual(['delete 9','delete 7']);
});

it('폴더는 이름을 바꾸고, 다른 폴더 위로 끌어 옮긴다', async () => {
  const u = userEvent.setup();
  const calls: string[] = [];
  explorer(calls);
  evidence();
  fireEvent.contextMenu(await screen.findByRole('button',{name:'폴더 원천'}));
  await u.click(await screen.findByRole('menuitem',{name:'이름 바꾸기'}));
  const rename = within(await screen.findByRole('dialog',{name:'폴더 이름 바꾸기'}));
  await u.clear(rename.getByLabelText('새 이름'));
  await u.type(rename.getByLabelText('새 이름'),'소스{Enter}');
  expect(await screen.findByText(/이름을 소스\(으\)로 바꿨습니다/)).toBeTruthy();
  const store = new Map<string,string>();
  const transfer = {types:['application/x-standards-folder'],getData:(type: string) => store.get(type) ?? '',setData:(type: string,value: string) => {store.set(type,value);},files:[],items:[]};
  fireEvent.dragStart(await screen.findByRole('button',{name:'폴더 원천'}),{dataTransfer:transfer});
  fireEvent.drop(await screen.findByRole('button',{name:'폴더 코드'}),{dataTransfer:transfer});
  await waitFor(() => expect(calls).toHaveLength(2));
  expect(calls).toEqual(['folder {"domain":"판매","path":"원천","to_domain":"판매","to_path":"소스"}',
    'folder {"domain":"판매","path":"원천","to_domain":"판매","to_path":"코드/원천"}']);
  fireEvent.drop(await screen.findByRole('button',{name:'폴더 코드'}),{dataTransfer:{...transfer,getData:() => JSON.stringify({domain:'판매',path:'코드'})}});
  expect(await screen.findByText('폴더를 자기 아래로 옮길 수 없습니다.')).toBeTruthy();
});

it('폴더째 끌어다 놓으면 하위 폴더 구조를 만들고, 맨 위에 놓으면 각각 최상위 폴더가 된다', async () => {
  const calls: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[source,{...source,id:8,domain:'품질',title:'a.xlsx',folder:''}],folders:[],root:'/표준/업무자료',connected:true});
    if (url.endsWith('/folders') && init?.method === 'POST') {const body = JSON.parse(String(init.body)); calls.push('folder ' + body.domain + '|' + body.path); return json(body);}
    if (url.includes('/sources/file?')) {const query = new URLSearchParams(url.split('?')[1]); calls.push('file ' + query.get('domain') + '|' + query.get('folder') + '|' + query.get('filename')); return json({id:30,duplicate:false,size:1,empty:0});}
    return json({});
  }));
  evidence();
  const file = (name: string) => ({name, isFile: true, isDirectory: false, file: (ok: (f: File) => void) => ok(new File(['x'], name))});
  const folder = (name: string, ...children: object[]) => {
    let given = false;
    return {name, isFile: false, isDirectory: true, createReader: () => ({readEntries: (ok: (e: object[]) => void) => {ok(given ? [] : children); given = true;}})};
  };
  const dropped = (...entries: object[]) => ({types:['Files'],files:[],items:entries.map(entry => ({kind:'file',webkitGetAsEntry:() => entry}))});
  const tree = () => folder('신규', file('설치.exe'), file('현장.jpg'), folder('안쪽', file('정의.pdf'), folder('빈폴더')));
  fireEvent.drop(await screen.findByRole('region',{name:'업무 자료 폴더'}),{dataTransfer:dropped(tree(),folder('추가',file('별도.txt')))});
  expect(await screen.findByText(/올릴 수 없는 형식 1개 제외\(exe 1\)/)).toBeTruthy();
  expect(calls).toEqual(['folder 신규|','folder 신규|안쪽','folder 신규|안쪽/빈폴더','folder 추가|','file 신규||현장.jpg','file 신규|안쪽|정의.pdf','file 추가||별도.txt']);
});

it('사진은 바로 보여 주고 Word 같은 원본 보관 파일은 내려받기를 안내한다', async () => {
  const kept = {...source,id:21,title:'현장.jpg',format:'jpg',size:0,error:''};
  const word = {...source,id:22,title:'공문.docx',format:'docx',size:0,error:''};
  const reader = (item: typeof kept) => ({item,focus:null,sheets:[]});
  vi.stubGlobal('fetch',vi.fn(async (url: string) => {
    if (url.endsWith('/sources')) return json({sources:[kept,word],folders:[],root:'/표준/업무자료',connected:true});
    if (url.includes('/sources/21/reader')) return json(reader(kept));
    if (url.includes('/sources/22/reader')) return json(reader(word));
    if (url.includes('/links')) return json([]);
    return json({});
  }));
  const view = render(<><StandardsEvidence active route={{page:'evidence',source:21}} onNavigate={() => {}}/><ToastLayer/></>);
  expect((await screen.findByAltText('현장.jpg')).getAttribute('src')).toContain('/sources/21/original?inline=true');
  view.rerender(<><StandardsEvidence active route={{page:'evidence',source:22}} onNavigate={() => {}}/><ToastLayer/></>);
  expect(await screen.findByText(/DOCX 파일은 화면에서 미리 보지 않습니다/)).toBeTruthy();
  expect(screen.getAllByText(/원본만 보관한 자료입니다/).length).toBeGreaterThan(0);
});

it('폴더는 탐색기처럼 들어가고, 새 폴더와 설명을 만들며, 휴지통 이동을 확인한다', async () => {
  const u = userEvent.setup();
  let folders = [{domain:'판매',path:'',note:'온라인 주문과 회원'},{domain:'판매',path:'원천',note:'원천 테이블 목록'}];
  const calls: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[source,memo],folders,root:'/표준/업무자료',connected:true});
    if (url.endsWith('/folders') && init?.method === 'POST') {
      const body = JSON.parse(String(init.body));
      calls.push('save ' + body.path + ' · ' + body.note);
      folders = [...folders.filter(f => f.path !== body.path), body];
      return json(body);
    }
    if (url.endsWith('/folders/trash') && init?.method === 'POST') {
      calls.push('remove ' + JSON.parse(String(init.body)).path);
      folders = folders.filter(f => f.path !== '정의서');
      return json({removed:1});
    }
    return json({});
  }));
  evidence();
  expect(await screen.findByText('원천 테이블 목록')).toBeTruthy();
  expect(screen.getByText('온라인 주문과 회원')).toBeTruthy();
  await u.click(screen.getByRole('button',{name:'새 폴더'}));
  const create = within(await screen.findByRole('dialog',{name:'새 폴더'}));
  await u.type(create.getByLabelText('폴더 이름'),'정의서');
  await u.type(create.getByLabelText(/이 폴더에 넣을 자료/),'확정된 업무 정의서');
  await u.click(create.getByRole('button',{name:'만들기'}));
  await open(u,'정의서');
  expect(await screen.findByText('빈 폴더입니다. 넣을 자료: 확정된 업무 정의서')).toBeTruthy();
  expect(screen.getByRole('button',{name:'이 폴더에 파일 올리기'})).toBeTruthy();
  await u.click(screen.getByRole('button',{name:'상위 폴더'}));
  await u.click(screen.getByLabelText('하위 폴더 포함'));
  expect(screen.queryByRole('button',{name:'폴더 원천'})).toBeNull();
  expect(screen.getByRole('button',{name:'판매.xlsx'}).parentElement?.textContent).toContain('원천 · #');
  await u.click(screen.getByLabelText('하위 폴더 포함'));
  await open(u,'원천');
  expect(await screen.findByRole('button',{name:'판매.xlsx'})).toBeTruthy();
  await u.click(screen.getByRole('button',{name:'설명 고치기'}));
  const filled = within(await screen.findByRole('dialog',{name:'폴더 설명'}));
  expect(filled.queryByRole('button',{name:/빈 폴더 지우기/})).toBeNull();
  await u.click(filled.getAllByRole('button',{name:'닫기'})[0]);
  await u.click(screen.getByRole('button',{name:'판매'}));
  await open(u,'정의서');
  await u.click(screen.getByRole('button',{name:'현재 폴더 삭제'}));
  const trash = within(await screen.findByRole('dialog',{name:'폴더 삭제'}));
  expect(trash.getByText(/파일 0개/)).toBeTruthy();
  expect(calls).toHaveLength(1);
  await u.click(trash.getByRole('button',{name:'휴지통으로 이동'}));
  expect(await screen.findByText('정의서 폴더를 휴지통으로 옮겼습니다.',{exact:false})).toBeTruthy();
  await waitFor(() => expect(screen.queryByRole('button',{name:'폴더 정의서'})).toBeNull());
  expect(screen.getByRole('button',{name:'폴더 원천'})).toBeTruthy();
  expect(calls).toEqual(['save 정의서 · 확정된 업무 정의서','remove 정의서']);
});

it('체크하지 않아도 개별 검토 창에 AI 검토가 보이고 누른 건만 모델에 보낸다',async()=>{
  const u=userEvent.setup(),calls:number[][]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:true,connections:[
      {key:'primary',label:'기본',model_id:'a',reasoning:'auto'},
      {key:'secondary',label:'검토용',model_id:'b',reasoning:'low'}]});
    if(url.endsWith('/batches'))return json([{id:4,count:1,kind:'words',author:'신청자'}]);
    if(url.includes('/changes?'))return json({total:1,items:[{id:7,batch:4,kind:'words',name:'구매자',action:'add',after:{name:'구매자'},warnings:[]}]});
    if(url.endsWith('/ai/review')){
      const body=JSON.parse(String(init?.body));
      expect(body).toMatchObject({connection:'secondary',effort:'high'});
      calls.push(body.ids);
      return json({reviews:[{id:7,note:'고객과 정의를 대조하세요',attention:true}]});
    }
    if(url.endsWith('/review/impact'))return json({version:'1',terms:[],domains:[],choices:{}});
    return json({});
  }));
  render(<><StandardsReview onNavigate={vi.fn()}/><ToastLayer/></>);
  await u.selectOptions(await screen.findByLabelText('생성 모델'),'secondary');
  await click(u,'구매자 검토');
  const popup=within(screen.getByRole('dialog'));
  expect(calls).toEqual([]);
  expect(popup.getByLabelText('생성 모델')).toHaveProperty('value','secondary');
  await u.selectOptions(popup.getByLabelText('추론 강도'),'high');
  await u.click(popup.getByRole('button',{name:'AI 검토'}));
  expect(await popup.findByText(/고객과 정의를 대조하세요/)).toBeTruthy();
  expect(calls).toEqual([[7]]);
  expect(popup.getByRole('button',{name:'승인하고 반영'})).toHaveProperty('disabled',true);
});

it('확정 용어의 영문명·약어·설명은 신청 검토를 열 때 만들고, 고친 값을 저장한 뒤 체크한 행과 판만 신청한다', async () => {
  const user = userEvent.setup();
  const base = {version:1,system:'MNT',table:'EQ',domain:'',abbr:'',name:'',state:'missing'};
  let rows:Record<string,unknown>[] = [{...base,line:1,column:'DEV_ID',proposal:{standard:[],nonstandard:[{
    name:'장비 번호',origin:'nonstandard',definition:'장비 식별자',unknown:[],domains:[],compare:[],pieces:[],
  }],errors:{}}},{...base,line:2,column:'OLD_NO',name:'기존 번호',abbr:'OLD_NO',state:'ready'},{...base,line:3,column:'EMPTY'},
  {...base,line:4,column:'DEV_NO',name:'장비 번호',basis:'직접 수정'}];
  const writes:[string,Record<string,unknown>][]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status')) return json({configured:true});
    if(!init?.method) return json({id:6,author:'담당',created:'',documents:[],context:'c1',rows});
    const body=JSON.parse(String(init.body)), line=Number(url.split('/rows/')[1]?.split('/')[0]);
    writes.push([url.split('/').at(-1)!,body]);
    if(url.endsWith('/submit')) return json({batch:3,count:1});
    const row=rows.find(r=>r.line===line)!;
    const change=url.endsWith('/choose') ? {name:body.name,basis:'AI 비표준 추천'} :
      url.endsWith('/finalize') ? {english:'Device Number',abbr:line===2?'OLD_NO':'DEV_NO',definition:'장비를 가리키는 번호',state:'reviewed'} : {[body.field]:body.value};
    rows=rows.map(r=>r===row?{...r,...change,version:Number(r.version)+1}:r);
    return json({...rows.find(r=>r.line===line),proposal:undefined,...(url.endsWith('/finalize')?{domains:['번호 V10','번호 V25'],notice:''}:{})});
  }));
  const {default: Register} = await import('../standards/StandardsRegister');
  render(<><Register active work={6} onNavigate={vi.fn()}/><ToastLayer/></>);
  await screen.findByLabelText('1행 확정 용어');
  expect(screen.getByLabelText('1행 신청 선택')).toHaveProperty('disabled',true);
  await click(user,'장비 번호');
  await waitFor(()=>expect(screen.getByLabelText('1행 신청 선택')).toHaveProperty('disabled',false));
  expect(writes.map(([kind])=>kind)).toEqual(['choose']);
  expect(screen.getByLabelText('3행 신청 선택')).toHaveProperty('disabled',true);
  await click(user,'전체 선택');
  await click(user,'3행 신청 검토');
  const dialog=within(screen.getByRole('dialog'));
  expect(dialog.queryByText('EMPTY')).toBeNull();
  const definition=await dialog.findByLabelText('1행 용어 설명');
  await waitFor(()=>expect(writes.filter(([kind])=>kind==='finalize')).toHaveLength(3));
  expect(writes.find(([kind])=>kind==='finalize')![1]).toMatchObject({version:2,context:'c1'});
  expect(await dialog.findByLabelText('4행 영문명')).toHaveProperty('value','Device Number');
  expect(dialog.getByLabelText('1행 영문명')).toHaveProperty('value','Device Number');
  await user.selectOptions(dialog.getByLabelText('1행 도메인'),'번호 V25');
  await user.clear(definition);
  await user.type(definition,'설비를 구분하는 번호');
  await user.click(dialog.getByLabelText('2행 신청 포함'));
  await waitFor(()=>expect(dialog.getByLabelText('1행 용어 설명')).toHaveProperty('value','설비를 구분하는 번호'));
  expect(dialog.getByLabelText('4행 용어 설명')).toHaveProperty('value','장비를 가리키는 번호');
  expect(dialog.getByLabelText('4행 도메인')).toHaveProperty('value','');
  const abbr=dialog.getByLabelText('1행 영문 약어');
  await user.clear(abbr);
  await user.type(abbr,'1bad{Tab}');
  expect(dialog.getAllByText(/약어는 영문으로 시작/)).toHaveLength(1);
  expect(dialog.getByRole('button',{name:'1행 신청하기'})).toHaveProperty('disabled',true);
  await user.clear(abbr);
  await user.type(abbr,'dev_id{Tab}');
  await waitFor(()=>expect(dialog.queryByText(/약어는 영문으로 시작/)).toBeNull());
  const by=dialog.getByLabelText('요청자');
  await user.clear(by);
  await user.type(by,'검토자');
  await waitFor(()=>expect(dialog.getByLabelText('1행 영문 약어')).toHaveProperty('value','DEV_ID'));
  expect(dialog.getByLabelText('4행 영문 약어')).toHaveProperty('value','DEV_NO');
  await user.click(dialog.getByRole('button',{name:'2행 신청하기'}));
  await waitFor(()=>expect(writes.at(-1)![0]).toBe('submit'));
  const version=(line:number)=>rows.find(r=>r.line===line)!.version;
  expect(writes.at(-1)![1]).toEqual({author:'검토자',note:'',context:'c1',lines:[1,4],versions:{1:version(1),4:version(4)}});
});

it('비표준 단어가 든 확정 용어는 신청 대상에서 빠지고, 그 말을 누르면 단어 신청 창이 열린다', async () => {
  const user = userEvent.setup();
  const row={line:1,column:'DLVY_NO',table:'EQ',version:1,name:'배송지 번호',abbr:'',state:'missing',basis:'직접 수정',
    pieces:[{text:'배송지',kind:'unknown',name:''},{text:'번호',kind:'word',name:'번호'}]};
  let waiting:string[]=[];
  const proposals:Record<string,unknown>[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status')) return json({configured:false});
    if(url.endsWith('/registrations/6')) {const pending_words=waiting;await new Promise(done=>setTimeout(done,40));return json({id:6,created:'',documents:[],words:'w1',pending_words,rows:[row]});}
    if(url.endsWith('/words/check')) return json({conflict:'',notice:''});
    if(url.endsWith('/proposals')) {proposals.push(JSON.parse(String(init?.body)));waiting=['배송지'];return json({batch:9,count:1});}
    return json({sources:[],folders:[]});
  }));
  const {default: Register} = await import('../standards/StandardsRegister');
  render(<><Register active work={6} onNavigate={vi.fn()}/><ToastLayer/></>);
  await screen.findByText(/비표준 단어 신청 필요/);
  expect(screen.getByLabelText('1행 신청 선택')).toHaveProperty('disabled',true);
  await click(user,'배송지 단어 신청');
  const dialog=within(screen.getByRole('dialog',{name:'단어 신청'}));
  expect(dialog.getByLabelText(/단어명/)).toHaveProperty('value','배송지');
  expect(dialog.queryByLabelText(/단어 ID/)).toBeNull();
  await user.clear(dialog.getByLabelText(/요청자/));
  await user.type(dialog.getByLabelText(/요청자/),'모델링');
  await user.click(dialog.getByRole('button',{name:/요청$/}));
  await waitFor(()=>expect(proposals).toHaveLength(1));
  expect(proposals[0]).toMatchObject({mode:'add',base:'w1',label:'EQ.DLVY_NO'});
  expect(await screen.findByText('배송지 승인 대기')).toBeTruthy();
  expect(screen.queryByRole('button',{name:'배송지 단어 신청'})).toBeNull();
  expect(screen.getByText('단어 승인 대기')).toBeTruthy();
});

it('맥락 문서 트리에서 연결 문서와 하위 폴더를 묶어 선택하고 개별 해제한다', async()=>{
  const user=userEvent.setup();
  const saved=vi.fn();
  const sources=['설계','설계/인터뷰','공통'].map((folder,i)=>({folder,domain:'설비',title:'문서'+i,id:i+1}));
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/sources')) return json({sources,folders:[{domain:'설비',path:'설계',note:'작성 기준'}]});
    if(url.endsWith('/ai/status')) return json({configured:true});
    if(init?.method==='PUT') saved(JSON.parse(String(init.body)));
    return json({id:7,created:'',prompt:'',documents:[1],linked:[{id:1,rows:2,tokens:['EQNO']}],rows:[]});
  }));
  const {default:Register}=await import('../standards/StandardsRegister');
  render(<><Register active work={7} onNavigate={vi.fn()}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button',{name:/맥락 문서 1개/}));
  expect(await screen.findByText('원천 2행 연결')).toBeTruthy();
  const folder=screen.getByLabelText('설비/설계 하위 문서 선택');
  expect(folder).toHaveProperty('indeterminate',true);
  await user.click(folder);
  expect(screen.getByLabelText('문서1')).toHaveProperty('checked',true);
  expect(screen.getByLabelText('문서2')).toHaveProperty('checked',false);
  await user.click(screen.getByLabelText('문서0'));
  await user.click(screen.getByRole('button',{name:'저장'}));
  expect(saved).toHaveBeenCalledWith({documents:[2],prompt:''});
});

it('추천을 중지하면 하던 행도 바로 놓고 서버에 알리며, 끝난 행은 검토할 수 있다',async()=>{
  const user=userEvent.setup();
  const rows=[1,2,3,4].map(line=>({line,column:'C'+line,version:1,name:'',domain:'',abbr:'',state:'missing',table:'T'}));
  const asked:number[]=[];
  const cancelled:string[]=[], keys:string[]=[];
  let stopped=false;
  const result={standard:[],nonstandard:[{name:'검토용 번호',origin:'nonstandard',unknown:[],domains:[],compare:[],abbr:'NO'}],
    review:'기준과 일치',errors:{},hits:0,matches:1};
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status')) return json({configured:true});
    if(url.endsWith('/agent')) return json({action:'suggest',lines:JSON.parse(String(init?.body)).lines,queries:{},instruction:''});
    if(url.endsWith('/suggest')) {
      const line=Number(url.split('/rows/')[1].split('/')[0]);
      asked.push(line);
      if(line===1 || stopped)return json(result);
      keys.push(JSON.parse(String(init?.body)).stream_key);
      return new Promise<Response>((_,reject)=>init!.signal!.addEventListener('abort',()=>reject(new Error('aborted'))));
    }
    if(init?.method==='DELETE') {cancelled.push(url.split('/streams/')[1]);return new Response(null,{status:204});}
    return json({id:8,created:'',prompt:'',documents:[],linked:[],rows});
  }));
  const {default:Register}=await import('../standards/StandardsRegister');
  render(<><Register active work={8} onNavigate={vi.fn()}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button',{name:'4개 행 일괄 추천'}));
  expect(await screen.findByRole('button',{name:'검토용 번호'})).toHaveProperty('disabled',false);
  expect(screen.queryByRole('dialog')).toBeNull();
  await waitFor(()=>expect(asked).toEqual([1,2,3]));
  await user.click(screen.getByRole('button',{name:'중지'}));
  expect(await screen.findByText(/멈췄습니다. 1행을 마쳤고 3행이 남았습니다./)).toBeTruthy();
  expect(cancelled.sort()).toEqual(keys.sort());
  stopped=true;
  await user.click(screen.getByRole('button',{name:'남은 3행 이어서 추천'}));
  await waitFor(()=>expect(asked).toEqual([1,2,3,2,3,4]));
});

it.each([
  ['잠깐 끊기면 한 행씩 보내고 실패한 행을 뒤에서 다시 한다',2,/4행 모두 후보를 냈습니다/],
  ['계속 끊기면 세 번 만에 멈추고 까닭을 보인다',99,/멈췄습니다. 0행을 마쳤고 3행이 남았습니다.*연결을 끊었습니다/],
])('게이트웨이 연결이 %s',async(_,drops,closing)=>{
  const user=userEvent.setup();
  const rows=[1,2,3,4].map(line=>({line,column:'C'+line,version:1,name:'',domain:'',abbr:'',state:'missing',table:'T'}));
  const result={standard:[],nonstandard:[{name:'검토용 번호',origin:'nonstandard',unknown:[],domains:[],compare:[],abbr:'NO'}],errors:{},hits:0,matches:1};
  let left=drops, busy=0, asked=0;
  const together:number[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status')) return json({configured:true});
    if(url.endsWith('/agent')) return json({action:'suggest',lines:JSON.parse(String(init?.body)).lines,queries:{},instruction:''});
    if(url.endsWith('/suggest')) {
      asked++;together.push(++busy);
      await new Promise(done=>setTimeout(done,20));
      busy--;
      if(left-->0)return new Response('id: 1\nevent: failure\ndata: '+JSON.stringify({status:502,message:'게이트웨이가 연결을 끊었습니다'})+'\n\n',
        {headers:{'Content-Type':'text/event-stream'}});
      return json(result);
    }
    return json({id:8,created:'',prompt:'',documents:[],linked:[],rows});
  }));
  const {default:Register}=await import('../standards/StandardsRegister');
  render(<><Register active work={8} onNavigate={vi.fn()}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button',{name:'4개 행 일괄 추천'}));
  await waitFor(()=>expect(document.querySelector('.agent-closing')?.textContent).toMatch(closing),{timeout:6000});
  expect(together.slice(0,2)).toEqual([1,2]);
  expect(together.slice(2).every(n=>n===1)).toBe(true);
  expect(asked).toBe(drops===2?6:3);
  if(drops>2)expect(screen.getByRole('button',{name:'남은 4행 이어서 추천'})).toBeTruthy();
},10000);

it('등록의 두 용어 칸에서 후보를 두 번 누르면 즉시 적용하지 않고 직접 수정한다',async()=>{
  const user=userEvent.setup();
  const candidates=['standard','nonstandard'].map((origin,n)=>({origin,name:n?'장비 번호':'설비 번호',english:'Equipment Number',abbr:'EQ_NO',
    definition:'설비 식별자',origins:{english:'words',abbr:'term',definition:'ai'},unknown:[],domains:[],compare:[]}));
  const row={line:7,column:'EQUIP',table:'T',name:'',abbr:'',state:'missing',version:1,
    proposal:{standard:[candidates[0]],nonstandard:[candidates[1]],errors:{},version:1,documents:[]}};
  const writes:unknown[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:false});
    if(!init?.method)return json({id:4,created:'',documents:[],rows:[row]});
    const body=JSON.parse(String(init.body));
    writes.push([init.method,url,body]);
    return json({...row,name:body.value,basis:'직접 수정',origins:{name:'manual'},manual_column:body.field,version:2});
  }));
  const {default:Register}=await import('../standards/StandardsRegister');
  render(<><Register active work={4} onNavigate={vi.fn()}/><ToastLayer/></>);
  expect((await screen.findByLabelText('7행 확정 용어')).textContent).toContain('추천을 누르거나 직접 입력');
  for(const field of ['영문명','영문 약어','용어 설명'])expect(screen.queryByLabelText('7행 '+field)).toBeNull();
  await user.dblClick(screen.getByRole('button',{name:'설비 번호'}));
  expect(screen.getByLabelText('7행 표준 용어 추천 편집')).toHaveProperty('value','설비 번호');
  await user.keyboard('{Escape}');
  await user.dblClick(screen.getByRole('button',{name:'장비 번호'}));
  const editor=screen.getByLabelText('7행 비표준 용어 추천 편집');
  await user.clear(editor);
  await user.type(editor,'장비 관리 번호{Enter}');
  await screen.findByText('장비 관리 번호');
  expect(screen.getByRole('button',{name:'장비 번호'})).toBeTruthy();
  expect(writes).toEqual([['PATCH','/api/standards/registrations/4/rows/7',{field:'nonstandard',value:'장비 관리 번호',version:1}]]);
});

it('확정 용어를 칸에서 바로 적는다. 한글 조합·취소·잠긴 행은 전송하지 않고 실패한 입력은 남긴다',async()=>{
  const user=userEvent.setup();
  let row:Record<string,unknown>={line:3,column:'CODE',table:'T',name:'',abbr:'',version:1,state:'missing',origins:{}};
  const writes:unknown[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:false});
    if(!init?.method)return json({id:4,created:'',documents:[],rows:[row,{...row,line:4,state:'pending'}]});
    const body=JSON.parse(String(init.body));
    writes.push(body);
    if(body.value==='뺏긴 이름')return json({detail:'원천 행이 변경됐습니다.'},409);
    row={...row,[body.field]:body.value,version:Number(row.version)+1,basis:'직접 수정',origins:{name:'manual'}};
    return json(row);
  }));
  const {default:Register}=await import('../standards/StandardsRegister');
  render(<><Register active work={4} onNavigate={vi.fn()}/><ToastLayer/></>);
  const cell=await screen.findByLabelText('3행 확정 용어');
  await click(user,'3행 확정 용어 직접 입력');
  const editor=screen.getByLabelText('3행 확정 용어 편집');
  await user.type(editor,'자산 코드');
  fireEvent.keyDown(editor,{key:'Enter',isComposing:true});
  expect(writes).toHaveLength(0);
  await user.keyboard('{Enter}');
  await waitFor(()=>expect(cell.textContent).toContain('자산 코드'));
  expect(writes).toEqual([{field:'name',value:'자산 코드',version:1}]);
  expect(cell.textContent).toContain('직접 수정');
  await user.dblClick(cell);
  await user.clear(screen.getByLabelText('3행 확정 용어 편집'));
  await user.keyboard('뺏긴 이름{Enter}');
  await screen.findByRole('alert');
  expect(screen.getByLabelText('3행 확정 용어 편집')).toHaveProperty('value','뺏긴 이름');
  fireEvent.keyDown(screen.getByLabelText('3행 확정 용어 편집'),{key:'Escape',isComposing:true});
  expect(cell.textContent).toContain('자산 코드');
  expect(screen.queryByLabelText('4행 확정 용어')).toBeNull();
  expect(writes).toHaveLength(2);
});

it('사전 중복이 없으면 작업표와 대화를 유지하고 반복해도 토스트 하나만 띄운다',async()=>{
  const {default:Register}=await import('../standards/StandardsRegister');
  const user=userEvent.setup();
  const rows=[{line:1,column:'NEW_FIELD',state:'missing',name:'',version:1}];
  const fetch=vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:true});
    if(url.endsWith('/agent'))return json({action:'answer',message:'확인했습니다.',citation:'저장값'});
    return json({id:5,documents:[],created:'',rows});
  });
  vi.stubGlobal('fetch',fetch);
  render(<><Register active work={5} onNavigate={vi.fn()}/><ToastLayer/></>);
  const button=await screen.findByRole('button',{name:'사전 중복 후보만 보기'});
  const log=screen.getByRole('log').textContent;
  const calls=fetch.mock.calls.length;
  await user.click(button);
  await user.click(button);
  expect(screen.getByRole('status').textContent).toContain('일치하는 행이 없습니다');
  expect(screen.getByText('NEW_FIELD')).toBeTruthy();
  expect(button.getAttribute('aria-pressed')).toBe('false');
  expect(screen.getByRole('log').textContent).toBe(log);
  expect(fetch.mock.calls.length).toBe(calls);
  await user.click(screen.getByRole('button',{name:'알림 닫기'}));
  expect(screen.queryByRole('status')).toBeNull();
  vi.useFakeTimers();
  try {
    fireEvent.click(button);
    act(()=>{vi.advanceTimersByTime(2000);});
    fireEvent.click(button);
    act(()=>{vi.advanceTimersByTime(2000);});
    expect(screen.getByRole('status')).toBeTruthy();
    act(()=>{vi.advanceTimersByTime(1000);});
    expect(screen.queryByRole('status')).toBeNull();
  } finally {vi.useRealTimers();}
  await user.type(screen.getByLabelText('표준화 도우미에게 요청'),'1행 근거는?{Enter}');
  await screen.findByText('확인했습니다.');
  const body=fetch.mock.calls.find(([url])=>url.endsWith('/agent'))![1]!.body;
  expect(JSON.parse(String(body)).history).toBe('');
});

it('사전 중복 필터는 저장값과 다른 후보까지 비교하고 다시 누르면 해제한다',async()=>{
  const {default:Register}=await import('../standards/StandardsRegister');
  const user=userEvent.setup();
  const same=[{line:8,relation:'같은 약어',name:'기존 관리 번호',abbr:'M_NO',sources:1}];
  const base={name:'',version:1,state:'missing',table:'T'};
  const rows=[{...base,line:1,column:'A1',name:'관리 번호',compare:same},
    {...base,line:2,column:'B2',proposal:{standard:[],errors:{},nonstandard:['신규 번호','기계 번호'].map((name,i)=>({
      name,origin:'nonstandard',unknown:[],compare:i?same:[],domains:[],definition:'설명'}))}},
    {...base,line:3,column:'C3'}];
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>url.endsWith('/ai/status')?json({configured:false}):json({id:5,documents:[],created:'',rows})));
  render(<><Register active work={5} onNavigate={vi.fn()}/><ToastLayer/></>);
  const button=await screen.findByRole('button',{name:'사전 중복 후보만 보기'});
  await user.click(button);
  expect(button.getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('status').textContent).toContain('2행');
  expect(screen.queryByText('C3')).toBeNull();
  expect(screen.getAllByText('같은 약어')).toHaveLength(2);
  expect(screen.getByRole('log').textContent).not.toContain('사전 중복');
  await user.click(button);
  expect(screen.getByText('C3')).toBeTruthy();
  expect(button.getAttribute('aria-pressed')).toBe('false');
});

it('파일 세 개를 체크하면 행 메뉴와 트리에서 시작한 드래그 모두 같은 세 파일을 옮긴다', async () => {
  const u = userEvent.setup();
  const calls: number[] = [];
  const files = [source,{...memo,folder:'원천'},{...memo,id:11,title:'기록.md',folder:'원천'}];
  vi.stubGlobal('fetch',vi.fn(async (url:string) => {
    if (url.endsWith('/sources')) return json({sources:files,folders:[{domain:'판매',path:'코드',note:''}]});
    if (url.endsWith('/move')) {calls.push(Number(url.split('/').at(-2)));return json({moved:true});}
    return json({});
  }));
  evidence();
  await open(u,'원천');
  await u.click(screen.getByLabelText('판매.xlsx 선택'));
  await u.click(screen.getByLabelText('트리에서 인터뷰 선택'));
  await u.click(screen.getByLabelText('기록.md 선택'));
  expect(screen.getByText('3개 선택')).toBeTruthy();
  await click(u,'인터뷰 더보기');
  await u.click(screen.getByRole('menuitem',{name:'다른 폴더로 옮기기 (3개)'}));
  const dialog = within(screen.getByRole('dialog'));
  await u.selectOptions(dialog.getByRole('combobox'),'판매 / 코드');
  await u.click(dialog.getByRole('button',{name:'옮기기'}));
  await waitFor(() => expect(calls).toEqual([7,9,11]));
  await u.click(screen.getByLabelText('목록 파일 전체 선택'));
  const data = new Map<string,string>();
  const dataTransfer = {types:['application/x-standards-source'],setData:(k:string,v:string) => data.set(k,v),getData:(k:string) => data.get(k)};
  fireEvent.dragStart(screen.getByLabelText('트리에서 인터뷰 열기'),{dataTransfer});
  fireEvent.drop(screen.getByLabelText('트리에서 판매/코드 선택'),{dataTransfer});
  await waitFor(() => expect(calls.slice(3).sort()).toEqual([11,7,9]));
});

it('최상위 폴더 여러 개를 선택해 하위로 옮기고 파일이 든 폴더 삭제를 취소할 수 있다',async () => {
  const u = userEvent.setup(), moves: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url:string,init?:RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[source],folders:['품질','보관'].map(domain => ({domain,path:'',note:''}))});
    if (url.endsWith('/folders/move')) {moves.push(JSON.parse(String(init?.body)).to_path);return json({moved:true});}
    if (url.endsWith('/folders/trash')) moves.push('trash');
    return json({});
  }));
  evidence();
  await u.click(await screen.findByLabelText('판매 폴더 선택'));
  await u.click(screen.getByLabelText('품질 폴더 선택'));
  const data = new Map<string,string>();
  const dataTransfer = {types:['application/x-standards-folder'],setData:(k:string,v:string) => data.set(k,v),getData:(k:string) => data.get(k)};
  fireEvent.dragStart(screen.getByLabelText('폴더 품질'),{dataTransfer});
  fireEvent.drop(screen.getByLabelText('폴더 보관'),{dataTransfer});
  await waitFor(() => expect(moves).toEqual(['판매','품질']));
  await click(u,'판매 폴더 더보기');
  await u.click(screen.getByRole('menuitem',{name:'폴더 삭제'}));
  expect(screen.getByText(/파일 1개, 설명/)).toBeTruthy();
  await click(u,'취소');
  expect(moves).toEqual(['판매','품질']);
});

it('파일 올리기 창에 여러 폴더를 놓으면 올리기 전까지 기다리고 별도 영역 입력 없이 경로를 유지한다',async () => {
  const u = userEvent.setup(), writes:string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url:string,init?:RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[],folders:[]});
    if (url.endsWith('/folders')) {writes.push(JSON.parse(String(init?.body)).domain);return json({});}
    if (url.includes('/sources/file?')) {
      const params = new URLSearchParams(url.split('?')[1]);
      writes.push(params.get('domain') + '/' + params.get('filename'));
      return json({empty:0,duplicate:false});
    }
    return json({});
  }));
  evidence();
  await click(u,'파일 올리기');
  const dialog = within(screen.getByRole('dialog'));
  const items = ['하나','둘'].map(name => {
    const file = {name:'기록.txt',isFile:true,file:(ok:(f:File)=>void) => ok(new File(['abc'],'기록.txt'))};
    const pages = [[file],[]];
    return {kind:'file',webkitGetAsEntry:() => ({name,isFile:false,isDirectory:true,createReader:() => ({
      readEntries:(ok:(entries:object[])=>void) => ok(pages.shift() ?? []),
    })})};
  });
  fireEvent.drop(dialog.getByText(/여러 폴더와 파일/),{dataTransfer:{types:['Files'],items,files:[]}});
  expect(await dialog.findByText(/등록할 파일 2개/)).toBeTruthy();
  expect(writes).toEqual([]);
  await u.click(dialog.getByRole('button',{name:'올리기'}));
  expect(await screen.findByText(/2건 저장/)).toBeTruthy();
  expect(writes).toEqual(['하나','둘','하나/기록.txt','둘/기록.txt']);
});

it('자료 새로고침으로 검색 미반영 자료를 다시 읽고 AI 분석을 활성화한다', async () => {
  const u = userEvent.setup();
  let recovered = false;
  const fetch = vi.fn(async (url:string) => {
    if (url.endsWith('/sources?retry_errors=true')) recovered = true;
    if (url.includes('/sources')) return json({sources:[{...source, folder:'', error:recovered?'':'문서 보안(DRM)', size:recovered?100:0}],connected:true});
    return json({});
  });
  vi.stubGlobal('fetch',fetch);
  evidence();
  const status = await screen.findByText('검색 미반영');
  expect(status.dataset.tip).not.toContain('DRM');
  expect(screen.getByRole('button',{name:'판매.xlsx AI 분석'})).toHaveProperty('disabled',true);
  await click(u,'자료 새로고침');
  await screen.findByText('검색 가능');
  expect(screen.queryByText('검색 미반영')).toBeNull();
  expect(screen.getByRole('button',{name:'판매.xlsx AI 분석'})).toHaveProperty('disabled',false);
});

it('수정 후 승인으로 신청값과 달라진 칸만 보내고 새 영향 확인 전에는 승인하지 않는다', async () => {
  const u=userEvent.setup(), decisions:unknown[]=[];
  const after={name:'지점 ID',abbr:'BR_ID',description:'신청 설명',line:3};
  const change={id:7,batch:4,kind:'terms',name:after.name,action:'add',after,warnings:[]};
  vi.stubGlobal('fetch',vi.fn(async (url:string, init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:false});
    if(url.endsWith('/batches'))return json([{id:4,kind:'terms',count:1,author:'신청자'}]);
    if(url.includes('/changes?'))return json({total:1,items:[change]});
    const body=JSON.parse(String(init?.body));
    if(url.endsWith('/review/impact')){
      const patch=body.corrections?.[7];
      return json({version:patch?'new':'old',terms:[],domains:[],choices:{},
        corrected:patch?{7:{after:{...after,...patch},warnings:[]}}:undefined});
    }
    if(url.endsWith('/review'))decisions.push(body);
    return json({count:1});
  }));
  render(<><StandardsReview onNavigate={vi.fn()}/><ToastLayer/></>);
  await click(u,'지점 ID 검토');
  const dialog=within(screen.getByRole('dialog'));
  await u.type(dialog.getByLabelText('관리자 이름'),'관리자');
  await u.type(dialog.getByLabelText('관리자 키'),'test-key');
  await click(u,'직접 수정');
  const field=dialog.getByLabelText('용어 설명');
  fireEvent.change(field,{target:{value:'수정 설명'}});
  const approve=dialog.getByRole('button',{name:'수정 후 승인'});
  expect(approve).toHaveProperty('disabled',true);
  expect(await dialog.findByRole('columnheader',{name:'승인 예정'})).toBeTruthy();
  expect(dialog.getByRole('row',{name:/^용어 설명/}).textContent).toBe('용어 설명신청 설명수정 설명');
  await u.click(dialog.getByLabelText('용어명'));
  await u.keyboard('{Enter}');
  expect(decisions).toHaveLength(0);
  await u.click(approve);
  expect(decisions).toEqual([{batch:4,ids:[7],corrections:{7:{description:'수정 설명'}},
    impact:'new',replacements:{},reviewer:'관리자',decision:'approved',note:''}]);
});

it('일부 묶음의 답이 없으면 그 행에만 안내하고 뒤의 AI 검토도 계속한다', async () => {
  const u=userEvent.setup();
  const items=Array.from({length:6},(_,i)=>({id:i+1,batch:5,kind:'words',action:'add',name:'고객'+i,after:{name:'고객'+i},warnings:[]}));
  vi.stubGlobal('fetch',vi.fn(async (url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:true,connections:[{key:'primary',label:'기본',model_id:'a',reasoning:'auto'}]});
    if(url.endsWith('/batches'))return json([{id:5,kind:'words',author:'검토자',count:6}]);
    if(url.includes('/changes?'))return json({total:6,items});
    return JSON.parse(String(init?.body)).ids[0]===1 ? json({detail:'최종 답변이 없습니다.'},422)
      : json({reviews:[{id:6,note:'검토 완료',attention:false}]});
  }));
  render(<StandardsReview onNavigate={vi.fn()}/>);
  await click(u,'현재 페이지 6건 AI 검토');
  expect(await screen.findByText(/검토 완료/)).toBeTruthy();
  expect(screen.getAllByText('최종 답변이 없습니다.')).toHaveLength(5);
});

it('수정 승인 이력은 신청 원안과 관리자의 변경분을 따로 보여 준다',async()=>{
  const u=userEvent.setup();
  const item={id:7,batch:4,kind:'words',action:'add',name:'사업장',before:null,
    submitted_entry:{name:'사업 장',abbr:'SITE'},submitted_warnings:['신청 시 확인 내용'],
    after:{name:'사업장',abbr:'SITE'},warnings:[],author:'작성자',reviewer:'검토자',
    submitted:'2026-12-20T00:00:00Z',decided:'2026-12-21T00:00:00Z',status:'approved'};
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>url.includes('/changes?')?json({total:1,items:[item]}):json([])));
  render(<StandardsReview history onNavigate={vi.fn()}/>);
  expect(await screen.findByText(/수정 승인 · 검토자/)).toBeTruthy();
  await click(u,/사업장/);
  const headers=screen.getByRole('columnheader',{name:'신청 원안'}).closest('tr')!;
  expect(headers.textContent).toBe('항목신청 원안관리자 수정 후 승인');
  expect(screen.getByText('신청 시 확인 내용')).toBeTruthy();
  const row=within(headers.closest('table')!).getByRole('row',{name:/^단어명/});
  expect([...row.querySelectorAll('td')].map(cell=>cell.className+':'+cell.textContent)).toEqual(['is-old:사업 장','is-new:사업장']);
  expect(screen.queryByRole('row',{name:/^영문 약어/})).toBeNull();
  await click(u,'그대로인 항목 1개');
  expect(screen.getByRole('row',{name:/^영문 약어/}).textContent).toContain('SITE');
});

it('한 건을 처리하면 창과 관리자 정보를 유지한 채 다음 항목을 보이고 마지막에 닫는다',async()=>{
  const u=userEvent.setup(), decisions:Record<string,unknown>[]=[];
  const batches=[{id:4,kind:'words',count:2,author:'정비팀'},{id:5,kind:'words',count:1,author:'품질팀'}];
  let waiting=[['정지',4,'정지 약어'],['공구',4,'정지 약어'],['밀봉',5,'점검표 용어']].map(([name,batch,label],i)=>
    ({id:i+1,batch,kind:'words',author:'요청자',label,name,action:'add',after:{name},warnings:[]}));
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:false});
    if(url.endsWith('/batches'))return json(batches);
    if(url.includes('/changes?'))return json({total:waiting.length,items:waiting});
    const body=JSON.parse(String(init?.body ?? '{}'));
    if(url.endsWith('/review/impact'))return json({version:'v'+body.ids,terms:[],domains:[],choices:{}});
    if(url.endsWith('/review')){decisions.push(body);waiting=waiting.filter(item=>!body.ids.includes(item.id));}
    return json({count:1});
  }));
  render(<><StandardsReview onNavigate={vi.fn()}/><ToastLayer/></>);
  await click(u,'정지 검토');
  const dialog=()=>within(screen.getByRole('dialog'));
  await u.type(dialog().getByLabelText('관리자 이름'),'관리자');
  await u.type(dialog().getByLabelText('관리자 키'),'test-key');
  await u.type(dialog().getByLabelText(/검토 의견/),'정지 의견');
  await click(u,'다음 항목');
  expect(screen.getByRole('dialog',{name:'공구 · 추가 검토'})).toBeTruthy();
  expect(dialog().getByText('2 / 3')).toBeTruthy();
  expect(dialog().getByLabelText(/검토 의견/)).toHaveProperty('value','');
  await click(u,'이전 항목');
  expect(dialog().getByLabelText(/검토 의견/)).toHaveProperty('value','정지 의견');
  await waitFor(()=>expect(dialog().getByRole('button',{name:'승인하고 반영'})).toHaveProperty('disabled',false));
  await click(u,'승인하고 반영');
  expect(await screen.findByRole('dialog',{name:'공구 · 추가 검토'})).toBeTruthy();
  expect(dialog().getByText('1 / 2')).toBeTruthy();
  expect(dialog().getByLabelText('관리자 키')).toHaveProperty('value','test-key');
  await click(u,'다음 항목');
  expect(dialog().getByText('점검표 용어')).toBeTruthy();
  for (const name of ['밀봉','공구']) {
    expect(await screen.findByRole('dialog',{name:name+' · 추가 검토'})).toBeTruthy();
    await waitFor(()=>expect(dialog().getByRole('button',{name:'승인하고 반영'})).toHaveProperty('disabled',false));
    await click(u,'승인하고 반영');
  }
  await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
  expect(decisions.map(({batch,ids,impact,note})=>[batch,ids,impact,note])).toEqual([[4,[1],'v1','정지 의견'],[5,[3],'v3',''],[4,[2],'v2','']]);
});

it('자료 두 개를 교체할 때 기존 후보를 경고하고 확정 용어는 유지한다. 지시는 대화창에서만 고정한다',async()=>{
  const user=userEvent.setup();
  const sources=[1,2,3].map(id=>({id,title:'자료'+id,folder:'',domain:'설비'}));
  const old={name:'장비 번호',origin:'nonstandard',definition:'식별자',unknown:[],domains:[],compare:[],abbr:'DEV_NO',english:'Device Number'};
  const row={line:1,column:'EQ_NO',version:1,state:'reviewed',basis:'AI 비표준 추천',name:old.name,abbr:old.abbr,
    recommendation_context:'before',proposal:{standard:[],nonstandard:[old],errors:{},context:'before',documents:[1,2]}};
  const saved:unknown[]=[];
  let view={id:7,created:'',prompt:'',context:'before',documents:[1,2],linked:[],rows:[row]};
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/sources'))return json({sources,folders:[]});
    if(url.endsWith('/ai/status'))return json({configured:true});
    if(init?.method==='PUT'){
      const input=JSON.parse(String(init.body));saved.push(input);view={...view,...input,context:'after'};
    }
    if(init?.method==='POST')saved.push('모델 호출');
    return json(view);
  }));
  const {default:Register}=await import('../standards/StandardsRegister');
  render(<><Register active work={7} onNavigate={vi.fn()}/><ToastLayer/></>);
  await user.click(await screen.findByRole('button',{name:/맥락 문서 2개/}));
  expect(screen.queryByLabelText('AI에게 줄 지시')).toBeNull();
  await user.click(await screen.findByRole('button',{name:'선택 해제'}));
  await user.click(await screen.findByLabelText('자료3'));
  await user.click(screen.getByRole('button',{name:'저장'}));
  const warn=within(await screen.findByRole('dialog',{name:'업무 자료 변경'}));
  await user.click(warn.getByRole('button',{name:'취소'}));
  expect(saved).toEqual([]);
  await user.click(screen.getByRole('button',{name:'저장'}));
  await user.click(await screen.findByRole('button',{name:'변경 저장'}));
  expect(await screen.findByText('이전 맥락 · 다시 추천 필요')).toBeTruthy();
  expect(screen.getByLabelText('1행 확정 용어').textContent).toContain(old.name);
  expect(screen.getByRole('button',{name:old.name})).toHaveProperty('disabled',true);
  await user.type(screen.getByLabelText('표준화 도우미에게 요청'),'정의서 우선');
  await user.click(screen.getByRole('button',{name:'지시 고정'}));
  await user.click(await screen.findByRole('button',{name:'변경 저장'}));
  expect(await screen.findByText(/고정 지시 · 정의서 우선/)).toBeTruthy();
  await user.click(screen.getByRole('button',{name:'고정 지시 해제'}));
  await user.click(await screen.findByRole('button',{name:'변경 저장'}));
  expect(saved).toEqual([{prompt:'',documents:[3],context:'before'},{prompt:'정의서 우선',documents:[3],context:'after'},
    {prompt:'',documents:[3],context:'after'}]);
});

it('신청 작업표와 최종 검토가 선택을 유지하고 신청 성공 뒤 미처리 행만 남긴다',async()=>{
  const user=userEvent.setup();
  const rows=['reviewed','ready','reviewed','missing','pending','approved','deleted','rejected','linked'].map((state,i)=>({
    line:i+1,version:i+3,table:'TEST',system:'SYS',column:'FIELD_'+(i+1),state,
    name:state==='missing'?'':'용어'+(i+1),abbr:'TERM_'+(i+1),basis:'직접 수정',
  }));
  const sent:unknown[]=[];
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    if(url.endsWith('/ai/status'))return json({configured:false});
    if(url.endsWith('/submit')){
      const body=JSON.parse(String(init?.body));
      sent.push(body);
      rows.forEach(row=>{if(body.lines.includes(row.line))row.state='pending';});
      return json({batch:8,count:1});
    }
    if(url.endsWith('/finalize'))return json({...rows.find(row=>url.includes('/rows/'+row.line+'/'))!,domains:[],notice:''});
    return json({id:15,created:'',prompt:'',documents:[],rows});
  }));
  const {default:Register}=await import('../standards/StandardsRegister');
  render(<><Register active work={15} onNavigate={vi.fn()}/><ToastLayer/></>);
  expect(await screen.findByText(/남은 5 \/ 9행/)).toBeTruthy();
  for(const i of [5,6,7,9])expect(screen.queryByText('FIELD_'+i)).toBeNull();
  for(const i of [4,8])expect(screen.getByLabelText(i+'행 신청 선택')).toHaveProperty('disabled',true);
  const all=screen.getByLabelText('표시된 신청 가능 행 전체 선택');
  expect(all).toHaveProperty('indeterminate',true);
  await user.click(all);
  expect(screen.getByRole('button',{name:'3행 신청 검토'})).toHaveProperty('disabled',false);
  await click(user,'전체 해제');
  expect(screen.getByRole('button',{name:'0행 신청 검토'})).toHaveProperty('disabled',true);
  await click(user,'검토 완료만');
  await click(user,'2행 신청 검토');
  const dialog=within(screen.getByRole('dialog'));
  expect(await dialog.findByLabelText('1행 영문 약어')).toHaveProperty('value','TERM_1');
  expect(dialog.queryByText('FIELD_2')).toBeNull();
  await user.click(dialog.getByRole('button',{name:'전체 해제'}));
  expect(dialog.getByRole('button',{name:'0행 신청하기'})).toHaveProperty('disabled',true);
  await user.click(dialog.getByRole('button',{name:'전체 선택'}));
  await user.click(dialog.getByLabelText('1행 신청 포함'));
  expect(dialog.getByLabelText('검토 목록 전체 선택')).toHaveProperty('indeterminate',true);
  await user.click(dialog.getByRole('button',{name:'돌아가기'}));
  expect(screen.getByLabelText('1행 신청 선택')).toHaveProperty('checked',false);
  expect(screen.getByLabelText('3행 신청 선택')).toHaveProperty('checked',true);
  expect(sent).toHaveLength(0);
  await click(user,'1행 신청 검토');
  const final=within(screen.getByRole('dialog'));
  await user.clear(final.getByLabelText('요청자'));
  await user.type(final.getByLabelText('요청자'),'검토자');
  await final.findByLabelText('3행 영문 약어');
  await user.click(final.getByRole('button',{name:'1행 신청하기'}));
  expect(await screen.findByText(/남은 4 \/ 9행/)).toBeTruthy();
  expect(sent).toEqual([{author:'검토자',note:'',lines:[3],versions:{3:5}}]);
  expect(screen.queryByText('FIELD_3')).toBeNull();
  expect(screen.getByLabelText('1행 신청 선택')).toHaveProperty('checked',false);
  expect(screen.getByRole('button',{name:'0행 신청 검토'})).toHaveProperty('disabled',true);
});

it('선택한 행만 검토하며 필터로 가린 행은 포함하지 않는다',async()=>{
  const user=userEvent.setup();
  const rows=[1,2].map(line=>({line,version:1,table:'TB',column:'ATTR_'+line,state:'reviewed',name:'항목'+line,abbr:'ATTR_'+line,
    compare:line===1?[{relation:'같은 이름',name:'항목1',abbr:'ATTR_1',line:3,sources:1}]:[]}));
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>url.endsWith('/ai/status')?json({configured:false}):json({id:16,created:'',documents:[],rows})));
  const {default:Register}=await import('../standards/StandardsRegister');
  render(<><Register active work={16} onNavigate={vi.fn()}/><ToastLayer/></>);
  await click(user,'사전 중복 후보만 보기');
  await click(user,'1행 신청 검토');
  const dialog=within(screen.getByRole('dialog'));
  expect(dialog.getByLabelText('1행 신청 포함')).toHaveProperty('checked',true);
  expect(dialog.queryByLabelText('2행 신청 포함')).toBeNull();
  await user.click(dialog.getByRole('button',{name:'돌아가기'}));
  await click(user,'전체 해제');
  await click(user,'사전 중복 후보만 보기');
  expect(screen.getByLabelText('1행 신청 선택')).toHaveProperty('checked',false);
  expect(screen.getByLabelText('2행 신청 선택')).toHaveProperty('checked',true);
});

it('신청 검토는 용어 설명을 쓰는 동안 추론과 쓰인 글을 보이고, 끝나면 고칠 수 있는 칸으로 바꾼다',async()=>{
  const encoder=new TextEncoder();
  let live:ReadableStreamDefaultController<Uint8Array>|undefined, id=0;
  const send=(...frames:[string,unknown][])=>act(()=>{for(const [event,value] of frames)
    live!.enqueue(encoder.encode('id: '+(++id)+'\nevent: '+event+'\ndata: '+JSON.stringify(value)+'\n\n'));});
  vi.stubGlobal('fetch',vi.fn(async()=>new Response(new ReadableStream<Uint8Array>({start(controller){live=controller;}}),{headers:{'Content-Type':'text/event-stream'}})));
  const base={line:1,version:2,system:'MNT',table:'EQ',column:'EQNO',name:'설비 번호',abbr:'EQUIP_NO',english:'',domain:'',definition:'',state:'reviewed'} as unknown as WorkRow;
  const {default:FinalReview}=await import('../standards/FinalReview');
  function Review() {
    const [rows,setRows]=useState([base]);
    return <FinalReview work={7} choice={{effort:'high'}} rows={rows} replace={next=>setRows([next])} confirm={()=>{}} error="" busy={false} by="" setBy={()=>{}} note="" setNote={()=>{}} close={()=>{}}/>;
  }
  render(<Review/>);
  await waitFor(()=>expect(live).toBeTruthy());
  send(['stage','describe'],['stage','thinking'],['thinking',{text:'구성 단어의 뜻을 본다',tokens:40,seconds:3}]);
  expect(await screen.findByText('구성 단어의 뜻을 본다')).toBeTruthy();
  send(['delta','설비를 '],['delta','구별하는 번호']);
  expect(await screen.findByText('설비를 구별하는 번호')).toBeTruthy();
  send(['spent',{wait:1,thinking:{tokens:400,seconds:9},answer:{tokens:20,seconds:1}}],['result',{...base,definition:'설비를 구별하는 번호',domains:[],notice:''}]);
  expect(await screen.findByLabelText('1행 용어 설명')).toHaveProperty('value','설비를 구별하는 번호');
  expect(screen.getByText('추론 약 400토큰 9초, 답 약 20토큰 1초')).toBeTruthy();
});
