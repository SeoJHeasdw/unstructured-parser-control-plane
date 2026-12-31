import { useEffect, useState } from 'react';
import { ArrowUpRight, Boxes, Database, FileText, Layers3, RefreshCw, Search } from 'lucide-react';
import { getInventory, type Inventory, type InventoryRow, type VectorState } from '../api/retrieval';
import { errorText, fmtInt } from '../retrieval/shared';
import { LoadBar } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';

const labels = {
  linked:'벡터 연결', unlinked:'미연결', model:'모델 확인', milvus:'DB 확인', pending:'청킹 대기', failed:'청킹 실패', stale:'이전 성공본',
};
const states = Object.keys(labels) as VectorState[];
const PAGE = 50;

function action(row: InventoryRow): [string, WorkspaceRoute] {
  const doc = row.id;
  switch (row.state) {
    case 'linked': return ['벡터 보기', {page:'vectordb',doc}];
    case 'unlinked': return ['청크 작업', {page:'chunks',doc}];
    case 'model': return ['모델 설정', {page:'models', modelTab:'embed',doc}];
    case 'milvus': return ['DB 설정', {page:'milvus',doc}];
    case 'stale': return ['파싱 이력', {page:'live',doc,tab:'history'}];
    default: return ['청크 확인', {page:'live',doc,tab:'chunks'}];
  }
}

export default function VectorInventory({active,onNavigate}:{active:boolean; onNavigate:(route:WorkspaceRoute)=>void}) {
  const [data,setData] = useState<Inventory>();
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(true);
  const [filter,setFilter] = useState({state:'', q:'', offset:0});
  const {state,q,offset} = filter;
  useEffect(()=>{
    if (!active) return;
    const ctl = new AbortController();
    setError(''); setBusy(true);
    const timer = setTimeout(()=>{
      getInventory(ctl.signal,state,q,offset,PAGE).then(next=>{
        if (ctl.signal.aborted) return;
        if (offset && offset>=next.total) setFilter({...filter,offset:0});
        else setData(next);
      }).catch(e=>{if(!ctl.signal.aborted) setError(errorText(e));})
        .finally(()=>{if(!ctl.signal.aborted) setBusy(false);});
    },q ? 200 : 0);
    return ()=>{clearTimeout(timer); ctl.abort();};
  },[active,filter]);
  if (!active) return null;
  const total = data ? Object.values(data.counts).reduce((a,b)=>a+b,0) : 0;
  const linked = data?.counts.linked ?? 0;
  const ratio = total ? 100*linked/total : 0;
  const groups = data?.collections?.filter(g=>g.state==='linked') ?? [];
  const milvus = groups.filter(g=>g.storage==='milvus').reduce((n,g)=>n+g.documents,0);
  return <div className="vt-work">
    {data && <section className="vt-overview" aria-label="벡터 연결 현황">
      <div className="vt-coverage">
        <div className="vt-ring" aria-hidden="true">
          <svg viewBox="0 0 88 88"><circle cx="44" cy="44" r="37"/><circle cx="44" cy="44" r="37" pathLength="100" strokeDasharray={`${ratio} 100`}/></svg>
          <strong>{total ? Math.round(ratio)+'%' : '—'}</strong>
        </div>
        <div><h2>문서 연결률</h2><div className="vt-number"><b>{fmtInt(linked)}</b> / {fmtInt(total)}건</div>
          <small>파싱 성공 이력이 있는 문서 기준</small></div>
      </div>
      <div className="vt-meters">
        <div><span><Database size={16}/>Milvus</span><b>{fmtInt(milvus)}<small>건</small></b></div>
        <div><span><Layers3 size={16}/>로컬 저장</span><b>{fmtInt(linked-milvus)}<small>건</small></b></div>
        <div><span><Boxes size={16}/>연결 청크</span><b>{fmtInt(groups.reduce((n,g)=>n+g.count,0))}<small>개</small></b></div>
      </div>
      <div className="vt-location">
        <strong>Milvus 컬렉션</strong><p>저장할 공간을 만들고 모델별 차원을 확인합니다.</p>
        <WorkspaceLink to={{page:'vectordb',vectorTab:'collections'}} onNavigate={onNavigate}>컬렉션 관리 <ArrowUpRight size={15}/></WorkspaceLink>
      </div>
    </section>}
    <section className="vt-panel vt-inventory" aria-label="문서별 벡터 상태">
    <header className="vt-head">
      <h2>문서별 벡터 상태</h2>
      {data && <span className="vt-count">{fmtInt(data.total)}건</span>}
      <button className="button-quiet" disabled={busy} onClick={()=>setFilter({...filter})}><RefreshCw size={14}/>새로고침</button>
    </header>
    <p>저장 기록과 설정을 대조한 상태입니다. 모델 응답과 실제 적재분은 검색할 때 확인합니다.</p>
    <div className="vt-filters" role="group" aria-label="벡터 상태 필터">
      {['',...states].map(key=>{
        const count = key ? data?.counts[key as VectorState] : total;
        if (key && count===0 && key!==state && key!=='unlinked' && key!=='linked') return null;
        return <button key={key} aria-pressed={state===key} onClick={()=>setFilter({...filter,state:key,offset:0})}>
          {key ? labels[key as VectorState] : '전체'} <b className="ui-num">{count!=null ? fmtInt(count) : '—'}</b>
        </button>;
      })}
      <label><Search size={15}/><input type="search" aria-label="문서 이름 또는 D번호" placeholder="문서 이름 또는 D번호"
        maxLength={255} value={q} onChange={e=>setFilter({...filter,q:e.target.value,offset:0})}/></label>
    </div>
    {state==='unlinked' && <p>임베딩을 실행하지 않았거나 청크를 변경한 문서입니다. 청크 작업에서 적용한 내용을 확인한 뒤 임베딩하세요.</p>}
    {error && <p role="alert">{error}</p>}
    {busy ? <LoadBar label="문서별 상태를 확인하고 있습니다."/> : !error && data && <>
      <div className="vt-table"><table>
        <thead><tr>{['문서','상태','청크','저장 위치','임베딩 모델','연결 시각','작업'].map(label=><th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{data.documents.map(row=>{
          const [name,route] = action(row);
          return <tr key={row.id}>
            <td><WorkspaceLink to={{page:'live',doc:row.id,tab:'chunks'}} onNavigate={onNavigate}>
              <FileText size={15}/><small>D{row.seq}</small>{row.name}</WorkspaceLink></td>
            <td><span className={'ui-pill '+(row.state==='linked'?'is-ok':row.state==='failed'?'is-bad':'is-warn')}>{labels[row.state]}</span></td>
            <td className="ui-num">{row.chunk_count!=null ? fmtInt(row.chunk_count) : '—'}</td>
            <td>{row.storage==='milvus' ? <span className="vt-db"><Database size={13}/> {row.db} / {row.collection || '자동'}</span> : row.storage ? '콘솔 PC' : '—'}</td>
            <td>{row.model || '—'}</td>
            <td>{row.created_at ? new Date(row.created_at).toLocaleString('ko-KR',{dateStyle:'short',timeStyle:'short'}) : '—'}</td>
            <td><WorkspaceLink to={route} onNavigate={onNavigate}>{name} <ArrowUpRight size={13}/></WorkspaceLink></td>
          </tr>;
        })}</tbody>
      </table></div>
      {!data.documents.length && <div className="vt-empty">{total ? '조건에 맞는 문서가 없습니다.' :
        <>파싱한 문서가 없습니다. <WorkspaceLink to={{page:'live'}} onNavigate={onNavigate}>문서함 열기</WorkspaceLink></>}</div>}
      {data.total>0 && <footer className="vt-actions">
        <span>{fmtInt(offset+1)}–{fmtInt(offset+data.documents.length)} / {fmtInt(data.total)}건</span>
        <button className="button-secondary" disabled={!offset} onClick={()=>setFilter({...filter,offset:offset-PAGE})}>이전</button>
        <button className="button-secondary" disabled={offset+PAGE>=data.total} onClick={()=>setFilter({...filter,offset:offset+PAGE})}>다음</button>
      </footer>}
    </>}
  </section></div>;
}
