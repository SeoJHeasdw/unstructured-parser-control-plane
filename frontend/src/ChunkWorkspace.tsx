import { useEffect, useState } from 'react';
import { AlertCircle, ArrowUpRight, ChevronDown, FolderOpen } from 'lucide-react';
import { getConfig, type Preset, type ChunkTransfer, type RetrievalConfig } from './api/retrieval';
import { getLiveDocument, type LiveDoc } from './api/live';
import { FileGlyph, displaySize } from './LiveDocumentView';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import { errorText } from './retrieval/shared';
import { ChunkDesk } from './retrieval/ChunkDesk';
import { ChunkFiles } from './retrieval/ChunkFiles';
import './retrieval.css';
import './chunkWorkspace.css';

type Props = {
  onCompare:(doc:string,preset:Preset | Preset[])=>void;
  active: boolean; requested?: string; onDocument: (id?: string) => void; onNavigate: (to: WorkspaceRoute) => void;
  transfer: ChunkTransfer | null; onConsumed: () => void;
};

export default function ChunkWorkspace({ active, requested, onDocument, onNavigate, onCompare, transfer, onConsumed }: Props) {
  const [chosen,setChosen] = useState<LiveDoc>();
  const [config,setConfig] = useState<RetrievalConfig>();
  const [load,setLoad] = useState(0);
  const [error,setError] = useState('');
  const [picker,setPicker] = useState(false);
  const [dirty,setDirty] = useState(false);
  const [locked,setLocked] = useState(false);
  const canPick = (id?:string) => !dirty || id===chosen?.id || window.confirm('아직 적용하지 않은 변경 사항이 있습니다. 변경 사항을 버리고 파일을 바꿀까요?');
  const pick = (doc:LiveDoc) => {
    setPicker(false);setError('');
    if (doc.id!==chosen?.id) setDirty(false);
    setChosen(doc);
    onNavigate({page:'chunks',doc:doc.id});
  };
  const id = requested ?? chosen?.id;
  useEffect(()=>{
    if (active && !requested) setPicker(true);
  },[active,requested]);
  useEffect(()=>{
    if (!active || !id) return;
    if (!canPick(id)) {onConsumed();onNavigate({page:'chunks',doc:chosen?.id});return;}
    const ctl = new AbortController();
    setError('');
    void Promise.all([getLiveDocument(id,ctl.signal),getConfig()]).then(([doc,conf])=>{
      if (ctl.signal.aborted) return;
      if (doc.id!==chosen?.id) setDirty(false);
      setChosen(doc);setConfig(conf);
      if (requested) setPicker(false);
    }).catch(e=>{if (!ctl.signal.aborted) setError(errorText(e));});
    return ()=>ctl.abort();
  },[active,requested,id,load]);
  useEffect(()=>{ if(active && chosen) onDocument(chosen.id); },[active,chosen,onDocument]);
  useEffect(()=>{
    if (!dirty) return;
    const warn = (event:BeforeUnloadEvent) => {event.preventDefault();event.returnValue='';};
    window.addEventListener('beforeunload',warn);
    return ()=>window.removeEventListener('beforeunload',warn);
  },[dirty]);

  const choosing = picker || (!chosen && (!requested || !!error));
  return <div className="cw-root">
    {error && <div className="cw-alert" role="alert"><AlertCircle size={16}/>{error}
      <button onClick={()=>setLoad(n=>n+1)}>다시 시도</button></div>}
    {chosen && <header className="cw-source">
      <FileGlyph format={chosen.format}/>
      <div className="cw-doc-title"><b>{chosen.name}</b>
        <small>{chosen.seq ? 'D'+chosen.seq+' · ' : ''}{chosen.format.toUpperCase()} · {displaySize(chosen.size_bytes)}
          <WorkspaceLink className="cw-link" to={{page:'live',doc:chosen.id}} onNavigate={onNavigate}>문서 상세<ArrowUpRight size={13}/></WorkspaceLink>
        </small>
      </div>
      <button className="button-secondary" disabled={locked} aria-expanded={choosing} onClick={()=>setPicker(!choosing)}>
        <FolderOpen size={17}/>다른 파일 선택<ChevronDown size={15}/>
      </button>
    </header>}
    {choosing && <ChunkFiles active={active} current={chosen?.id} onPick={pick} canPick={canPick} onClose={chosen ? ()=>setPicker(false) : undefined}/>}
    {!choosing && !error && (!chosen || !config) && <p role="status" className="workspace-empty">파일을 열고 있습니다…</p>}
    {chosen && config && <div className="cw-work" hidden={choosing}>
      <ChunkDesk key={chosen.id} active={active && !choosing} doc={{...chosen,is_stale:chosen.status!=='completed'}} config={config}
        transfer={transfer} onConsumed={onConsumed} onCompare={onCompare} onDirty={setDirty} onLock={setLocked} onNavigate={onNavigate} reload={load}/>
    </div>}
  </div>;
}
