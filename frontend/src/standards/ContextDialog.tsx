import { Fragment, useEffect, useMemo, useState } from 'react';
import { ChevronRight, Eye, FileText, Folder, FolderOpen, Search } from 'lucide-react';
import { Modal, useConfirm } from '../ui';
import { SourceProgress } from './SourceProgress';
import DocumentReader from './DocumentReader';
import { mapRows } from './FolderMap';
import { configureWork } from './register';
import type { WorkView } from './register';
import { useSources } from './useSources';

export default function ContextDialog({view, close, saved}: {view: WorkView; close: () => void; saved: (next: WorkView) => void}) {
  const catalog = useSources(true);
  const [picked, setPicked] = useState(view.documents);
  const [dialog,ask]=useConfirm();
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function save() {
    const changed=picked.length!==view.documents.length || picked.some(id=>!view.documents.includes(id));
    const count=view.rows.filter(r=>r.proposal || r.recommendation_context).length;
    if(changed && count && !await ask({title:'업무 자료 변경',confirm:'변경 저장',
      body:count+'행에 이전 자료를 참고한 후보나 신청 용어가 있습니다. 저장한 용어는 유지됩니다. 새 자료 기준으로 후보를 다시 추천하세요.'}))return;
    setBusy(true); setError('');
    try { saved(await configureWork(view.id, view.prompt, picked, view.context)); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  }
  return <Modal open size="lg" title="추천에 참고할 업무 자료" onClose={() => { if (!busy) close(); }}
    subtitle="원천 이름과 일치하는 자료를 처음에 선택합니다. 모두 해제해도 단어·용어 사전은 계속 조회합니다."
    footer={<div className="std-dialog-foot">{(error || catalog.error) && <p className="std-error" role="alert">{error || catalog.error}</p>}
      <span className="std-spacer"/><span>문서 {picked.length} / 60개</span>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy} onClick={save}>저장</button></div>}>
    {dialog}
    <ContextFields catalog={catalog} picked={picked} setPicked={setPicked}
      links={view.linked} setError={setError}/>
  </Modal>;
}

/** 이보다 많으면 폴더를 접어 둔 채로 연다. 한꺼번에 그리면 느린 PC에서 창이 늦게 뜬다. */
const OPEN_LIMIT = 300;

type ContextProps = {
  catalog:ReturnType<typeof useSources>; links:{id:number;rows:number;tokens?:string[]}[];
  picked:number[]; setPicked:(ids:number[])=>void; setError:(text:string)=>void;
};

export function ContextFields({catalog,links,picked,setPicked,setError}:ContextProps) {
  const [query, setQuery] = useState('');
  const [only, setOnly] = useState(false);
  const [collapsed, setCollapsed] = useState<string[]>([]);
  const [reading, setReading] = useState<number>();
  const linked = new Map(links.map(doc => [doc.id, doc]));
  const chosen = useMemo(() => new Set(picked), [picked]);
  const shown = only ? chosen : undefined;
  const {files, paths} = useMemo(() => {
    const wanted = query.trim().toLowerCase();
    const files = catalog.sources.filter(s => (!shown || shown.has(s.id)) &&
      [s.domain,s.folder,s.title].join('/').toLowerCase().includes(wanted));
    const paths = Array.from(new Set(files.map(s=>s.domain))).flatMap(area => {
      const own = files.filter(s=>s.domain===area);
      return mapRows(area,own,catalog.folders).filter(r=>r.count).map(row=>({...row,area,key:[area,row.path].filter(Boolean).join('/'),
        group:own.filter(s=>!row.path || s.folder===row.path || s.folder.startsWith(row.path+'/'))}));
    });
    return {files, paths};
  }, [catalog.sources, catalog.folders, query, shown]);
  const many = catalog.sources.length > OPEN_LIMIT;
  useEffect(() => { if (many) setCollapsed(paths.map(r=>r.key)); }, [many]);
  function toggle(ids:number[], checked:boolean) {
    const next = checked ? [...new Set([...picked,...ids])] : picked.filter(id=>!ids.includes(id));
    if (next.length>60) { setError('한 번에 60개까지 선택할 수 있습니다. 하위 폴더나 파일을 골라 주세요.'); return; }
    setError('');
    setPicked(next);
  }
  return <>
    <div className="term-context">
      <div className="context-tools">
        <label className="search-box"><Search size={15}/><input type="search" aria-label="업무 자료 검색" value={query}
          placeholder="영역, 폴더, 파일 이름" onChange={e=>{setQuery(e.target.value);setCollapsed([]);}}/></label>
        <label className="std-check"><input type="checkbox" checked={only} onChange={e=>{setOnly(e.target.checked);setCollapsed([]);}}/>선택만 보기</label>
        <button className="text-button" onClick={()=>setCollapsed(collapsed.length ? [] : paths.map(r=>r.key))}>{collapsed.length ? '모두 펼치기' : '모두 접기'}</button>
        <button className="text-button" disabled={!picked.length} onClick={()=>toggle(picked,false)}>선택 해제</button>
      </div>
      <SourceProgress catalog={catalog} compact={!!files.length}/>
      <div className="context-tree" aria-label="업무 자료 폴더" role="group">
        {paths.map(({path,depth,key,name,note,group})=>{
          if (collapsed.some(k=>key.startsWith(k+'/'))) return null;
          const count=group.filter(s=>chosen.has(s.id)).length;
          const open=!collapsed.includes(key);
          return <Fragment key={key}>
            <div className="context-folder" style={{paddingLeft:8+depth*22}}>
              <button className="button-quiet" aria-expanded={open} aria-label={key+(open?' 접기':' 펼치기')}
                onClick={()=>setCollapsed(open?[...collapsed,key]:collapsed.filter(k=>k!==key))}><ChevronRight size={15}/></button>
              <label className="std-check"><input type="checkbox" aria-label={key+' 하위 문서 선택'} checked={count===group.length}
                ref={node=>{if(node) node.indeterminate=count>0 && count<group.length;}}
                onChange={e=>toggle(group.map(s=>s.id),e.target.checked)}/>
                {open?<FolderOpen size={16}/>:<Folder size={16}/>}<b>{name}</b> <small>{count} / {group.length}</small></label>
              {note && <small>{note}</small>}
            </div>
            {open && group.filter(s=>s.folder===path).map(s=><div className="context-file" key={s.id} style={{paddingLeft:58+depth*22}}>
              <label className="std-check"><input type="checkbox" checked={chosen.has(s.id)} onChange={e=>toggle([s.id],e.target.checked)}/>
                <FileText size={15}/>{s.title}</label>
              {(s.error || s.size===0) && <small className="std-code is-warn" title={s.error}>
                {s.error?'검색 미반영':'검색할 본문 없음'}</small>}
              {linked.has(s.id) && <small title={linked.get(s.id)?.tokens?.join(', ')}>원천 {linked.get(s.id)?.rows}행 연결</small>}
              <button className="button-quiet" aria-label={s.title+' 미리보기'} onClick={()=>setReading(s.id)}><Eye size={15}/></button>
            </div>)}
          </Fragment>;
        })}
        {!files.length && catalog.loaded && !catalog.sync && <p className="std-blank">표시할 문서가 없습니다.</p>}
      </div>
    </div>
    {reading && <DocumentReader target={{source:reading}} close={()=>setReading(undefined)}/>}
  </>;
}
