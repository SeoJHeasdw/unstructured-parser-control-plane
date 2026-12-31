import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ChunkWorkspace from '../ChunkWorkspace';
import { ChunkEditor, rowsOf } from '../retrieval/ChunkEditor';
import { labelsOf } from '../retrieval/chunk-outline';
import { memoryStorage } from './testEnv';

const doc = {id:'d',name:'A.pdf',format:'pdf',size_bytes:32768,updated_at:'2026-01-01',status:'completed'};
const rows = ['First. Second.', 'Last.'].map((text,index)=>({
  text, index, kind:'text', flags:[], heading_path:[], start:index*20, end:index*20+text.length, est_tokens:4, line:index+1,
}));
const saved = {state:'ready',run_id:'r',revision:'v1',strategy_label:'요소 단위',strategy:{name:'요소 단위',kind:'element',params:{size:400,unit:'tokens'}},chunks:rows};
const writes = vi.fn();
const summaries = vi.fn();
let chats:{key:string;label:string;model:string}[] = [];
const detail = () => within(screen.getByRole('article'));
const findDetail = (text:string) => screen.findByRole('article').then(el=>within(el).findByText(text));
const flow = () => screen.getByRole('radio',{name:'펼쳐 읽기'});
const button = (name:string|RegExp) => screen.getByRole('button',{name});
const response = (data:unknown) => new Response(JSON.stringify(data));

beforeEach(()=>{
  memoryStorage();
  writes.mockClear();
  summaries.mockClear();
  chats=[];
  const documents=[doc,{...doc,name:'B.xlsx',format:'xlsx',id:'b',status:'uploaded'}];
  vi.stubGlobal('fetch',vi.fn(async (url:RequestInfo | URL, options?:RequestInit)=>{
    const upload = options?.body instanceof ArrayBuffer;
    const path = upload ? String(url).split('?')[0] : String(url);
    if (path.startsWith('/api/live/documents?')) {
      const q = new URL(path,'http://localhost').searchParams.get('q') ?? '';
      const list = documents.filter(d=>d.name.includes(q));
      return response({documents:list,total:list.length});
    }
    if (path==='/api/live/documents/d') return response(doc);
    if (path==='/api/live/documents/b') return response({...documents[1],status:'completed'});
    if (path==='/api/live/documents/deck') return response({...doc,id:'deck'});
    if (path==='/api/live/documents/deck/chunks') return response({...saved,chunks:Array.from({length:21},(_,index)=>({...rows[0],index,page:index+1,text:'제목 '+(index+1)}))});
    if (path==='/api/live/documents/long') return response({...doc,id:'long'});
    if (path==='/api/live/documents/long/chunks') return response({...saved,chunks:Array.from({length:101},(_,index)=>({...rows[0],index,text:'Line '+(index+1)}))});
    if (path==='/api/live/documents/b/chunks') return response(saved);
    if (path==='/api/retrieval/config') return response({connections:[{key:'embed',configured:true,label:'시험',models:['model']}],chats});
    if (path==='/api/live/documents/d/chunks') return response(saved);
    const data = upload ? { name: new URL(String(url),'http://localhost').searchParams.get('filename') } : JSON.parse(String(options?.body ?? '{}'));
    if (path==='/api/retrieval/chunk' && data.summary_only) {
      summaries(data);
      return response({source:{run_id:'r'},results:[{stats:{count:3,chars:{median:65,max:120},tables_total:0}}]});
    }
    writes(path,data);
    if (path.endsWith('/suggest')) return response({left:'First.',right:'Second.',model:'chat2'});
    if (path==='/api/retrieval/chunk') return response({source:{run_id:'r'}, results:[{chunks:rows,preview_hash:'new'}]});
    if (path==='/api/live/documents') return response({...doc,status:'uploaded'});
    if (path==='/api/live/documents/b/process') return response({...documents[1],status:'completed'});
    if (path.endsWith('/process')) return response(doc);
    if (path.endsWith('/apply')) return response({...saved,custom:true,revision:'v2',chunks:[{...rows[0],text:data.items[0].text}]});
    if (path.endsWith('/embed')) return response({count:1,dims:2,model:'model'});
    throw new Error(path);
  }));
});
afterEach(()=>{cleanup();vi.unstubAllGlobals();});

function desk(requested?:string) {
  const user=userEvent.setup(), compare=vi.fn(), navigate=vi.fn();
  render(<ChunkWorkspace active requested={requested} onDocument={vi.fn()} onNavigate={navigate} onCompare={compare} transfer={null} onConsumed={vi.fn()}/>);
  return {user,compare,navigate};
}

it('처음에는 문서를 자동 선택하지 않고 사용자가 문서함에서 파일을 고른다',async()=>{
  const {user,navigate}=desk();
  const file=await screen.findByRole('button',{name:/A\.pdf/});
  expect(screen.queryByText('First. Second.')).toBeNull();
  expect(button('내 컴퓨터에서 선택')).toBeTruthy();
  await user.click(file);
  await findDetail('First. Second.');
  expect(navigate).toHaveBeenCalledWith({page:'chunks',doc:'d'});
  expect(screen.queryByRole('textbox',{name:'청크 본문'})).toBeNull();
  await user.click(button('다른 파일 선택'));
  await screen.findByRole('searchbox',{name:'문서함 파일 검색'});
  await user.click(button('닫기'));
  expect(detail().getByText('First. Second.')).toBeTruthy();
  expect(writes).not.toHaveBeenCalled();
});

it('로컬 파일은 선택한 뒤 다시 확인할 때만 전송하고 읽는다',async()=>{
  const {user}=desk();
  const file=new File(['example'],'A.pdf',{type:'application/pdf'});
  await user.upload(screen.getByLabelText('컴퓨터에서 파일 선택'),file);
  expect(writes).not.toHaveBeenCalled();
  await user.click(button('파일 읽고 나누기'));
  await findDetail('First. Second.');
  expect(writes.mock.calls.map(([url])=>url)).toEqual(['/api/live/documents','/api/live/documents/d/process']);
  expect(writes.mock.calls[0][1].name).toBe('A.pdf');
});

it('여러 청크를 함께 읽고 접거나 단어로 찾을 수 있다',async()=>{
  const {user}=desk('d');
  await findDetail('First. Second.');
  await user.click(flow());
  await user.click(button(/^2.*Last/));
  expect(screen.getAllByRole('button',{name:'청크 편집'})).toHaveLength(2);
  await user.click(button('모두 접기'));
  expect(screen.queryByRole('button',{name:'청크 편집'})).toBeNull();
  await user.type(screen.getByRole('searchbox',{name:'청크에서 찾기'}),'LAST');
  expect(screen.getAllByRole('article')).toHaveLength(1);
  await user.click(button('모두 펼치기'));
  expect(within(screen.getByRole('article')).getByText('Last.')).toBeTruthy();
  expect(writes).not.toHaveBeenCalled();
});

it('커서 분할을 되돌리고 병합한 초안을 확인 후 적용한다. 임베딩은 새 버전에만 요청한다',async()=>{
  const {user}=desk('d');
  await findDetail('First. Second.');
  await user.click(flow());
  await user.click(button('청크 편집'));
  const input=screen.getByRole<HTMLTextAreaElement>('textbox',{name:'청크 본문'});
  input.setSelectionRange(6,6);
  await user.click(button('여기서 나누기'));
  expect(screen.getByText('First.')).toBeTruthy();
  expect(screen.getByText('Second.')).toBeTruthy();
  expect(screen.getAllByRole('button',{name:'청크 편집'})).toHaveLength(2);
  await user.click(button('실행 취소'));
  expect(screen.getByText('First. Second.')).toBeTruthy();
  await user.click(button('청크 편집'));
  await user.click(button('다음 청크와 합치기'));
  expect(screen.getAllByRole('article')).toHaveLength(1);
  expect(screen.queryByRole('button',{name:'의미 검색'})).toBeNull();
  expect(button('임베딩').hasAttribute('disabled')).toBe(true);
  await user.click(button('문서에 적용'));
  expect(writes).not.toHaveBeenCalled();
  await user.click(button('이 문서에 적용'));
  await screen.findByText(/청크를 저장하고 키워드 색인을/);
  expect(writes).toHaveBeenCalledWith('/api/retrieval/workspace/d/apply',{run_id:'r',revision:'v1',items:[{refs:[0,1],text:'First. Second.\n\nLast.'}]});
  await user.click(button('임베딩'));
  expect(screen.getByText(/콘솔 PC · Milvus 미연결/)).toBeTruthy();
  expect(writes).toHaveBeenCalledTimes(1);
  await user.click(button('임베딩 실행'));
  expect((await screen.findByRole('link',{name:'로컬 벡터 보기'})).getAttribute('href')).toContain('view=vectordb&doc=d');
  expect(writes).toHaveBeenLastCalledWith('/api/retrieval/workspace/d/embed',{run_id:'r',revision:'v2',connection:'embed',model:'model',allow_model:true,destination:'local'});
});

it('나누는 방법을 열어 열 기준을 비교에 보내도 저장 청크는 유지되고 생성 모델이 없으면 제안 요청을 막는다', async()=>{
  const {user,compare}=desk('d');
  await findDetail('First. Second.');
  expect(screen.queryByRole('button',{name:'표 · 열별'})).toBeNull();
  await user.click(button('분할 설정'));
  await user.click(button('표 · 열별'));
  await user.click(button('비교에 추가'));
  expect(compare).toHaveBeenCalledWith('d',expect.objectContaining({kind:'element',params:expect.objectContaining({table:'columns'})}));
  expect(detail().getByText('First. Second.')).toBeTruthy();
  await user.click(button('LLM 분할 제안'));
  expect(button('분할 위치 제안받기').hasAttribute('disabled')).toBe(true);
  expect(writes).not.toHaveBeenCalled();
});

it('문서함에서 파일을 검색하고 아직 읽지 않은 파일은 확인 후 처리한다',async()=>{
  const {user}=desk();
  await screen.findByRole('button',{name:/A\.pdf/});
  await user.type(screen.getByRole('searchbox',{name:'문서함 파일 검색'}),'B.');
  await user.click(await screen.findByRole('button',{name:/B\.xlsx/}));
  expect(screen.queryByRole('button',{name:/A\.pdf/})).toBeNull();
  expect(writes).not.toHaveBeenCalled();
  await user.click(button('파일 읽고 나누기'));
  await findDetail('First. Second.');
  expect(writes.mock.calls.map(([url])=>url)).toEqual(['/api/live/documents/b/process']);
});

it('마지막 청크를 검색해 편집할 때 앞쪽 청크를 한꺼번에 열지 않는다',async()=>{
  const {user}=desk('long');
  await findDetail('Line 1');
  await user.click(flow());
  expect(screen.getAllByRole('article')).toHaveLength(24);
  await user.type(screen.getByRole('searchbox',{name:'청크에서 찾기'}),'Line 101');
  expect(screen.getByRole('article').querySelector('mark')?.textContent).toBe('Line 101');
  await user.click(button(/101.*Line 101/));
  await user.click(button('청크 편집'));
  expect(screen.getByRole<HTMLTextAreaElement>('textbox',{name:'청크 본문'}).value).toBe('Line 101');
  expect(screen.getAllByRole('article')).toHaveLength(5);
  await user.click(button('이전 청크 24개 보기'));
  expect(screen.getAllByRole('article')).toHaveLength(29);
  await user.click(button('다음에 추가'));
  const input=screen.getByRole<HTMLTextAreaElement>('textbox',{name:'청크 본문'});
  expect(input.value).toBe('');
  expect(button('문서에 적용').hasAttribute('disabled')).toBe(true);
  await user.type(input,'New');
  await user.click(button('편집 마치기'));
  expect(screen.getByText('New')).toBeTruthy();
  expect(screen.getByText('Line 101')).toBeTruthy();
  expect(button('문서에 적용').hasAttribute('disabled')).toBe(false);
  expect(writes).not.toHaveBeenCalled();
});

it('21개를 한 번에 탐색하고 목록, 문서 띠, 본문의 위치를 맞춘다',async()=>{
  const {user}=desk('deck');
  await findDetail('제목 1');
  const index=screen.getByRole('listbox',{name:'청크 목록'});
  expect(within(index).getAllByRole('option')).toHaveLength(21);
  await user.click(within(index).getByRole('option',{name:/21.*제목 21/}));
  expect(detail().getByText('제목 21')).toBeTruthy();
  expect(button('다음 청크').hasAttribute('disabled')).toBe(true);
  expect(detail().getByRole('link',{name:/원문 보기/}).getAttribute('href')).toContain('page=21');
  await user.keyboard('{ArrowUp}');
  expect(detail().getByText('제목 20')).toBeTruthy();
  await user.click(button('청크 17로 이동'));
  await user.click(button('이전 청크'));
  expect(detail().getByText('제목 16')).toBeTruthy();
  await user.click(flow());
  expect(screen.getAllByRole('article')).toHaveLength(21);
  expect(screen.getByRole('button',{name:/^16/}).getAttribute('aria-expanded')).toBe('true');
  expect(writes).not.toHaveBeenCalled();
});

it('목차에 묶어 보이고, 크기 상한을 넘은 청크와 앞뒤로 잘린 자리를 알린다',()=>{
  const at=(path:string[],text:string,extra={})=>({...rows[0],heading_path:['절차서',...path],text,start:0,end:text.length,chars:text.length,...extra});
  const drafts=rowsOf([
    at([],'# 절차서\n\n여는 글'),
    at(['1. 점검','1.1 기준'],'## 1. 점검\n\n### 1.1 기준\n\n기준을 적는다.',{start:100,end:140}),
    at(['1. 점검','1.2 절차'],'### 1.2 절차\n\n절차를 적는다.',{start:130,end:180,est_tokens:900}),
    at(['1. 점검','1.2 절차'],'이어지는 절차.'),
    at(['2. 접수'],'| 항목 | 값 |\n|---|---|\n| 진동 | 2.8 |',{kind:'table'}),
    at(['2. 접수'],'접수 번호를 남긴다.'),
  ] as never);
  expect(labelsOf(drafts).map(({group,title,lead})=>[group,title,lead])).toEqual([
    ['','절차서','여는 글'],['1. 점검','1.1 기준','기준을 적는다.'],['1. 점검','1.2 절차','절차를 적는다.'],['1. 점검','1.2 절차','이어지는 절차.'],
    ['2. 접수','','항목  ·  값'],['2. 접수','','접수 번호를 남긴다.'],
  ]);
  const pick=vi.fn();
  render(<ChunkEditor doc={doc as never} stale={false} run="r" rows={drafts} selected={2} readOnly={false} view="split" actions={null}
    measure={{unit:'tokens',limit:400}} onNavigate={vi.fn()} onSelect={pick} onSuggest={vi.fn()} replace={vi.fn()}/>);
  const list=screen.getByRole('listbox',{name:'청크 목록'});
  expect([...list.querySelectorAll('.ui-listbox-group')].map(el=>el.textContent)).toEqual(['1. 점검','2. 접수']);
  expect(within(list).getAllByRole('option')[3].textContent).not.toContain('1.2 절차');
  expect(within(list).getAllByRole('option')[2].querySelector('.cw-gauge')?.className).toContain('is-over');
  expect(detail().getByText('10자 겹침')).toBeTruthy();
  expect(button('앞 청크 2의 끝으로 이동').textContent).toContain('기준을 적는다.');
  button('뒤 청크 4의 시작으로 이동').click();
  expect(pick).toHaveBeenCalledWith(3);
});

it('검색으로 101번을 찾아 편집하고, 검색어가 없으면 전체 목록으로 복귀한다',async()=>{
  const {user}=desk('long');
  await findDetail('Line 1');
  const input=screen.getByRole('searchbox',{name:'청크에서 찾기'});
  await user.type(input,'Line 101');
  expect(screen.getAllByRole('option')).toHaveLength(1);
  expect(detail().getByText('Line 101')).toBeTruthy();
  await user.type(input,'x');
  expect(screen.queryByRole('article')).toBeNull();
  await user.click(button('전체 보기'));
  await user.click(button('청크 편집'));
  await user.click(button('다음에 추가'));
  expect(button('문서에 적용').hasAttribute('disabled')).toBe(true);
  await user.type(screen.getByRole('textbox',{name:'청크 본문'}),'새 내용');
  await user.click(button('편집 마치기'));
  expect(detail().getByText('새 내용')).toBeTruthy();
  await user.click(button('실행 취소'));
  expect(detail().getByText('Line 101')).toBeTruthy();
  expect(writes).not.toHaveBeenCalled();
});

it('분할 설정에서 고정 길이를 바꿔 로컬 통계를 확인하고 미리보기를 취소하면 21번으로 돌아온다',async()=>{
  const {user}=desk('deck');
  await findDetail('제목 1');
  await user.click(screen.getByRole('option',{name:/21.*제목 21/}));
  await user.click(button('분할 설정'));
  await user.click(button('고정 길이'));
  await user.click(button('600토큰'));
  expect(screen.getByRole<HTMLInputElement>('spinbutton',{name:'겹침'}).value).toBe('40');
  await user.click(button('20%'));
  await user.click(button('표 · 행별'));
  expect(screen.getByRole<HTMLInputElement>('spinbutton',{name:'행 묶음 크기'}).value).toBe('1');
  await user.click(button('고정 길이'));
  await screen.findByText('120자');
  expect(summaries).toHaveBeenLastCalledWith(expect.objectContaining({
    source:{doc_id:'deck',run_id:'r'},summary_only:true,strategies:[expect.objectContaining({kind:'fixed',params:{unit:'tokens',size:600,overlap:120}})],
  }));
  expect(writes).not.toHaveBeenCalled();
  await user.click(button('나눈 결과 미리보기'));
  await findDetail('First. Second.');
  await user.click(button('미리보기 취소'));
  expect(detail().getByText('제목 21')).toBeTruthy();
  expect(writes).toHaveBeenCalledTimes(1);
});

it('생성 모델이 없으면 설정으로 이동하고, 의미 기반 분할은 임베딩을 명시적으로 실행한다',async()=>{
  const {user,navigate}=desk('d');
  await findDetail('First. Second.');
  await user.click(button('LLM 분할 제안'));
  const link=screen.getByRole('link',{name:'생성 모델 설정'});
  expect(link.getAttribute('href')).toContain('tab=chat');
  await user.click(link);
  expect(navigate).toHaveBeenCalledWith({page:'models',modelTab:'chat',doc:'d'});
  await user.click(button('분할 설정'));
  await user.click(button('의미 기반'));
  expect(screen.getByRole('link',{name:'임베딩 모델 설정'}).getAttribute('href')).toContain('tab=embed');
  expect(writes).not.toHaveBeenCalled();
  await user.click(button('임베딩으로 미리보기'));
  expect(writes).toHaveBeenCalledWith('/api/retrieval/chunk',expect.objectContaining({
    embed:true,strategies:[expect.objectContaining({kind:'semantic',params:expect.objectContaining({model:'model',connection:'embed'})})],
  }));
});

it('설정의 기본·보조 생성 모델 중 선택한 연결에만 현재 본문을 보내고 제안을 검토 후 초안에 반영한다',async()=>{
  chats=[{key:'primary',label:'기본',model:'chat1'},{key:'secondary',label:'보조',model:'chat2'}];
  const {user}=desk('d');
  await findDetail('First. Second.');
  await user.click(button('분할 설정'));
  await user.click(within(screen.getByRole('dialog')).getByRole('button',{name:'LLM 분할 제안'}));
  const select=screen.getByRole<HTMLSelectElement>('combobox',{name:'분할 제안 모델'});
  expect(select.value).toBe('primary');
  await user.selectOptions(select,'secondary');
  expect(writes).not.toHaveBeenCalled();
  await user.click(button('분할 위치 제안받기'));
  expect(writes).toHaveBeenCalledWith('/api/retrieval/workspace/d/suggest',{
    run_id:'r',revision:'v1',allow_model:true,connection:'secondary',text:'First. Second.',
  });
  expect(detail().getByText('First. Second.')).toBeTruthy();
  await user.click(button('여기서 나누기'));
  expect(detail().getByText('First.')).toBeTruthy();
  await user.click(button('다음 청크'));
  expect(detail().getByText('Second.')).toBeTruthy();
  await user.click(button('실행 취소'));
  expect(detail().getByText('First. Second.')).toBeTruthy();
  expect(writes).toHaveBeenCalledTimes(1);
});

it.each([['문맥 기반','LLM으로 미리보기','context'],['문맥 + 의미','두 단계로 미리보기','hybrid']])(
  '%s은 문서 전체에 선택한 생성 모델과 지침을 명시적으로 보낸다',async(label,action,kind)=>{
    chats=[{key:'primary',label:'기본',model:'chat1'},{key:'secondary',label:'보조',model:'chat2'}];
    const {user}=desk('d');
    await findDetail('First. Second.');
    await user.click(button('분할 설정'));
    await user.click(button(label));
    await user.selectOptions(screen.getByLabelText('문맥 분할 생성 모델'),'secondary');
    await user.type(screen.getByLabelText('분할 지침'),'Keep exceptions');
    expect(writes).not.toHaveBeenCalled();
    await user.click(button(action));
    const request=writes.mock.calls[0][1];
    expect(request).toMatchObject({generate:true,source:{doc_id:'d',run_id:'r'},strategies:[{kind,params:{instruction:'Keep exceptions',chat:'secondary'}}]});
    expect(request.embed).toBe(kind==='hybrid'?true:undefined);
    expect(screen.queryByRole('button',{name:'의미 검색'})).toBeNull();
    expect(button('임베딩').hasAttribute('disabled')).toBe(true);
  });

it('문맥 분할에는 생성 모델 설정이 필요하다',async()=>{
  const {user}=desk('d');
  await findDetail('First. Second.');
  await user.click(button('분할 설정'));
  await user.click(button('문맥 + 의미'));
  expect(button('두 단계로 미리보기').hasAttribute('disabled')).toBe(true);
  expect(screen.getByRole('link',{name:'생성 모델 설정'}).getAttribute('href')).toContain('tab=chat');
  expect(writes).not.toHaveBeenCalled();
});

it('Milvus 서버와 DB를 보여 주고 사용자가 실행해야 적재를 요청한다',async()=>{
  const original=vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation((url,opts)=> String(url)==='/api/retrieval/config'?
    Promise.resolve(response({connections:[{key:'embed',configured:true,label:'시험',models:['model']}],
      milvus:{configured:true,uri:'https://db.invalid',target:'server-db',db:'default',
        collections:[{name:'qc_docs',id:'56789',model:null,dims:4},{name:'another',id:'99999',model:'other',dims:4}]}})):original(url,opts));
  const {user}=desk('d');
  await findDetail('First. Second.');
  await user.click(button('임베딩'));
  const select=screen.getByLabelText('벡터 저장 위치');
  expect(select).toHaveProperty('value','milvus');
  expect(screen.getByRole('option',{name:/db.invalid/})).toBeTruthy();
  await user.selectOptions(select,'local');
  expect(screen.queryByLabelText('저장 컬렉션')).toBeNull();
  await user.selectOptions(select,'milvus');
  expect(screen.getByRole('option',{name:/another/})).toHaveProperty('disabled',true);
  await user.selectOptions(screen.getByLabelText('저장 컬렉션'),'56789');
  expect(writes).not.toHaveBeenCalled();
  await user.click(button('임베딩 실행'));
  expect(writes).toHaveBeenCalledWith('/api/retrieval/workspace/d/embed',expect.objectContaining({allow_model:true,destination:'milvus',target:'server-db',collection:'qc_docs',collection_id:'56789'}));
});

it('세 방식 비교는 선택한 크기와 두 모델을 유지하고 실행 없이 비교로 이동한다',async()=>{
  chats=[{key:'secondary',label:'보조',model:'chat2'}];
  const {user,compare}=desk('d');
  await findDetail('First. Second.');
  await user.click(button('분할 설정'));
  await user.click(button('문맥 + 의미'));
  await user.type(screen.getByLabelText('분할 지침'),'Keep exceptions');
  await user.click(button('세 방식 비교'));
  expect(compare).toHaveBeenCalledWith('d',[
    expect.objectContaining({kind:'semantic',params:expect.objectContaining({size:400,model:'model'})}),
    expect.objectContaining({kind:'context',params:expect.objectContaining({size:400,chat:'secondary',instruction:'Keep exceptions'})}),
    expect.objectContaining({kind:'hybrid',params:expect.objectContaining({size:400,model:'model',chat:'secondary',instruction:'Keep exceptions'})}),
  ]);
  expect(writes).not.toHaveBeenCalled();
});
