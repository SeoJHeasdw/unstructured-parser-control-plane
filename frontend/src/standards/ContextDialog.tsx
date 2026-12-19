import { Fragment, useState } from 'react';
import { ChevronRight, Eye, FileText, Folder, FolderOpen, Search } from 'lucide-react';
import { Modal } from '../ui';
import DocumentReader from './DocumentReader';
import { mapRows } from './FolderMap';
import { configureWork } from './register';
import type { WorkView } from './register';
import { useSources } from './useSources';

export default function ContextDialog({view, close, saved}: {view: WorkView; close: () => void; saved: (next: WorkView) => void}) {
  const catalog = useSources(true);
  const [picked, setPicked] = useState(view.documents);
  const [prompt, setPrompt] = useState(view.prompt);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function save() {
    setBusy(true); setError('');
    try { saved(await configureWork(view.id, prompt, picked)); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  }
  return <Modal open size="lg" title="맥락 문서와 지시" onClose={() => { if (!busy) close(); }}
    subtitle="두 추천 모두 선택한 문서와 지시를 참고합니다. 원천과 연결된 문서는 처음에 선택됩니다."
    footer={<div className="std-dialog-foot">{(error || catalog.error) && <p className="std-error" role="alert">{error || catalog.error}</p>}
      <span className="std-spacer"/><span>문서 {picked.length} / 60개</span>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy} onClick={save}>저장</button></div>}>
    <ContextFields catalog={catalog} picked={picked} setPicked={setPicked} prompt={prompt} setPrompt={setPrompt}
      links={view.linked} setError={setError}/>
  </Modal>;
}

type ContextProps = {
  catalog:ReturnType<typeof useSources>; links:{id:number;rows:number;tokens?:string[]}[];
  picked:number[]; setPicked:(ids:number[])=>void; prompt:string; setPrompt:(text:string)=>void; setError:(text:string)=>void;
};

export function ContextFields({catalog,links,picked,setPicked,prompt,setPrompt,setError}:ContextProps) {
  const [query, setQuery] = useState('');
  const [only, setOnly] = useState(false);
  const [collapsed, setCollapsed] = useState<string[]>([]);
  const [reading, setReading] = useState<number>();
  const linked = new Map(links.map(doc => [doc.id, doc]));
  const files = catalog.sources.filter(s => (!only || picked.includes(s.id)) &&
    [s.domain,s.folder,s.title].join('/').toLowerCase().includes(query.trim().toLowerCase()));
  const paths = catalog.domains.flatMap(area => mapRows(area,files,catalog.folders).filter(r=>r.count)
    .map(row=>({...row,area,key:[area,row.path].filter(Boolean).join('/')})));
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
          placeholder="영역, 폴더, 파일 이름" onChange={e=>setQuery(e.target.value)}/></label>
        <label className="std-check"><input type="checkbox" checked={only} onChange={e=>setOnly(e.target.checked)}/>선택만 보기</label>
        <button className="text-button" onClick={()=>setCollapsed(collapsed.length ? [] : paths.map(r=>r.key))}>{collapsed.length ? '모두 펼치기' : '모두 접기'}</button>
        <button className="text-button" disabled={!picked.length} onClick={()=>toggle(picked,false)}>선택 해제</button>
      </div>
      <div className="context-tree" aria-label="업무 자료 폴더" role="group">
        {paths.map(({area,path,depth,key,name,note})=>{
          if (collapsed.some(k=>key.startsWith(k+'/'))) return null;
          const group=files.filter(s=>s.domain===area && (!path || s.folder===path || s.folder.startsWith(path+'/')));
          const count=group.filter(s=>picked.includes(s.id)).length;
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
              <label className="std-check"><input type="checkbox" checked={picked.includes(s.id)} onChange={e=>toggle([s.id],e.target.checked)}/>
                <FileText size={15}/>{s.title}</label>
              {linked.has(s.id) && <small title={linked.get(s.id)?.tokens?.join(', ')}>원천 {linked.get(s.id)?.rows}행 연결</small>}
              <button className="button-quiet" aria-label={s.title+' 미리보기'} onClick={()=>setReading(s.id)}><Eye size={15}/></button>
            </div>)}
          </Fragment>;
        })}
        {!files.length && <p className="std-blank">표시할 문서가 없습니다.</p>}
      </div>
      <label className="wide">AI에게 줄 지시
        <textarea rows={3} maxLength={2000} value={prompt} placeholder="예) 설비관리팀이 쓰는 표현을 우선하고, 인터뷰와 정의서가 다르면 정의서를 기준으로 검토해 주세요."
          onChange={e=>setPrompt(e.target.value)}/></label>
    </div>
    {reading && <DocumentReader target={{source:reading}} close={()=>setReading(undefined)}/>}
  </>;
}
