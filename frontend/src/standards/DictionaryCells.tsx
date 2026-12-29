import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { RotateCcw, Send } from 'lucide-react';
import { Modal, useConfirm } from '../ui';
import CellEditor, { measure } from './CellEditor';
import type { CellBox } from './CellEditor';
import { json, rememberName, rememberedName, send, sourcePathText } from './api';
import type { Entry, Kind } from './api';
import { kinds } from './governance';
import type { Receipt } from './governance';

export type DictionaryColumn = {key:keyof Entry; label:string; code?:boolean; derived?:string; tip?:string};
type Pending = {entry:Entry; values:Record<string,string>};
type Draft = {base:string; rows:Record<number,Pending>};
export function cell(entry:Entry,key:keyof Entry) {
  if (key === 'sources') return entry.sources?.map(sourcePathText).join(', ') || '';
  const value = entry[key];
  return Array.isArray(value) ? value.join(', ') : String(value ?? '');
}

export function useCellEdits(kind:Kind,version?:string) {
  const [drafts,setDrafts] = useState<Partial<Record<Kind,Draft>>>({});
  const draft=drafts[kind];
  const stale=!!draft && draft.base!==version;
  const pending=Object.values(draft?.rows ?? {});
  const dirty=Object.keys(drafts).length>0;
  useEffect(()=>{
    if (!dirty) return;
    function warn(event:BeforeUnloadEvent) { event.preventDefault();event.returnValue=true; }
    window.addEventListener('beforeunload',warn);
    return ()=>window.removeEventListener('beforeunload',warn);
  },[dirty]);
  function clear() {
    setDrafts(prev=>{const next={...prev};delete next[kind];return next;});
  }
  function update(entry:Entry,key:keyof Entry,text:string,base:string) {
    const value=(key==='abbr'||key==='classifier') ? text.trim().toUpperCase() : text.trim();
    setDrafts(prev=>{
      const next={...prev}, rows={...prev[kind]?.rows};
      const row=rows[entry.line], original=row?.entry ?? entry;
      const values={...row?.values};
      if (value===cell(original,key)) delete values[key];
      else values[key]=value;
      if (Object.keys(values).length) rows[entry.line]={entry:original,values};
      else delete rows[entry.line];
      if (Object.keys(rows).length) next[kind]={base:prev[kind]?.base ?? base,rows};
      else delete next[kind];
      return next;
    });
  }
  return {draft,stale,version,update,pending,clear,counts:(k:Kind)=>Object.keys(drafts[k]?.rows ?? {}).length};
}
type Edits=ReturnType<typeof useCellEdits>;

export function DictionaryCell({entry,column,children,edits}:{entry:Entry; column:DictionaryColumn;children:ReactNode; edits?:Edits}) {
  const key=column.key;
  const version=edits?.version;
  const editable=!!version && !edits?.stale && key!=='id' && !column.derived && entry.deleted!=='Y';
  const current=edits?.stale ? undefined : edits?.draft?.rows[entry.line]?.values[key];
  const [input,setInput]=useState<{value:string;base:string;box?:CellBox}>();
  const ref=useRef<HTMLTableCellElement>(null);
  const done=useRef(false);
  function begin(){
    if (!editable || !version || input) return;
    done.current=false;
    setInput({value:current ?? cell(entry,key),base:version,box:measure(ref.current)});
  }
  function finish(cancel=false){
    if (!input || done.current) return;
    done.current=true;
    if (!cancel) edits?.update(entry,key,input.value,input.base);
    setInput(undefined);
  }
  const label=entry.line+'행 '+column.label;
  return <td ref={ref} data-code={column.code || undefined} data-column={key} style={input?.box} tabIndex={editable?0:undefined} aria-label={editable?label:undefined}
    data-tip={column.derived}
    className={[column.derived?'dict-derived':'',(key==='description'?'std-desc':''),editable?'dict-writable':'',current!==undefined?'dict-modified':'',input?'dict-editing':''].join(' ')}
    title={editable ? current!==undefined ? '승인본 · '+(cell(entry,key)||'빈칸') : '두 번 클릭 또는 F2로 수정' : undefined}
    onDoubleClick={begin} onKeyDown={event=>{
      if (!editable || input || event.target!==event.currentTarget) return;
      if (event.key==='F2' || event.key==='Enter') {event.preventDefault();begin();}
      const dir=['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].indexOf(event.key);
      if (dir<0) return;
      const target=event.currentTarget;
      const row=target.parentElement as HTMLTableRowElement;
      const adjacent=dir<2 ? row.cells[target.cellIndex+(dir?1:-1)] :
        row.closest('table')?.rows[row.rowIndex+(dir===3?1:-1)]?.cells[target.cellIndex];
      if (adjacent?.tabIndex===0) {event.preventDefault();adjacent.focus();}
    }}>
    {input ? <CellEditor label={label+' 편집'} multiline={key==='sources'||key==='description'} value={input.value} saveText="확정"
      hint={current===undefined ? undefined : '승인본 · '+(cell(entry,key)||'빈칸')} change={value=>setInput({...input,value})}
      blur={()=>finish()} save={()=>{finish();ref.current?.focus();}} cancel={()=>{finish(true);ref.current?.focus();}} onKeyDown={event=>{
        event.stopPropagation();
        if (event.nativeEvent.isComposing || event.keyCode===229) return;
        const tab=event.key==='Tab';
        if (!tab && !(event.key==='Enter'&&!event.shiftKey)) return;
        event.preventDefault();
        finish();
        const td=ref.current;
        if (tab && td) {
          const cells=Array.from(td.closest('table')?.querySelectorAll<HTMLElement>('.dict-writable') ?? []);
          (cells[cells.indexOf(td)+(event.shiftKey?-1:1)] ?? td).focus();
        } else td?.focus();
      }}/> : current!==undefined ? current || <span>비우기</span> : children}
  </td>;
}

function payload(rows:Pending[]) {
  return rows.map(({entry,values})=>({line:entry.line,values}));
}

export function EditBar({kind,columns,edits,done,active}:{kind:Kind;columns:DictionaryColumn[];edits:Edits;done:(r:Receipt)=>void;active:boolean}) {
  const {pending,draft,stale,clear,update}=edits;
  const [open,setOpen]=useState(false), [busy,setBusy]=useState(false);
  const [confirmDialog,ask]=useConfirm();
  const [by,setBy]=useState(rememberedName), [reason,setReason]=useState(''), [error,setError]=useState('');
  const [conflict,setConflict]=useState(''), [notice,setNotice]=useState('');
  useEffect(()=>{
    setConflict(''); setNotice(''); setError('');
    if (!draft || kind==='domains' || stale) return;
    const body={base:draft.base,edits:payload(Object.values(draft.rows))};
    let live=true;
    const timer=window.setTimeout(()=>{
      send<{conflict:string;notice?:string}>('/api/standards/dictionary/'+kind+'/check',json('POST',body))
        .then(res=>{if(live){setConflict(res.conflict ?? '');setNotice(res.notice ?? '');}},()=>{});
    },280);
    return ()=>{live=false;window.clearTimeout(timer);};
  },[draft,kind,stale]);
  if (!draft) return null;
  const invalid=pending.find(({values})=>values.name==='' || (kind==='domains'&&values.domain==='') ||
    (values.classifier && !['Y','N'].includes(values.classifier)));
  const warning=stale?'다른 사람이 사전을 변경했습니다. 수정 내역을 확인하고 최신 승인본에서 다시 편집하세요.' :
    invalid ? invalid.entry.line+'행의 필수 이름·규격 또는 분류어 여부(Y/N)를 확인하세요.' : conflict;
  const cells=pending.flatMap(({entry,values})=>columns.filter(c=>c.key in values).map(c=>({entry,column:c,value:values[c.key]})));
  async function submit(){
    if (!draft || busy || warning || !by.trim()) return;
    setBusy(true);setError('');
    try {
      const result=await send<Receipt>('/api/standards/dictionary/'+kind+'/proposals',json('POST',{
        mode:'cells',base:draft.base,saved_by:by.trim(),label:reason.trim(),
        edits:payload(pending),
      }));
      rememberName(by);setOpen(false);clear();done(result);
    } catch(e){setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <>
    <div className="dict-edit-bar">
      <b>{pending.length}행 · {cells.length}셀 수정 중</b>
      {warning && <span role="alert">{warning}</span>}
      <span className="std-spacer"/>
      <button className="text-button" onClick={async()=>{if(await ask({title:'수정한 셀 모두 되돌리기',confirm:cells.length+'셀 되돌리기',danger:true,
        body:'이 사전에서 아직 신청하지 않은 수정 '+pending.length+'행 · '+cells.length+'셀을 승인본 값으로 되돌립니다. 되돌린 뒤에는 다시 입력해야 합니다.'}))clear();}}>
        <RotateCcw size={14}/>모두 되돌리기</button>
      <button className="button-primary" onClick={()=>setOpen(true)}><Send size={14}/>{stale?'수정 내역 보기':'수정 신청 올리기'}</button>
    </div>
    {confirmDialog}
    {active && open && <Modal open size="lg" title={kinds[kind]+' 수정 신청'} onClose={()=>{if(!busy)setOpen(false);}}
      subtitle={'승인 후 사전에 반영됩니다. '+pending.length+'행 · '+cells.length+'셀'}
      footer={<div className="std-dialog-foot">
        <button className="button-quiet" disabled={busy} onClick={()=>setOpen(false)}>계속 편집</button>
        <button className="button-primary" disabled={!!warning || !by.trim() || busy} onClick={submit}>{pending.length}건 수정 신청</button>
      </div>}>
      <div className="std-table-wrap dict-diff"><table className="std-table"><thead><tr>
        <th>항목</th><th>수정한 열</th><th>승인본</th><th>수정안</th><th>취소</th></tr></thead>
        <tbody>{cells.map(({entry,column,value})=><tr key={entry.line+column.key}>
          <td>{entry.name}<small>{entry.line}행</small></td><td>{column.label}</td>
          <td>{cell(entry,column.key)||'—'}</td><td>{value||'비우기'}</td>
          <td><button className="text-button" disabled={busy} aria-label={entry.line+'행 '+column.label+' 되돌리기'}
            onClick={()=>update(entry,column.key,cell(entry,column.key),draft.base)}><RotateCcw size={15}/></button></td>
        </tr>)}</tbody></table></div>
      {notice && <p className="std-note" role="status">{notice}</p>}
      <div className="gov-form">
        <label>요청자<input value={by} maxLength={40} onChange={e=>setBy(e.target.value)}/></label>
        <label>신청 사유<input value={reason} maxLength={120} onChange={e=>setReason(e.target.value)}/></label>
      </div>
      {(warning || error) && <p role="alert" className="std-error">{warning||error}</p>}
    </Modal>}
  </>;
}
