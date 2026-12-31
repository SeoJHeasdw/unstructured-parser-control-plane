import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Database, RefreshCw, Search } from 'lucide-react';
import { getDocumentChunks } from '../api/live';
import { managedCollections, searchCollection, type ManagedCollection, type VectorDocument, type VectorMatch } from '../api/retrieval';
import { errorText, fmtInt } from '../retrieval/shared';
import { SourceLink } from '../SourceLink';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import './managedVectors.css';

type Props = {requested?:string; onNavigate?:(route:WorkspaceRoute)=>void};
const locationLabel = (item:ManagedCollection) => item.storage==='local'?'콘솔 PC':`Milvus · ${item.db}`;

export default function ManagedVectors({requested,onNavigate}:Props) {
  const [groups,setGroups] = useState<ManagedCollection[]>();
  const [selected,setSelected] = useState('');
  const [refresh,setRefresh] = useState(0);
  const [error,setError] = useState('');
  useEffect(()=>{
    const ctl=new AbortController();
    setGroups(undefined);setError('');
    void managedCollections(ctl.signal).then(items=>{
      if (ctl.signal.aborted) return;
      setGroups(items);
      const linked=items.find(g=>g.documents.some(d=>d.id===requested));
      if (requested && !linked) {
        setError('이 문서의 벡터 연결이 바뀌었습니다. 벡터 관리에서 상태를 확인하세요.');
        setSelected('');
        return;
      }
      setSelected(current=>linked?.id ?? items.find(g=>g.id===current)?.id ?? items[0]?.id ?? '');
    }).catch(e=>{if(!ctl.signal.aborted) setError(errorText(e));});
    return ()=>ctl.abort();
  },[requested,refresh]);
  const group = groups?.find(g=>g.id===selected);
  return <section className="mv-root" aria-label="임베딩한 문서">
    <header className="mv-head">
      <Database size={17}/><strong>저장한 벡터</strong>
      {group && <select className="ui-select" aria-label="벡터 컬렉션" value={selected} onChange={e=>setSelected(e.target.value)}>
        {groups!.map(g=><option key={g.id} value={g.id}>{locationLabel(g)}{g.storage==='milvus' && ' / '+g.collection} · {g.model} · {fmtInt(g.dims)}차원 · 문서 {fmtInt(g.documents.length)}개</option>)}
      </select>}
      <button className="button-quiet" onClick={()=>setRefresh(v=>v+1)}><RefreshCw size={14}/>목록 새로고침</button>
    </header>
    {error ? <p role="alert">{error}</p> : !groups ? <p role="status">저장된 벡터를 불러오는 중입니다.</p> :
      group ? <Collection key={group.id} group={group} requested={requested} onNavigate={onNavigate}/> :
      <div className="mv-empty"><strong>아직 임베딩한 문서가 없습니다.</strong>
        <p>청크 작업에서 문서를 선택하고 ‘임베딩’을 실행하세요. Milvus 연결이 없어도 콘솔 PC에 저장할 수 있습니다.</p>
        {onNavigate && <WorkspaceLink to={{page:'chunks',doc:requested}} onNavigate={onNavigate}>청크 작업 열기 <ArrowUpRight size={14}/></WorkspaceLink>}
      </div>}
  </section>;
}

function Collection({group,requested,onNavigate}:Props & {group:ManagedCollection}) {
  const [docId,setDocId]=useState(group.documents.find(d=>d.id===requested)?.id ?? '');
  const [question,setQuestion]=useState('');
  const [matches,setMatches]=useState<VectorMatch[]>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [filter,setFilter]=useState('');
  const request=useRef<AbortController | null>(null);
  const current=group.documents.find(d=>d.id===docId);
  const filtered=group.documents.filter(d=>d.name.toLowerCase().includes(filter.trim().toLowerCase()));
  useEffect(()=>()=>request.current?.abort(),[]);
  const reset=()=>{
    request.current?.abort();setBusy(false);setMatches(undefined);setError('');
  };
  const choose=(id:string)=>{reset();setDocId(id);};
  const search=async()=>{
    if (!question.trim() || busy) return;
    reset();
    const ctl=new AbortController();
    request.current=ctl;setBusy(true);
    try {
      const result=await searchCollection(group.id,current?.id,question.trim(),ctl.signal);
      if(!ctl.signal.aborted) setMatches(result);
    } catch(e) {
      if(!ctl.signal.aborted) setError(errorText(e));
    } finally {
      if(!ctl.signal.aborted) setBusy(false);
    }
  };
  return <>
    <div className="mv-search">
      <form onSubmit={e=>{e.preventDefault();void search();}}>
        <label><Search size={16}/><input aria-label="의미 검색" value={question} placeholder="질문을 입력해 관련 청크를 찾으세요"
          onChange={e=>{reset();setQuestion(e.target.value);}} maxLength={2000}/></label>
        <button className="button-primary" disabled={!question.trim() || busy}>{busy?'검색 중…':'의미 검색'}</button>
      </form>
      <small>{current?.name ?? '컬렉션 전체'} · 질문을 {group.model} 모델로 보내 유사도 상위 5개를 찾습니다.</small>
    </div>
    <div className="mv-panels">
      <div className="mv-docs">
        <input type="search" aria-label="임베딩한 파일 찾기" placeholder="파일 이름으로 찾기" value={filter} onChange={e=>setFilter(e.target.value)}/>
        <button aria-pressed={!current} onClick={()=>choose('')}>컬렉션 전체 <small>{fmtInt(group.count)}개 청크</small></button>
        {filtered.map(d=><button key={d.id} aria-pressed={docId===d.id} onClick={()=>choose(d.id)}>
          <span>{d.name}</span> <small>{fmtInt(d.chunk_count)}개 청크</small></button>)}
        {!filtered.length && <p>해당하는 파일이 없습니다.</p>}
      </div>
      <div className="mv-reader">
        <header><strong>{matches ? `검색 결과 ${matches.length}개` : current?.name ?? '컬렉션 정보'}</strong>
          {matches && <button className="button-quiet" onClick={reset}>결과 닫기</button>}</header>
        {error && <p role="alert">{error}</p>}
        {matches ? matches.length ? matches.map((m,i)=><details key={m.doc_id+'-'+m.index} open={i===0}>
          <summary>{i+1}. {m.name} · 청크 {m.index+1} <b>유사도 {m.score.toFixed(3)}</b></summary>
          <p>{m.text}</p>
          <div className="vt-match">
            {m.run_id && onNavigate && <SourceLink doc={m.doc_id} format={m.format} seq={m.seq} edited={m.edited} onNavigate={onNavigate}
              focus={{run:m.run_id,line:m.line,page:m.regions[0]?.page,sheet:m.regions[0]?.sheet}}/>}
            <button className="button-quiet" onClick={()=>choose(m.doc_id)}>문서 청크 보기</button>
          </div>
        </details>) : <p>일치하는 청크가 없습니다.</p> :
          current ? <SavedChunks key={current.id} doc={current} group={group} onNavigate={onNavigate}/> :
          <div className="mv-intro">
            <strong>{fmtInt(group.documents.length)}개 문서 · {fmtInt(group.count)}개 청크</strong>
            <p>왼쪽에서 문서를 고르면 저장한 청크를 읽고 해당 문서만 검색할 수 있습니다.</p>
            <small>{locationLabel(group)} · {group.collection} · {fmtInt(group.dims)}차원</small>
          </div>}
      </div>
    </div>
  </>;
}

function SavedChunks({doc,group,onNavigate}:{doc:VectorDocument; group:ManagedCollection} & Props) {
  const [texts,setTexts]=useState<string[]>();
  const [error,setError]=useState('');
  const [limit,setLimit]=useState(30);
  useEffect(()=>{
    const ctl=new AbortController();
    void getDocumentChunks(doc.id,ctl.signal).then(data=>{
      if(ctl.signal.aborted) return;
      if(data.is_stale || data.revision!==doc.revision || data.run_id!==doc.run_id || !data.embedding ||
        data.embedding.created_at!==doc.created_at || data.embedding.model!==group.model)
        throw new Error('문서가 바뀌었습니다. 목록을 새로고침하세요.');
      setTexts(data.chunks.map(c=>c.text));
    }).catch(e=>{if(!ctl.signal.aborted) setError(errorText(e));});
    return ()=>ctl.abort();
  },[doc,group]);
  if(error) return <p role="alert">{error}</p>;
  if(!texts) return <p role="status">청크를 읽는 중입니다.</p>;
  return <>
    <div className="mv-about"><small>{locationLabel(group)} · {fmtInt(texts.length)}개 청크 · {group.collection}</small>
      {onNavigate && <WorkspaceLink to={{page:'chunks',doc:doc.id}} onNavigate={onNavigate}>청크 작업 <ArrowUpRight size={14}/></WorkspaceLink>}
    </div>
    {texts.slice(0,limit).map((text,i)=><details key={i} open={i===0}>
      <summary>청크 {i+1} <span>{text.slice(0,80)}</span></summary><p>{text}</p>
    </details>)}
    {texts.length>limit && <button className="button-secondary" onClick={()=>setLimit(n=>n+30)}>청크 더 보기</button>}
  </>;
}
