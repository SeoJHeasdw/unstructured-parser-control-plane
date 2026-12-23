import { useEffect, useState } from 'react';
import { BookPlus, Layers, Pencil, Plus, Trash2, WholeWord, X } from 'lucide-react';
import { LoadBar, Modal } from '../ui';
import { workspaceHref } from '../navigation';
import EntryEditor from './EntryEditor';
import type { Edit } from './EntryEditor';
import { getDictionary, getEntries, sourcePathText } from './api';
import type { Entry, Kind } from './api';
import { kinds } from './governance';
import type { Receipt } from './governance';

export type RecordRef = {kind:Kind; entry:Entry; version:string};
type Props = {record?:RecordRef; title?:string; reader?:boolean; token?:string};
type Draft = {kind:Kind;edit:Edit};
type Lookup = {mode:'edit'|'delete';query:string;title?:string};

function FindRecord({lookup,close,select}: {lookup:Lookup;close:()=>void;select:(draft:Draft)=>void}) {
  const [kind,setKind] = useState<Kind>('terms');
  const [query,setQuery] = useState(lookup.query);
  const [offset,setOffset] = useState(0);
  const [results,setResults] = useState<{items:Entry[];total:number;version:string}>();
  const [error,setError] = useState('');
  useEffect(() => {
    let live = true;
    setResults(undefined);setError('');
    const timer = setTimeout(async () => {
      try {
        const state = await getDictionary();
        const version = state[kind]?.fingerprint;
        const page = version ? await getEntries(kind,query,offset,20) : {matched:0,entries:[]};
        if (live) setResults({version:version || '',items:page.entries,total:page.matched});
      } catch(e) {if(live) setError((e as Error).message);}
    },160);
    return () => {live=false;clearTimeout(timer);};
  },[kind,query,offset]);
  return <Modal open title={(lookup.mode === 'edit' ? '수정' : '삭제')+'할 항목 선택'} onClose={close}
    subtitle="같은 이름의 용어는 ID와 원천을 확인하세요. 선택 후 요청서에서 검토할 수 있습니다.">
    <div className="gov-record-find">
      <div className="gov-bar">{(['terms','words','domains'] as Kind[]).map(k => <button className="button-secondary" key={k} aria-pressed={kind === k}
        onClick={() => {setKind(k);setOffset(0);}}>{kinds[k]}</button>)}
        <input className="gov-hint" aria-label="승인 사전 검색" placeholder="이름, 규격, 원천 컬럼 검색" type="search" maxLength={200} value={query}
          onChange={e => {setQuery(e.target.value);setOffset(0);}}/>
      </div>
      {error ? <p className="std-error" role="alert">{error}</p> : !results ? <LoadBar label="사전을 찾는 중…"/> :
        !results.total ? <p className="std-none">해당 항목이 없습니다. 검색어나 사전 종류를 바꿔 보세요.</p> : <>
          {results.items.map(entry => <button className="gov-record-option" key={entry.line} onClick={() => select({kind,
            edit:{mode:lookup.mode,base:results.version,entry,label:lookup.title ? ('근거 자료 · '+lookup.title).slice(0,120) : ''}})}>
            <b>{entry.name}{entry.domain && ' · '+entry.domain}</b>
            <span>{[entry.id,entry.abbr,...(entry.sources || []).map(sourcePathText)].filter(Boolean).join(' · ')}</span>
            {entry.description && <small>{entry.description}</small>}
          </button>)}
          {results.total>20 && <div className="std-more"><button className="button-quiet" disabled={!offset} onClick={() => setOffset(offset-20)}>이전</button>
            {offset+1}–{offset+results.items.length} / {results.total}
            <button className="button-quiet" disabled={offset+20 >= results.total} onClick={() => setOffset(offset+20)}>다음</button></div>}
        </>}
    </div>
  </Modal>;
}

export default function RecordActions({record,title,reader,token}:Props) {
  const [draft,setDraft] = useState<Draft>();
  const [lookup,setLookup] = useState<Lookup>();
  const [receipt,setReceipt] = useState<Receipt>();
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [origin,setOrigin] = useState('');
  const [selection,setSelection] = useState('');
  useEffect(() => {
    if (!reader || draft || lookup) return;
    function readSelection() {
      const sel = window.getSelection();
      const pane = sel?.anchorNode?.parentElement?.closest('.gov-preview');
      const text = pane && sel?.focusNode && pane.contains(sel.focusNode) ? sel.toString().trim() : '';
      setOrigin(text && pane ? pane.getAttribute('data-title') || '' : '');
      setSelection(text.length <= 200 ? text : '');
    }
    document.addEventListener('selectionchange',readSelection);
    return () => document.removeEventListener('selectionchange',readSelection);
  },[reader,draft,lookup]);

  async function add(kind:Kind) {
    setError('');setBusy(true);
    try {
      const state = await getDictionary();
      const domain = kind === 'domains' && /^(\S+)\s+(\S+)$/.exec(selection);
      const seed = selection ? domain ? {name:domain[1],domain:domain[2]} : {name:selection} : undefined;
      setDraft({kind,edit:{mode:'add',base:state[kind]?.fingerprint ?? null,seed,label:title ? ('근거 자료 · '+(origin || title)).slice(0,120) : ''}});
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  const actions = {terms:BookPlus,words:WholeWord,domains:Layers};
  return <div className="gov-records">
    <span>{selection ? '선택한 글로 신청' : record && !reader ? kinds[record.kind]+' 관리' : '사전 신청'}</span>
    {selection && <strong title={selection}>{selection}</strong>}
    {((record && !reader ? [record.kind] : ['terms','words','domains']) as Kind[]).map(kind => {
      const Glyph = record && !reader ? Plus : actions[kind];
      return <button key={kind} disabled={busy} onMouseDown={e => {if (reader) e.preventDefault();}} onClick={() => add(kind)}
        aria-label={kinds[kind]+' 등록 신청'} title={kinds[kind]+' 등록 신청'}><Glyph size={15}/>{record && !reader ? '등록' : kinds[kind]+' 등록'}</button>;
    })}
    {reader && record && <strong title={record.entry.sources?.map(s => [s.system,s.table,s.column].join('.')).join(', ')}>{record.entry.name} · {record.entry.id || record.entry.domain}</strong>}
    {(['edit','delete'] as const).map(mode =>
      <button key={mode} title={(record?.entry.name || '사전 항목')+(mode === 'edit' ? ' 수정 요청' : ' 삭제 요청')}
        className={mode === 'delete' ? 'is-danger' : ''} onMouseDown={e => {if (reader) e.preventDefault();}} onClick={() => {
          if (record) setDraft({kind:record.kind,edit:{mode,entry:record.entry,base:record.version,label:title ? ('근거 자료 · '+(origin || title)).slice(0,120) : ''}});
          else setLookup({mode,query:selection || token?.slice(0,200) || '',title:origin || title});
        }}>{mode === 'edit' ? <><Pencil size={14}/>수정 요청</> : <><Trash2 size={14}/>삭제 요청</>}</button>)}
    {lookup && <FindRecord lookup={lookup} close={() => setLookup(undefined)} select={next => {setLookup(undefined);setDraft(next);}}/>}
    {reader && !record && !selection && !receipt && <small>본문에서 선택한 글을 이름으로 가져옵니다.</small>}
    {draft && <EntryEditor kind={draft.kind} edit={draft.edit} close={() => setDraft(undefined)}
      done={result => {setReceipt(result);setDraft(undefined);setSelection('');}}/>}
    {error && <span role="alert">{error}</span>}
    {receipt && <span role="status">요청 #{receipt.batch} 접수
      <a href={workspaceHref({page:'candidates',batch:receipt.batch})} target="_blank" rel="noreferrer">승인 관리 열기</a>
      <button aria-label="접수 안내 닫기" onClick={() => setReceipt(undefined)}><X size={14}/></button></span>}
  </div>;
}
