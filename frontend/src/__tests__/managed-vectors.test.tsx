import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import VectorDbWorkspace from '../VectorDbWorkspace';
import { memoryStorage } from './testEnv';

afterEach(()=>{cleanup();vi.unstubAllGlobals();});

function start(requested?:string, stale=false) {
  memoryStorage();
  const navigate=vi.fn();
  const search=vi.fn();
  const doc={name:'A.txt',id:'a',revision:'01',run_id:'run',created_at:'now',chunk_count:1};
  const response=(obj:unknown)=>new Response(JSON.stringify(obj),{status:200});
  const mock=vi.fn(async(url:string,options?:RequestInit)=>{
    if(url==='/api/retrieval/collections') return response({collections:[
      {id:'one',collection:'docops_test',storage:'local',dims:2,model:'test',count:1,documents:[doc]},
      {id:'two',collection:'docops_two',storage:'milvus',db:'default',dims:3,model:'other',count:1,documents:[{...doc,id:'b',name:'B.txt'}]},
    ]});
    if(url==='/api/live/documents/a/chunks') return response({...doc,is_stale:stale,embedding:{created_at:'now',model:'test'},chunks:[{text:'보관 온도'}]});
    if(url==='/api/retrieval/search') {
      search(JSON.parse(String(options?.body)));
      return response({matches:[{name:'A.txt',doc_id:'a',index:0,score:0.81,text:'보관 온도',run_id:'a'.repeat(32),format:'TXT',line:8,regions:[],seq:1}]});
    }
    throw new Error(url);
  });
  vi.stubGlobal('fetch',mock);
  render(<VectorDbWorkspace active view="semantic" requested={requested} onNavigate={navigate}/>);
  return {user:userEvent.setup(),search,navigate,mock};
}

it('청크 작업에서 돌아오면 해당 문서의 청크를 열고 질문을 전송할 때만 검색한다',async()=>{
  const {user,search,mock}=start('a');
  await screen.findByRole('link',{name:'청크 작업'});
  expect(mock.mock.calls.every(([url])=>!url.includes('/example/'))).toBe(true);
  await user.type(screen.getByLabelText('의미 검색'),'온도');
  expect(search).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button',{name:'의미 검색'}));
  await screen.findByText('유사도 0.810');
  expect(screen.getByRole('link',{name:/원문 보기/}).getAttribute('href')).toContain('review=source&line=8&run='+'a'.repeat(32));
  expect(search).toHaveBeenCalledWith({allow_model:true,question:'온도',doc_id:'a',collection:'one'});
  await user.click(screen.getByRole('button',{name:/컬렉션 전체/}));
  expect(screen.queryByText('유사도 0.810')).toBeNull();
  await user.click(screen.getByRole('button',{name:'의미 검색'}));
  expect(search).toHaveBeenLastCalledWith({allow_model:true,question:'온도',collection:'one'});
  await user.selectOptions(screen.getByLabelText('벡터 컬렉션'),'two');
  expect(screen.queryByText('유사도 0.810')).toBeNull();
  expect(screen.getByRole('button',{name:/B.txt/})).toBeTruthy();
  expect(screen.getByLabelText('의미 검색')).toHaveProperty('value','');
});

it('이미 바뀐 문서의 새 청크를 과거 벡터의 본문으로 표시하지 않는다',async()=>{
  const {search}=start('a',true);
  expect((await screen.findByRole('alert')).textContent).toContain('새로고침');
  expect(screen.queryByText('보관 온도')).toBeNull();
  expect(search).not.toHaveBeenCalled();
});

it('지정한 문서의 연결이 사라지면 다른 컬렉션으로 검색 범위를 넓히지 않는다',async()=>{
  const {search}=start('missing');
  expect((await screen.findByRole('alert')).textContent).toContain('벡터 관리');
  expect(screen.queryByLabelText('의미 검색')).toBeNull();
  expect(search).not.toHaveBeenCalled();
});
