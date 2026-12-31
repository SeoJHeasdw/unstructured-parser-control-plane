import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MilvusConnection from '../MilvusSettings';
import VectorDbWorkspace from '../VectorDbWorkspace';

afterEach(()=>{ cleanup(); vi.unstubAllGlobals(); });
const json=(value:unknown)=>new Response(JSON.stringify(value));

it('연결 확인은 초안만 보내고 저장 후에는 비밀 값을 다시 보여 주지 않는다',async()=>{
  const user=userEvent.setup();
  const initial={origin:'env',revision:'env',uri:'',db:'default',timeout:30,token_set:false,configured:false};
  const send=vi.fn(async(url:string,init?:RequestInit)=>{
    if(!init?.method) return json(initial);
    if(url.endsWith('/check')) return json({ok:true,db:'default',db_found:true,latency_ms:32});
    return json({...initial,origin:'saved',revision:'2',uri:'https://db.invalid',token_set:true,configured:true});
  });
  vi.stubGlobal('fetch',send);
  render(<MilvusConnection onNavigate={vi.fn()}/>);
  await user.type(await screen.findByLabelText('서버 주소'),'https://db.invalid');
  await user.type(screen.getByLabelText('인증 토큰'),'temporary');
  expect(send).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('button',{name:'연결 확인'}));
  await screen.findByText(/조회 성공/);
  expect(send.mock.calls[1][0]).toBe('/api/vectordb/milvus/check');
  expect(screen.getByText('콘솔 PC · 로컬 저장소')).toBeTruthy();
  await user.click(screen.getByRole('button',{name:'저장'}));
  expect(send.mock.calls[2][1]?.method).toBe('PUT');
  expect(JSON.parse(String(send.mock.calls[2][1]?.body)).token).toBe('temporary');
  expect(screen.getByLabelText('인증 토큰')).toHaveProperty('value','');
  expect(screen.getByText('화면 저장값')).toBeTruthy();
  await user.click(screen.getByRole('button',{name:'서버 환경 설정으로 복원'}));
  expect(JSON.parse(String(send.mock.calls[3][1]?.body))).toEqual({use_env:true,revision:'2'});
});

it('벡터 관리부터 열고 미연결 문서를 청크 작업으로 보낸다', async()=>{
  const user=userEvent.setup();
  const navigate=vi.fn();
  const send=vi.fn(async(url:string)=>{
    const filter=new URL(url,'http://test').searchParams.get('state');
    return json({total:1,counts:{linked:1,unlinked:1},collections:[{state:'linked',documents:1,storage:'local',count:2}],documents:[
      {id:'a',seq:1,name:'문서.txt',state:filter || 'linked',chunk_count:2},
    ]});
  });
  vi.stubGlobal('fetch',send);
  render(<VectorDbWorkspace active onNavigate={navigate}/>);
  await screen.findByText('벡터 보기');
  await user.click(screen.getByRole('button',{name:/미연결/}));
  await user.click(await screen.findByRole('link',{name:'청크 작업'}));
  expect(navigate).toHaveBeenCalledWith({page:'chunks',doc:'a'});
  expect(send.mock.calls.every(([url])=>url.startsWith('/api/retrieval/inventory?'))).toBe(true);
});

it('컬렉션을 만들고 이름을 바꾸며 정확한 이름 확인 뒤에만 삭제한다',async()=>{
  const user=userEvent.setup();
  const calls:{method:string;body:Record<string,unknown>}[]=[];
  let name='';
  const sample={id:'987654321123456789',revision:'r1',managed:true,rows:11,documents:3,dims:4,model:'test',
    load:'LoadStateLoaded',metric:'COSINE',partitions:1,fields:[{name:'vector',type:'FLOAT_VECTOR',dim:4,primary_key:false}]};
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{
    expect(url).toBe('/api/vectordb/milvus/collections');
    if(!init?.method) return json({target:'t',configured:true,uri:'https://db.invalid',db:'default',
      checked:[{model:'test',dims:4}],collections:name?[{...sample,name}]:[]});
    const body=JSON.parse(String(init.body));
    calls.push({method:init.method,body});
    name=init.method==='POST'?body.name:init.method==='PATCH'?body.new_name:'';
    return json({name});
  }));
  render(<VectorDbWorkspace active view="collections" onNavigate={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'컬렉션 만들기'}));
  const dialog=()=>within(screen.getByRole('dialog'));
  await user.type(dialog().getByLabelText('컬렉션 이름'),'qc_docs');
  const create=dialog().getByRole('button',{name:'컬렉션 만들기'});
  expect(create).toHaveProperty('disabled',true);
  await user.click(dialog().getByRole('button',{name:'test · 4차원'}));
  await user.click(create);
  await screen.findByRole('heading',{name:'qc_docs'});
  expect(calls[0]).toEqual({method:'POST',body:{target:'t',name:'qc_docs',dims:4}});
  await user.click(screen.getByRole('button',{name:'이름 변경'}));
  const next=dialog().getByLabelText('새 이름');
  await user.clear(next);await user.type(next,'archive');
  await user.click(dialog().getByRole('button',{name:'이름 변경'}));
  await screen.findByRole('heading',{name:'archive'});
  expect(calls[1].body).toMatchObject({name:'qc_docs',id:sample.id,revision:'r1',new_name:'archive'});
  await user.click(screen.getByRole('button',{name:'삭제'}));
  expect(dialog().getByText(/연결 문서 3건/)).toBeTruthy();
  const confirm=dialog().getByLabelText('삭제할 컬렉션 이름을 입력하세요');
  const drop=dialog().getByRole('button',{name:'컬렉션 삭제'});
  await user.type(confirm,'ARCHIVE');
  expect(drop).toHaveProperty('disabled',true);
  expect(calls).toHaveLength(2);
  await user.clear(confirm);await user.type(confirm,'archive');
  await user.click(drop);
  await screen.findByText(/컬렉션을 삭제하고/);
  expect(calls[2]).toEqual({method:'DELETE',body:{target:'t',name:'archive',id:sample.id,revision:'r1',confirm:'archive'}});
});

it('Milvus가 없을 때는 연결 설정으로 안내하고 예시 컬렉션은 관리 대상에 넣지 않는다',async()=>{
  vi.stubGlobal('fetch',vi.fn(async()=>json({configured:false,collections:[]})));
  render(<VectorDbWorkspace active view="collections" onNavigate={vi.fn()}/>);
  expect((await screen.findByRole('link',{name:'벡터 DB 연결 설정'})).getAttribute('href')).toContain('view=milvus');
  expect(screen.queryByRole('button',{name:'컬렉션 만들기'})).toBeNull();
});
