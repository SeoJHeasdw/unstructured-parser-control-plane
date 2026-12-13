import { useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Check, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, ChevronsDownUp, ChevronsUpDown, FileText, GitMerge, LayoutGrid, List, Pencil, Plus, Scissors, Search, Sparkles, Table2, Trash2 } from 'lucide-react';
import { ListBox } from '../ui';
import { SourceLink } from '../SourceLink';
import { MarkdownView } from '../MarkdownView';
import { headingOf, inlineText, splitRow } from '../markdown';
import type { WorkspaceRoute } from '../navigation';
import type { LiveDoc, StoredChunk } from '../api/live';
import type { Chunk } from '../api/retrieval';
import { fmtInt } from './shared';

export type DraftRow = { refs: number[]; source: StoredChunk | Chunk; text: string; edited?: boolean };
export const rowsOf = (chunks: (StoredChunk | Chunk)[]): DraftRow[] => chunks.map((source, index) => ({ refs: [index], source, text: source.text }));
export const changedRow = (row:DraftRow,text:string): DraftRow => ({ ...row, text, edited:true });

type Props = {
  doc:Pick<LiveDoc, 'id' | 'seq' | 'format'>; stale:boolean; run:string; rows:DraftRow[]; selected:number; readOnly:boolean;
  onNavigate:(to:WorkspaceRoute)=>void; onSelect:(n:number)=>void; onSuggest:(index:number)=>void;
  replace:(index:number,remove:number,next:DraftRow[],offset?:number,typing?:boolean)=>void;
  actions:ReactNode; view:'split'|'flow';
};

const PAGE = 24;
const INDEX_SIZE = 40;
const firstPage = { start:0, end:PAGE };
function pageContaining(range:typeof firstPage, index:number, last=index) {
  if (index>=range.start && index<range.end) return {start:range.start,end:Math.max(range.end,last+1)};
  const start = Math.floor(index/PAGE)*PAGE;
  return {start,end:Math.max(start+PAGE,last+1)};
}

function excerpt(text:string) {
  const lines = text.slice(0,1200).split('\n').map(s=>s.trim()).filter(Boolean);
  const headings = lines.map(headingOf).filter(Boolean);
  const content = lines.filter(s=>!headingOf(s) && !/^\|?[\s|:-]+\|$/.test(s));
  const format = (s:string) => inlineText(s.startsWith('|') ? splitRow(s).filter(Boolean).join('  ·  ') : s);
  const title = headings[0]?.text || content[0]?.replace(/^(?:>\s*|[-*]\s+)/,'') || '';
  return {title:format(title) || '새 청크'};
}

function SearchExcerpt({text,search}:{text:string;search:string}) {
  const at = text.toLowerCase().indexOf(search);
  if (at<0) return null;
  const end=at+search.length;
  const clean = (value:string)=>value.replace(/[|#*_]+/g,' ').replace(/\s+/g,' ');
  return <span className="cw-blurb">{at>20 && '…'}{clean(text.slice(Math.max(0,at-20),at))}
    <mark>{text.slice(at,end)}</mark>{clean(text.slice(end,end+80))}{text.length>end+80 && '…'}</span>;
}

const charCount = (row:DraftRow) => !row.edited && row.source.chars!=null ? row.source.chars : Array.from(row.text).length;
const touched = (row:DraftRow) => row.edited || row.source.flags.includes('edited');

function locationOf({source}:DraftRow) {
  const region=source.regions?.[0];
  return {
    page: (region && 'page' in region ? region.page : source.page) ?? undefined,
    sheet: region && 'sheet' in region ? region.sheet : undefined,
    line: 'line' in source ? source.line : undefined,
  };
}

function PieceMeta({row}:{row:DraftRow}) {
  const {page,sheet}=locationOf(row);
  const {kind,qc_total}=row.source;
  return <span className="cw-piece-meta">
    {kind==='table' ? <Table2 size={13}/> : <FileText size={13}/>}
    {kind==='table' ? '표' : kind==='mixed' ? '본문과 표' : '본문'}
    {(sheet || page) && <span>{sheet || page+'쪽'}</span>}
    {touched(row) && <em>수정됨</em>}
    {!!qc_total && <em>확인 필요</em>}
  </span>;
}

function PieceLabel({row,index,search,expanded}:{row:DraftRow;index:number;search:string;expanded?:boolean}) {
  const {title}=excerpt(row.text);
  return <>
    <span className={'cw-no'+(touched(row)?' is-edited':row.source.qc_total?' needs-review':'')}
      data-tip={touched(row)?'수정됨':row.source.qc_total?'확인 필요':undefined}>
      {String(index+1).padStart(2,'0')}
    </span>
    <span className="cw-excerpt">
      {search ? <SearchExcerpt text={row.text} search={search}/> : !expanded && <b data-tip={title} data-tip-overflow>{title}</b>}
      <PieceMeta row={row}/>
    </span>
    <span className="cw-size">{fmtInt(charCount(row))}자</span>
  </>;
}

function ChunkIndex({rows,selected,visible,search,choose,count,searchField,empty}:{
  rows:DraftRow[]; selected:number; visible:number[]; search:string; choose:(index:number)=>void;
  count:ReactNode; searchField:ReactNode; empty:ReactNode;
}) {
  const [grid,setGrid] = useState(()=>rows.length>8);
  const position = visible.indexOf(selected);
  const pageStart = Math.max(0, Math.floor(position / INDEX_SIZE) * INDEX_SIZE);
  const indices = visible.slice(pageStart,pageStart+INDEX_SIZE);
  const tiles = grid && !search;
  const lengths = tiles ? [] : indices.map(i=>charCount(rows[i]));
  const rail = useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const entries=rail.current?.querySelector<HTMLElement>('.cw-entries');
    if (!entries || typeof ResizeObserver==='undefined') return;
    const observer=new ResizeObserver(()=>{
      const active=entries.querySelector<HTMLElement>('[aria-selected=true]');
      if (!active || !entries.clientHeight) return;
      const rect=entries.getBoundingClientRect(), item=active.getBoundingClientRect();
      if (item.top<rect.top) entries.scrollTop+=item.top-rect.top;
      else if (item.bottom>rect.bottom) entries.scrollTop+=item.bottom-rect.bottom;
    });
    observer.observe(entries);
    return ()=>observer.disconnect();
  },[tiles,!!visible.length]);
  const longest = Math.max(1,...lengths);
  return <div className="cw-index" ref={rail}>
    <div className="cw-reader-head">{count}{searchField}
      {!search && <button className="plain-icon" aria-label={tiles?'목록으로 보기':'격자로 보기'} data-tip={tiles?'목록으로 보기':'격자로 보기'}
        onClick={()=>setGrid(!grid)}>{tiles ? <List size={17}/> : <LayoutGrid size={16}/>}</button>}
    </div>
    {!tiles && indices.length>3 && <div className="cw-map" role="group" aria-label="청크별 글자 수">
      {indices.map((index,i)=><button key={index} tabIndex={-1} onClick={()=>choose(index)}
        aria-label={`청크 ${index+1}로 이동`} aria-pressed={selected===index}
        data-tip={`${index+1}번 · ${fmtInt(lengths[i])}자 · ${excerpt(rows[index].text).title.slice(0,50)}`}>
        <span style={{height:Math.max(10,100*lengths[i]/longest)+'%'}}/>
      </button>)}
    </div>}
    <ListBox label="청크 목록" className={'cw-entries'+(tiles?' cw-tiles':'')} columns={tiles?2:1} items={indices} value={position<0?null:String(selected)}
      getKey={String} onChange={i=>choose(Number(i))} empty={empty}
      render={index=><PieceLabel row={rows[index]} index={index} search={search}/>}/>
    {visible.length>INDEX_SIZE && <div className="cw-paging">
      <button className="button-quiet" disabled={!pageStart} onClick={()=>choose(visible[pageStart-INDEX_SIZE])}><ChevronLeft size={14}/>이전</button>
      <span>{pageStart+1}–{pageStart+indices.length} / {fmtInt(visible.length)}</span>
      <button className="button-quiet" disabled={pageStart+INDEX_SIZE>=visible.length} onClick={()=>choose(visible[pageStart+INDEX_SIZE])}>다음<ChevronRight size={14}/></button>
    </div>}
  </div>;
}

export function ChunkEditor({doc,stale,run,rows,selected,readOnly,onNavigate,onSelect,onSuggest,replace,actions,view}:Props) {
  const [filter,setFilter] = useState('');
  const [range,setRange] = useState(firstPage);
  const previous = useRef(rows);
  const [open,setOpen] = useState(()=>new Set([selected]));
  const [editing,setEditing] = useState<number>();
  const [hint,setHint] = useState('');
  const input = useRef<HTMLTextAreaElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const search = filter.trim().toLowerCase();
  const splitView = view==='split';
  const visible = useMemo(()=>rows.map((_,i)=>i).filter(i=>!search || rows[i].text.toLowerCase().includes(search)),[rows,search]);
  const position = visible.indexOf(selected);
  const choose = (index:number) => {
    setEditing(undefined);
    setHint('');
    onSelect(index);
  };
  const find = (value:string) => {
    const term=value.trim().toLowerCase();
    setEditing(undefined);
    setFilter(value);
    setRange(!term ? pageContaining(firstPage,selected) : firstPage);
    if (term && !rows[selected].text.toLowerCase().includes(term)) {
      const first=rows.findIndex(row=>row.text.toLowerCase().includes(term));
      if (first>=0) choose(first);
    }
  };
  useEffect(()=>{
    if (!splitView) {
      const i=visible.indexOf(selected);
      if (i>=0) setRange(prev=>pageContaining(prev,i));
      setOpen(prev=>new Set(prev).add(selected));
    }
  },[view]);
  const showing = visible.slice(range.start,range.end);
  const expanded = showing.length>0 && showing.every(i=>open.has(i));
  const reveal = (idx:number) => {
    setFilter('');setRange(prev=>pageContaining(prev,idx));
    setOpen(prev=>new Set(prev).add(idx));
    requestAnimationFrame(()=>{
      const node = list.current?.querySelector<HTMLElement>('[data-piece="'+idx+'"]');
      if (!node || node.closest('[hidden]')) return;
      const {top,bottom} = node.getBoundingClientRect();
      if (top<100 || bottom>window.innerHeight-70) node.scrollIntoView?.({block:'start'});
    });
  };
  useEffect(()=>{
    const before = previous.current;
    previous.current=rows;
    if (before.length===rows.length) return;
    const added = rows.length>before.length;
    const inserted = added && rows[selected]?.text==='';
    const split = added && !inserted && rows[selected]?.edited && rows[selected+1]?.edited
      && rows[selected].source===rows[selected+1].source;
    const start = inserted ? Math.max(0,selected-1) : selected;
    const end = split ? selected+1 : selected;
    setHint('');
    setOpen(prev=>{
      const kept = new Set([...prev].map(i=>before[i]));
      const next = new Set<number>([start,selected,end]);
      rows.forEach((row,i)=>{if (kept.has(row)) next.add(i);});
      return next;
    });
    setRange(prev=>pageContaining(prev,start,end));
    setFilter('');
    setEditing(inserted ? selected : undefined);
    if (!inserted) reveal(selected);
  },[rows,selected]);
  useEffect(()=>{
    if (editing===undefined) return;
    input.current?.focus({preventScroll:true});
    input.current?.scrollIntoView?.({block:'nearest'});
  },[editing]);
  const toggle = (idx:number) => {
    const next = new Set(open);
    if (next.has(idx)) {
      next.delete(idx);
      if (idx===editing) setEditing(undefined);
    } else {
      next.add(idx);
      requestAnimationFrame(()=>{
        const el = list.current?.querySelector<HTMLElement>('[data-piece="'+idx+'"]');
        if (el && el.getBoundingClientRect().bottom>window.innerHeight-75) el.scrollIntoView?.({block:'start'});
      });
    }
    setOpen(next);
  };
  const startEdit = (idx:number) => {
    setHint('');onSelect(idx);setEditing(idx);reveal(idx);
  };
  const split = (idx:number) => {
    const row = rows[idx];
    const pos = input.current?.selectionStart ?? 0;
    const left = row.text.slice(0,pos).trimEnd(), right = row.text.slice(pos).trimStart();
    if (!left || !right) {setHint('글자 사이에 커서를 놓은 다음 다시 눌러 주세요.');input.current?.focus();return;}
    replace(idx,1,[changedRow(row,left),changedRow(row,right)]);
    setHint('');
  };
  const combine = (idx:number) => {
    const row=rows[idx], next=rows[idx+1];
    if (!next) return;
    const overlap=row.source.end-next.source.start;
    const repeats=overlap>0 && !touched(row) && !touched(next)
      && Array.from(row.text).slice(-overlap).join('')===Array.from(next.text).slice(0,overlap).join('');
    const joined=repeats ? row.text+Array.from(next.text).slice(overlap).join('') : row.text.trimEnd()+'\n\n'+next.text.trimStart();
    replace(idx,2,[{...changedRow(row,joined),refs:[...new Set([...row.refs,...next.refs])]}]);
  };
  const detail = (index:number) => {
    const row=rows[index], source=row.source;
    const {page,sheet,line}=locationOf(row);
    const edit=editing===index;
    return <div className="cw-piece-body">
        <div className="cw-scroll" key={index}>
            {edit ? <>
              <p className="cw-guide">내용을 직접 고치거나, 나누고 싶은 위치를 클릭한 뒤 ‘여기서 나누기’를 누르세요.</p>
              <textarea ref={input} value={row.text} aria-label="청크 본문" spellCheck={false} readOnly={readOnly}
                placeholder="새 청크에 들어갈 내용을 입력하세요." onChange={e=>{setHint('');replace(index,1,[changedRow(row,e.target.value)],0,true);}}/>
              {hint && <p className="cw-alert" role="status">{hint}</p>}
            </> : row.text.trim() ? <MarkdownView markdown={row.text}/> : <p className="cw-guide">내용을 입력하거나 이 청크를 제외하세요.</p>}
            {!!source.qc_total && <p className="cw-alert">확인할 내용 {source.qc_total}개 · {source.qc?.[0]?.message}</p>}
            {touched(row) && <small>원문 위치와 확인할 내용은 편집 전 청크를 기준으로 표시합니다.</small>}
        </div>
        <div className="cw-piece-actions">
              {edit ? <>
                <button className="button-primary" onClick={()=>{setHint('');setEditing(undefined);}}><Check size={15}/>편집 마치기</button>
                <button disabled={readOnly} onClick={()=>split(index)}><Scissors size={15}/>여기서 나누기</button>
                <button disabled={readOnly || !rows[index+1]} onClick={()=>combine(index)}><GitMerge size={15}/>다음 청크와 합치기</button>
                <button disabled={readOnly} onClick={()=>replace(index,1,[row,changedRow(row,'')],1)}><Plus size={15}/>다음에 추가</button>
                <button className="cw-remove" disabled={readOnly || rows.length===1} onClick={()=>replace(index,1,[])}><Trash2 size={15}/>제외</button>
              </> : <>
                <button disabled={readOnly} className="cw-edit" onClick={()=>startEdit(index)}><Pencil size={15}/>청크 편집</button>
                <button disabled={readOnly || !row.text.trim()} className="cw-assist" onClick={()=>{setEditing(undefined);onSuggest(index);}}><Sparkles size={15}/>LLM 분할 제안</button>
              </>}
              <SourceLink doc={doc.id} seq={doc.seq} format={doc.format} focus={{run,line,page,sheet}}
                edited={touched(row)} stale={stale} onNavigate={onNavigate}/>
            </div>
    </div>;
  };
  const searchField = <div className="cw-search"><Search size={15}/><input type="search" value={filter}
    aria-label="청크에서 찾기" placeholder="청크에서 찾기" onChange={e=>find(e.target.value)}/></div>;
  const count = <h2>청크 <strong>{search ? fmtInt(visible.length)+' / ' : ''}{fmtInt(rows.length)}</strong></h2>;
  const empty = <p className="cw-empty">일치하는 청크가 없습니다. <button className="text-button" onClick={()=>find('')}>전체 보기</button></p>;
  const move = (offset:number) => {
    const next=visible[position+offset];
    if (next!==undefined) choose(next);
  };
  const focus=rows[selected];
  return <section className="cw-reader" aria-label="나눈 내용">
    {splitView ? <div className="cw-split">
      <ChunkIndex rows={rows} selected={selected} visible={visible} search={search} choose={choose}
        count={count} searchField={searchField} empty={empty}/>
      {position>=0 ? <article className="cw-detail" aria-label={`청크 ${selected+1} 상세`}>
        <header>
          <div className="cw-step">
            <button className="plain-icon" aria-label="이전 청크" data-tip="이전 청크" disabled={position===0} onClick={()=>move(-1)}><ChevronLeft size={16}/></button>
            <b>청크 {selected+1}</b>
            <button className="plain-icon" aria-label="다음 청크" data-tip="다음 청크" disabled={position===visible.length-1} onClick={()=>move(1)}><ChevronRight size={16}/></button>
          </div>
          <PieceMeta row={focus}/>
          <small>{fmtInt(charCount(focus))}자{!focus.edited && focus.source.est_tokens!=null && ` · 약 ${fmtInt(focus.source.est_tokens)}토큰`}</small>
        </header>
        {detail(selected)}
      </article> : <div className="cw-empty">검색어를 바꿔 보세요.</div>}
    </div> : <>
      <div className="cw-reader-head">
        {count}{searchField}
        <button className="button-quiet" disabled={!showing.length} onClick={()=>{
          setEditing(undefined);setOpen(expanded ? new Set() : new Set(showing));
        }}>{expanded ? <ChevronsDownUp size={16}/> : <ChevronsUpDown size={16}/>}{showing.length<visible.length ? (expanded?'보이는 청크 접기':'보이는 청크 펼치기') : (expanded?'모두 접기':'모두 펼치기')}</button>
      </div>
      {range.start>0 && <button className="cw-more" onClick={()=>setRange(prev=>({...prev,start:Math.max(0,prev.start-PAGE)}))}>
        <ChevronUp size={16}/>이전 청크 {Math.min(PAGE,range.start)}개 보기</button>}
      <div ref={list} className="cw-pieces">
        {!showing.length && empty}
        {showing.map(index=>{
          const isOpen=open.has(index);
          const id='cw-piece-'+index;
          return <article key={index} data-piece={index} className={'cw-piece'+(isOpen?' is-open':'')}>
            <h3><button className="cw-toggle" aria-expanded={isOpen} aria-controls={isOpen?id:undefined}
              onClick={()=>{if(!isOpen) choose(index);toggle(index);}}>
              <PieceLabel row={rows[index]} index={index} search={search} expanded={isOpen}/>
              <ChevronDown size={16}/>
            </button></h3>
            {isOpen && <div id={id}>{detail(index)}</div>}
          </article>;
        })}
      </div>
      {visible.length>range.end && <button className="cw-more" onClick={()=>setRange(prev=>({...prev,end:prev.end+PAGE}))}>청크 {fmtInt(Math.min(PAGE,visible.length-range.end))}개 더 보기 <ChevronDown size={16}/></button>}
    </>}
    {actions}
  </section>;
}
