import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import StandardsEvidence from '../standards/StandardsEvidence';
import StandardsMapping from '../standards/StandardsMapping';
import StandardsReview from '../standards/StandardsReview';
import { memoryStorage } from './testEnv';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {status});
const source = {id:7, title:'판매.xlsx', domain:'판매', folder:'원천', format:'xlsx', size:100, links:0, pages:0, created:''};
const memo = {...source,id:9,title:'인터뷰',folder:'참고',format:'note'};
const left = {source:7,title:source.title,id:10,location:'컬럼 3행',quote:'CUST_NO'};
const right = {source:9,title:memo.title,id:11,location:'메모',quote:'고객 식별 번호'};
const catalog = {sources:[source,memo],connected:true};
const click = async (u: ReturnType<typeof userEvent.setup>, name: string | RegExp) =>
  u.click(await screen.findByRole('button',{name}));
const evidence = () => render(<StandardsEvidence active route={{page:'evidence'}} onNavigate={() => {}}/>);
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
  expect((screen.getByLabelText('영문명') as HTMLInputElement).value).toBe('Identification');
  expect(writes).toHaveLength(0);
});

it('선택한 후보만 다섯 건씩 나눠 의견을 붙이며 관리자의 승인 API는 호출하지 않는다', async () => {
  const u = userEvent.setup();
  const calls: number[][] = [];
  const items = Array.from({length:6}, (_,i) => ({id:i+1,batch:5,kind:'words',action:'add',name:'고객'+i,after:{name:'고객'+i},warnings:[]}));
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/ai/status')) return json({configured:true});
    if (url.endsWith('/batches')) return json([{id:5,kind:'words',author:'검토자',count:6,additions:6,edits:0,deletions:0}]);
    if (url.includes('/changes?')) return json({total:6,items});
    expect(url).toBe('/api/standards/ai/review');
    const {ids} = JSON.parse(String(init?.body));
    calls.push(ids);
    return json({reviews:ids.map((id: number) => ({id,note:'중복 의견 '+id,attention:true,comparison:{name:'고객',abbr:'CUST'}}))});
  }));
  render(<StandardsReview onNavigate={() => {}}/>);
  await u.click(await screen.findByLabelText('현재 페이지 모두 선택'));
  expect(calls).toHaveLength(0);
  await click(u,'선택 6건 AI 검토');
  expect(await screen.findByText(/중복 의견 6/)).toBeTruthy();
  expect(calls).toEqual([[1,2,3,4,5],[6]]);
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('일괄 제안에서 완성된 행은 제외하고 표본 추정과 원문을 구분하며 실패한 행만 재요청한다', async () => {
  const u = userEvent.setup();
  const rows = ['X_CODE','Y_CODE','KNOWN'].map((column,i) => ({
    line:i+1,column,name:i===2?'고객':'',abbr:i===2?'CUST':'',basis:'사전',sample:'C-01',candidates:[]}));
  const generated: string[] = [];
  vi.stubGlobal('fetch',vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/sources')) return json({sources:[],connected:true});
    if (url.endsWith('/columns')) return json({rows,headers:null});
    if (url.endsWith('/advice')) {
      const data = JSON.parse(String(init?.body));
      if (!data.generate) return json({name:data.korean,abbr:'',basis:'단어 확인 필요',candidates:[],hits:[],suggestion:null});
      generated.push(data.column);
      expect(data.allow_inference).toBe(true);
      if (data.column === 'Y_CODE') return json({detail:'설명 부족'},422);
      return json({hits:[],candidates:[],suggestion:{inferred:true,name:'고객번호',id:null,definition:'거래처 식별 번호',reason:'코드 형식',abbr:''}});
    }
    return json({});
  }));
  render(<StandardsMapping active onNavigate={() => {}}/>);
  await click(u,'Excel에서 복사해 붙여 넣기');
  fireEvent.change(screen.getByLabelText('원천 목록'),{target:{value:'X_CODE'}});
  await click(u,'사전으로 이름 찾기');
  await u.click(await screen.findByLabelText(/표본 추정 허용/));
  expect(generated).toEqual([]);
  await click(u,'미완성 2건 AI 일괄 제안');
  await screen.findByText(/제안 실패 1건/);
  expect(generated).toEqual(['X_CODE','Y_CODE']);
  expect(screen.queryByText('인용 원문 열기')).toBeNull();
  expect((screen.getByLabelText('한글 컬럼명') as HTMLInputElement).value).toBe('');
  await click(u,'추정값을 입력란에 넣기');
  expect((screen.getByLabelText('컬럼 정의') as HTMLTextAreaElement).value).toBe('거래처 식별 번호');
  await waitFor(() => expect((screen.getByRole('button',{name:'검토값 적용'}) as HTMLButtonElement).disabled).toBe(false));
  await click(u,'검토값 적용');
  await click(u,'미완성 1건 AI 일괄 제안');
  await waitFor(() => expect(generated).toEqual(['X_CODE','Y_CODE','Y_CODE']));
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
  await u.clear(guide.getByLabelText('업무 영역'));
  await u.type(guide.getByLabelText('업무 영역'),'품질');
  await u.click(guide.getByRole('button',{name:'이 구성으로 폴더 만들기'}));
  expect(await screen.findByText(/폴더 5개를 만들었습니다/)).toBeTruthy();
  expect(saved.map(f => f.domain + ':' + f.path)).toEqual(['품질:','품질:설계','품질:설계/원천','품질:정의서','품질:인터뷰','품질:코드']);
  expect(await screen.findByRole('button',{name:'폴더 정의서'})).toBeTruthy();
});

it('폴더는 탐색기처럼 들어가고, 새 폴더와 설명을 만들며, 파일이 없는 폴더만 지운다', async () => {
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
    if (url.includes('/folders?') && init?.method === 'DELETE') {
      calls.push('remove ' + new URLSearchParams(url.split('?')[1]).get('path'));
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
  await u.click(screen.getByRole('button',{name:'설명 고치기'}));
  await u.click(within(await screen.findByRole('dialog',{name:'폴더 설명'})).getByRole('button',{name:/빈 폴더 지우기/}));
  expect(screen.getByRole('alert').textContent).toContain('폴더와 설명');
  await u.click(screen.getByRole('button',{name:'삭제 확인'}));
  expect(await screen.findByText('정의서 폴더를 지웠습니다.')).toBeTruthy();
  await waitFor(() => expect(screen.queryByRole('button',{name:'폴더 정의서'})).toBeNull());
  expect(screen.getByRole('button',{name:'폴더 원천'})).toBeTruthy();
  expect(calls).toEqual(['save 정의서 · 확정된 업무 정의서','remove 정의서']);
});
