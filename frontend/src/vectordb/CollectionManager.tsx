import { useEffect, useState } from 'react';
import { ArrowRight, ArrowUpRight, Boxes, Check, ChevronRight, CircleAlert, Database, Fingerprint, KeyRound, Layers3, LockKeyhole, Pencil, Plus, RefreshCw, Search, Trash2 } from 'lucide-react';
import { changeCollection, getMilvusCatalog, type MilvusCatalog, type MilvusCollection } from '../api/vectordb';
import type { WorkspaceRoute } from '../navigation';
import { WorkspaceLink } from '../WorkspaceLink';
import { LoadBar, Modal } from '../ui';
import { errorText, fmtInt } from '../retrieval/shared';
import { loadLabel } from './ui';
import './collectionManager.css';

type Edit = {kind:'create'} | {kind:'rename'|'drop'; item:MilvusCollection};
type Props = {onNavigate:(route:WorkspaceRoute)=>void; doc?:string};
const labels = {create:'컬렉션 만들기',rename:'이름 변경',drop:'컬렉션 삭제'};
const count = (n:number|null) => n==null ? '—' : fmtInt(n);

function Editor({edit,catalog,close,applied}:{edit:Edit; catalog:MilvusCatalog; close:()=>void; applied:(name:string|null)=>void}) {
  const item = edit.kind==='create' ? null : edit.item;
  const dropping = edit.kind==='drop';
  const [name,setName] = useState(edit.kind==='rename' ? edit.item.name : '');
  const [dimension,setDimension] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const invalid = !/^[A-Za-z_][A-Za-z0-9_]{0,254}$/.test(name) || /^docops_/i.test(name);
  const duplicate = catalog.collections.some(c=>c.name===name);
  const validSize = /^\d+$/.test(dimension) && Number(dimension)>=2 && Number(dimension)<=32768;
  const disabled = dropping ? name!==item?.name : invalid || duplicate || (!item && !validSize);
  function updateName(next:string) {setName(next); setError('');}
  async function submit() {
    if (busy || disabled) return;
    setBusy(true); setError('');
    const target = catalog.target;
    try {
      const result = item ? await changeCollection(dropping?'DELETE':'PATCH',{
        target, name:item.name, id:item.id, revision:item.revision, ...(dropping?{confirm:name}:{new_name:name}),
      }) : await changeCollection('POST',{target,name,dims:Number(dimension)});
      applied(result.name);
    } catch (e) {setError(errorText(e));setBusy(false);}
  }
  return <Modal open title={labels[edit.kind]} subtitle={catalog.uri+' / '+catalog.db} onClose={()=>{if(!busy)close();}}
    footer={<><button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className={dropping?'button-primary mc-danger':'button-primary'} disabled={busy || disabled} onClick={()=>void submit()}>
        {busy?'처리 중…':labels[edit.kind]}</button></>}>
    <div className="mc-editor">
      {item && <div className="mc-origin"><Database size={17}/><strong>{item.name}</strong>
        <span>{count(item.rows)}행 · 연결 문서 {fmtInt(item.documents)}건</span></div>}
      {dropping && <div className="mc-warning"><CircleAlert size={18}/><div><strong>저장된 벡터와 본문을 모두 삭제합니다.</strong>
        <p>이 컬렉션을 쓰는 다른 서비스에도 영향을 줍니다. 연결된 문서는 의미 검색에서 빠집니다. 콘솔의 원본·청크와 로컬 캐시는 남습니다. 삭제한 컬렉션은 되돌릴 수 없습니다.</p></div></div>}
      <label>{dropping?'삭제할 컬렉션 이름을 입력하세요':item?'새 이름':'컬렉션 이름'}
        <input value={name} maxLength={255} spellCheck={false} autoComplete="off" disabled={busy} onChange={e=>updateName(e.target.value)}/>
      </label>
      {!dropping && <small className={name && (invalid || duplicate && name!==item?.name)?'mc-invalid':''}>
        {duplicate && name!==item?.name ? '이미 사용하는 이름입니다.' : '영문 또는 밑줄로 시작해 영문·숫자·밑줄을 사용하세요. docops_는 자동 컬렉션용입니다.'}</small>}
      {!item && <>
        <label>벡터 차원<input type="text" inputMode="numeric" value={dimension} disabled={busy} maxLength={5}
          placeholder="임베딩 모델의 출력 차원" onChange={e=>{setDimension(e.target.value);setError('');}}/></label>
        {catalog.checked.length>0 && <div className="mc-presets"><span>연결 확인에서 측정한 값</span>
          {catalog.checked.map(c=><button key={c.model} className="button-secondary" disabled={busy} onClick={()=>setDimension(String(c.dims))}>
            {c.model} · {fmtInt(c.dims)}차원</button>)}</div>}
        <small className={dimension && !validSize ? 'mc-invalid':''}>2~32,768 사이의 정수로 입력하세요. 생성 후에는 차원을 바꿀 수 없습니다.</small>
        <div className="mc-preview"><Layers3 size={19}/><div><b>문서 청크용 스키마</b><p>FloatVector · COSINE · AUTOINDEX</p>
          <p>청크 작업에서 처음 적재할 때 사용한 모델과 게이트웨이로 고정됩니다.</p></div></div>
      </>}
      {edit.kind==='rename' && <p>변경 후에도 이 콘솔의 문서 연결은 유지됩니다. 다른 서비스에서 사용하는 이름은 별도로 변경하세요.</p>}
      {error && <p role="alert">{error}</p>}
    </div>
  </Modal>;
}

function Details({item,edit,onNavigate,doc}:Props & {item:MilvusCollection; edit:(action:Edit)=>void}) {
  return <section className="mc-detail" aria-label="선택한 컬렉션">
    <header>
      <div className="mc-symbol"><Boxes size={23}/></div>
      <div><h3>{item.name}</h3><small>{item.managed?'이 콘솔에서 생성':'읽기 전용'} · {loadLabel(item.load)}</small></div>
      {item.managed && <div className="mc-actions">
        <button className="button-secondary" onClick={()=>edit({kind:'rename',item})}><Pencil size={14}/>이름 변경</button>
        <button className="button-quiet mc-remove" disabled={item.rows===null} onClick={()=>edit({kind:'drop',item})}><Trash2 size={15}/>삭제</button>
      </div>}
    </header>
    {item.error && <p className="mc-inline-error" role="alert">{item.error}</p>}
    <dl className="mc-metrics">
      <div><dt>Milvus 행 수</dt><dd>{count(item.rows)}</dd></div>
      <div><dt>벡터 차원</dt><dd>{count(item.dims)}</dd></div>
      <div><dt>거리 지표</dt><dd>{item.metric || '—'}</dd></div>
      <div><dt>파티션</dt><dd>{count(item.partitions)}</dd></div>
    </dl>
    {item.managed ? <div className="mc-binding"><Fingerprint size={20}/><div><strong>{item.model || '모델 미지정'}</strong>
      <p>{item.model ? `이 콘솔의 연결 문서 ${fmtInt(item.documents)}건` : '청크 작업에서 임베딩할 때 이 컬렉션을 선택하세요.'}</p></div>
      <WorkspaceLink to={{page:'chunks',doc}} onNavigate={onNavigate}>청크 작업 <ArrowUpRight size={14}/></WorkspaceLink>
    </div> : <div className="mc-binding is-read"><LockKeyhole size={17}/>자동 생성된 컬렉션과 다른 곳에서 만든 컬렉션은 조회만 가능합니다.</div>}
    <div className="mc-fields-title"><h4>필드 구성</h4>{item.id && <code>ID {item.id}</code>}</div>
    <div className="mc-table"><table><thead><tr><th>필드</th><th>자료형</th><th>크기</th></tr></thead>
      <tbody>{item.fields.map(field=><tr key={field.name}>
        <td>{field.name} {field.primary_key && <KeyRound size={13} aria-label="기본 키"/>}</td>
        <td><code>{field.type}</code></td><td>{field.dim ? count(field.dim)+'차원' : field.max_length ? count(field.max_length)+' B' : '—'}</td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}

export default function CollectionManager({onNavigate,doc}:Props) {
  const [catalog,setCatalog] = useState<MilvusCatalog>();
  const [selected,setSelected] = useState('');
  const [query,setQuery] = useState('');
  const [edit,setEdit] = useState<Edit>();
  const [refresh,setRefresh] = useState(0);
  const [error,setError] = useState('');
  const [message,setMessage] = useState('');
  useEffect(()=>{
    const ctl = new AbortController();
    setCatalog(undefined); setError('');
    getMilvusCatalog(ctl.signal).then(data=>{
      if (!ctl.signal.aborted) setCatalog(data);
    }).catch(e=>{if(!ctl.signal.aborted)setError(errorText(e));});
    return ()=>ctl.abort();
  },[refresh]);
  const all = catalog?.collections ?? [];
  const items = all.filter(c=>c.name.toLowerCase().includes(query.trim().toLowerCase()));
  const current = items.find(c=>c.name===selected) ?? items.find(c=>c.managed) ?? items[0];
  function applied(name:string|null) {
    setMessage(name ? `${name} 컬렉션${edit?.kind==='create'?'을 만들었습니다.':'으로 이름을 변경했습니다.'}` : '컬렉션을 삭제하고 검색 연결을 해제했습니다.');
    setSelected(name || '');setQuery('');setEdit(undefined);setRefresh(n=>n+1);
  }
  return <div className="mc-root">
    <header className="mc-head">
      <div className="mc-symbol"><Database size={23}/></div>
      <div><h2>{catalog?.configured ? catalog.db : 'Milvus 컬렉션'}</h2>
        <small>{catalog?.configured ? catalog.uri : '설정에서 지정한 Milvus 데이터베이스를 사용합니다.'}</small></div>
      <div className="mc-actions">
        {doc && <WorkspaceLink to={{page:'chunks',doc}} onNavigate={onNavigate}>청크 작업으로 돌아가기</WorkspaceLink>}
        <button className="button-secondary" disabled={!catalog && !error} onClick={()=>{setMessage('');setRefresh(n=>n+1);}}><RefreshCw size={14}/>새로고침</button>
        {catalog?.configured && <button className="button-primary" onClick={()=>setEdit({kind:'create'})}><Plus size={16}/>컬렉션 만들기</button>}
      </div>
    </header>
    {message && <div role="status" className="mc-feedback"><Check size={17}/>{message}</div>}
    {error ? <p role="alert" className="mc-inline-error">{error}</p> : !catalog ? <LoadBar label="Milvus 컬렉션을 조회하고 있습니다."/> :
      !catalog.configured ? <div className="mc-empty"><Database size={32}/><h3>Milvus를 연결해 주세요</h3>
        <p>서버와 데이터베이스를 저장하면 이곳에서 컬렉션을 만들고 관리할 수 있습니다.</p>
        <WorkspaceLink to={{page:'milvus',doc}} onNavigate={onNavigate}>벡터 DB 연결 설정 <ArrowRight size={15}/></WorkspaceLink></div> :
      <div className="mc-body">
        <aside><h3>컬렉션 <b>{fmtInt(all.length)}</b></h3>
          <label><Search size={15}/><input type="search" placeholder="이름으로 찾기" aria-label="컬렉션 찾기" value={query} onChange={e=>setQuery(e.target.value)}/></label>
          <div className="mc-list">
            {items.map(c=><button key={c.name} aria-pressed={current===c} onClick={()=>setSelected(c.name)}>
              <span>{c.managed?<Boxes size={15}/>:<LockKeyhole size={14}/>}<b>{c.name}</b><ChevronRight size={14}/></span>
              <small>{count(c.dims)}차원 · {count(c.rows)}행</small>
            </button>)}
            {!items.length && <p>{all.length?'일치하는 이름이 없습니다.':'등록된 컬렉션이 없습니다.'}</p>}
          </div>
        </aside>
        {current ? <Details item={current} edit={setEdit} onNavigate={onNavigate} doc={doc}/> :
          <div className="mc-empty"><Boxes size={36}/><h3>{all.length?'다른 이름으로 찾아보세요':'첫 컬렉션을 만들어 보세요'}</h3>
            {!all.length && <p>이름과 벡터 차원을 정하면 문서 청크용 필드와 인덱스가 함께 만들어집니다.</p>}
          </div>}
      </div>}
    {edit && catalog && <Editor edit={edit} catalog={catalog} close={()=>setEdit(undefined)} applied={applied}/>}
  </div>;
}
