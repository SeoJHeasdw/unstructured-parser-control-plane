import { useEffect, useRef, useState } from 'react';
import { AlertCircle, ArrowRight, Check, ChevronDown, FileUp, FolderOpen, LoaderCircle, RefreshCw, Search, Upload, X } from 'lucide-react';
import { displaySize, FileGlyph, statusNote } from '../LiveDocumentView';
import { getLiveDocument, listDocumentPage, processLiveDocument, uploadLiveDocument, type DocPage, type LiveDoc } from '../api/live';
import { errorText, fmtInt } from './shared';

type Props = {
  active: boolean; current?: string; onPick: (file: LiveDoc) => void;
  canPick?: (id?: string) => boolean; onClose?: () => void;
};

export function ChunkFiles({active,current,onPick,canPick,onClose}: Props) {
  const [page,setPage] = useState<DocPage>();
  const [query,setQuery] = useState('');
  const [cursor,setCursor] = useState<string>();
  const [refresh,setRefresh] = useState(0);
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState('');
  const [dragging,setDragging] = useState(false);
  const [pending,setPending] = useState<File|LiveDoc>();
  const [busy,setBusy] = useState('');
  const [problem,setProblem] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const choice = useRef<HTMLDivElement>(null);
  const activeRef = useRef(active);
  useEffect(()=>{
    activeRef.current = active;
    return ()=>{activeRef.current=false;};
  },[active]);
  useEffect(()=>{
    if (!active || pending) return;
    const ctl = new AbortController();
    setLoading(true);
    setError('');
    const timer = window.setTimeout(()=>{
      void listDocumentPage({q:query,limit:12,cursor},ctl.signal).then(next=>{
        if (ctl.signal.aborted) return;
        setPage(prev=>{
          if (!cursor || !prev) return next;
          const docs=new Map([...prev.documents,...next.documents].map(d=>[d.id,d]));
          return {...next,documents:[...docs.values()]};
        });
      }).catch(e=>{if (!ctl.signal.aborted) setError(errorText(e));})
        .finally(()=>{if (!ctl.signal.aborted) setLoading(false);});
    },query && !cursor ? 180 : 0);
    return ()=>{ ctl.abort(); window.clearTimeout(timer); };
  },[active,query,cursor,refresh,pending]);
  useEffect(()=>{
    if (pending && active) choice.current?.scrollIntoView?.({block:'nearest'});
  },[pending,active]);
  const select = (file?:File|LiveDoc) => {
    if (busy) return;
    setProblem('');
    setCursor(undefined);
    if (file && 'id' in file && file.status==='completed') {
      if (canPick?.(file.id)!==false) onPick(file);
    } else setPending(file);
  };
  const start = async () => {
    if (!pending || busy || canPick?.('id' in pending ? pending.id : undefined)===false) return;
    setProblem('');
    try {
      setBusy('문서함에 저장 중');
      let doc = 'id' in pending ? pending : await uploadLiveDocument(pending);
      setPending(doc);
      setBusy('문서에서 글과 표를 읽고 있습니다');
      doc=await processLiveDocument(doc.id);
      const ctl=new AbortController();
      while (doc.status==='processing') {
        await new Promise(resolve=>window.setTimeout(resolve,1000));
        if (!activeRef.current) return;
        doc=await getLiveDocument(doc.id,ctl.signal);
      }
      if (doc.status!=='completed') throw new Error(statusNote(doc) || '문서함에서 처리 상태를 확인하세요.');
      if (activeRef.current) onPick(doc);
    } catch (e) {setProblem(errorText(e));}
    finally {setBusy(''); if (!activeRef.current) setPending(undefined);}
  };
  const uploaded = pending && 'id' in pending;
  const ready = pending && (!uploaded || pending.status!=='unsupported');
  return <section className="cw-choose" aria-label="파일 선택">
    {pending ? <div className="cw-confirm" ref={choice}>
      <FileGlyph format={uploaded ? pending.format : pending.name.split('.').pop() || ''}/>
      <div><b>{pending.name}</b>
        {busy ? <p role="status">{busy}…</p> : <>
          <p>{!uploaded ? '선택한 파일을 문서함에 저장하고 글과 표를 읽습니다.' : ready ? '문서함에 있는 파일에서 글과 표를 읽습니다.' : '이 형식은 현재 지원하지 않습니다.'}
          {ready && ' 설정에 따라 문자 인식 모델을 사용할 수 있습니다.'}</p>
          {problem && <p className="cw-alert" role="alert">{problem}</p>}</>}
      </div>
      <div className="cw-actions">
        <button className="button-quiet" disabled={!!busy} onClick={()=>select()}>다시 선택</button>
        {ready && <button className="button-primary" disabled={!!busy} onClick={()=>void start()}>{busy ? <LoaderCircle className="ui-spin" size={17}/> : <ArrowRight size={16}/>}파일 읽고 나누기</button>}
      </div>
    </div> : <>
      <div className={'cw-drop'+(dragging?' is-drag':'')}
        onDragOver={e=>{if(e.dataTransfer.types.includes('Files')) {e.preventDefault();setDragging(true);}}}
        onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node|null))setDragging(false);}}
        onDrop={e=>{e.preventDefault();setDragging(false);if(e.dataTransfer.files.length!==1)setProblem('한 번에 파일 하나를 선택해 주세요.');else select(e.dataTransfer.files[0]);}}>
        <span className="cw-drop-icon"><FileUp size={25}/></span>
        <div><h2>새 파일 열기</h2><p>PDF, 워드, 엑셀 등 파일 하나를 여기에 끌어 놓으세요.</p></div>
        <input type="file" ref={input} aria-label="컴퓨터에서 파일 선택" hidden onChange={e=>{select(e.target.files?.[0]);e.target.value='';}}/>
        <button className="button-primary" onClick={()=>input.current?.click()}><Upload size={17}/>내 컴퓨터에서 선택</button>
      </div>
      {problem && <p className="cw-alert" role="alert">{problem}</p>}
      <div className="cw-inbox">
        <div className="cw-inbox-head">
          <h2><FolderOpen size={19}/>문서함에서 선택{page && <small>{fmtInt(page.total)}개</small>}</h2>
          <div className="cw-search"><Search size={16}/><input type="search" aria-label="문서함 파일 검색" placeholder="파일 이름 또는 문서 번호 검색" maxLength={200} value={query}
            onChange={e=>{setCursor(undefined);setQuery(e.target.value);}}/></div>
          <button className="button-quiet cw-icon" aria-label="목록 새로고침" onClick={()=>{setCursor(undefined);setRefresh(v=>v+1);}}><RefreshCw size={16}/></button>
          {onClose && <button className="button-quiet" onClick={onClose}><X size={15}/>닫기</button>}
        </div>
        {error ? <p className="cw-alert" role="alert"><AlertCircle size={16}/>{error}</p> :
          <div aria-busy={loading}>
            {(!loading || cursor) && page?.documents.map(doc=><button className="cw-doc" data-format={doc.format.toUpperCase()} key={doc.id} onClick={()=>select(doc)}
              disabled={doc.status==='processing'} aria-current={current===doc.id || undefined}>
              <FileGlyph format={doc.format}/>
              <span className="cw-doc-title"><b>{doc.name}</b><small>{doc.seq ? 'D'+doc.seq+' · ' : ''}{doc.format.toUpperCase()} · {displaySize(doc.size_bytes)}</small></span>
              <span className="cw-doc-date">{doc.updated_at.slice(0,10)}</span>
              <span className="cw-doc-action">{doc.id===current ? <><Check size={15}/>선택됨</> :
                doc.status==='processing' ? '읽는 중' : doc.status==='unsupported' ? '지원하지 않는 형식' :
                  <>{doc.status==='completed' ? doc.chunks?.state==='ready' ? '청크 '+fmtInt(doc.chunks.count)+'개 보기' : '열기' : doc.status==='failed' ? '다시 읽기' : '읽고 나누기'}<ArrowRight size={16}/></>}</span>
            </button>)}
            {loading ? <p role="status">파일을 찾고 있습니다…</p> : !page?.documents.length ? <p>{query ? '일치하는 파일이 없습니다.' : '아직 문서함이 비어 있습니다. 위에서 파일을 선택하세요.'}</p> :
              page.next_cursor && <button className="cw-more" onClick={()=>setCursor(page.next_cursor!)}>파일 더 보기<ChevronDown size={16}/></button>}
          </div>}
      </div>
    </>}
  </section>;
}
