import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Columns2, PanelRightClose, PanelRightOpen, Maximize2, Minimize2, ScanSearch, ChevronLeft, ChevronRight, Download, ExternalLink, Link2, Link2Off, Network, Search, X } from 'lucide-react';
import type { RecordRef } from './RecordActions';
import RecordActions from './RecordActions';
import { workspaceHref } from '../navigation';
import { Modal, Segmented } from '../ui';
import { PdfSource, SourceErrorBoundary, WorksheetSource } from '../compare/SourceViewer';
import type { Worksheet } from '../compare/SourceViewer';
import { OriginalFind } from '../compare/originalFind';
import { IMAGE_FORMATS, KEPT_FORMATS } from './formats';
import { getLinks, pageFind, readSource, saveLink, sheetView, sourcePath } from './governance';
import type { Preview, Related, SourceTarget } from './governance';
import { savedAt } from './api';
import { PaneDivider, usePaneLimit, usePaneSize } from './PaneDivider';
import '../compare/compare.css';
import './reader.css';

const BLOCK = 96;
type Mode = 'original' | 'text';
type Spot = {sheet:number;row:number;column:number};
type Pair = {other:SourceTarget; matches:Related['matches']; title:string};
type View = SourceTarget & {spot?:Spot;sheet?: number; page?: number; top?: number; left?: number; find?: string; mode?: Mode; at?: {sheet?: string; cell: string}};
const WORKBOOK = ['xlsx', 'xlsm'];

function letter(column: number): string {
  return (column >= 26 ? letter(Math.floor(column / 26) - 1) : '') + String.fromCharCode(65 + column % 26);
}

function position(doc: Preview, current?: View) {
  if (current?.spot) {
    const {sheet,row,column} = current.spot;
    const grid = ['xlsx','xlsm','csv','tsv'].includes(doc.item.format);
    return {sheet,start:row,end:row,column,page:Math.ceil(row/BLOCK),named:grid ? doc.sheets[sheet]?.name : undefined,exact:true};
  }
  const loc = doc.focus?.location || '';
  const span = /^(?:(.*) · )?(\d+)~(\d+)(행|줄)$/.exec(loc);
  const sheet = Math.max(0, doc.sheets.findIndex(s => s.name === span?.[1]));
  const excerpt = doc.item.format === 'excerpt' && doc.focus;
  const index = excerpt ? doc.sheets[0]?.rows.findIndex(row => row[1] === excerpt.body) : -1;
  let start = index >= 0 ? index+1 : Number(span?.[2] || 1);
  let end = index >= 0 ? index+1 : Number(span?.[3] || 0);
  let column = 0;
  let exact = false;
  if ((current?.quote || current?.token) && span) {
    const rows = doc.sheets[sheet]?.rows ?? [];
    const quote = current.quote?.trim() || '';
    for (let i = start-1; i < Math.min(end,rows.length); i++) {
      const row = rows[i];
      if (quote ? !row.join(' | ').includes(quote) && !row.some(cell => cell.includes(quote)) :
        !row.some(cell => matchAt(cell,current.token || '') >= 0)) continue;
      exact = true;
      start = end = i+1;
      column = Math.max(0,row.findIndex(value => matchAt(value,current.token || quote) >= 0));
      break;
    }
  }
  const page = doc.item.pages ? Number.parseInt(loc) || 1 : Math.ceil(start / BLOCK);
  return {sheet, start, end, page, column, exact, named: span?.[1]};
}

export function matchAt(value: string, term: string) {
  if (!term) return -1;
  return /^[a-z0-9_]+$/i.test(term) ? value.search(new RegExp('(?<![a-z0-9_])' + term + '(?![a-z0-9_])','i')) :
    value.toLowerCase().indexOf(term.toLowerCase());
}

export function Highlight({value, term}: {value: string; term: string}) {
  const index = matchAt(value,term);
  if (index < 0) return <>{value}</>;
  return <>{value.slice(0,index)}<mark>{value.slice(index,index+term.length)}</mark>{value.slice(index+term.length)}</>;
}

/** 쪽 안 찾기는 한 줄 안에서만 맞으므로 인용의 첫 줄로 칠한다. */
const firstLine = (text: string) => text.split('\n').map(line => line.trim()).find(Boolean)?.slice(0, 200) ?? '';

function Focus({doc, current}: {doc: Preview; current: View}) {
  const {focus, item} = doc;
  if (!focus && !current.spot) return null;
  const anchor = position(doc,current);
  const location = anchor.exact ? (anchor.named ? anchor.named+' · '+letter(anchor.column)+anchor.start : anchor.start+'줄') : focus?.location;
  return <div className="gov-focus"><strong>{location}</strong>
    <span>{current.quote || (item.format === 'pdf' ? focus?.body : current.token || '인용 구간')}</span></div>;
}

function SheetOriginal({doc, current, bookmark}: {doc: Preview; current: View; bookmark: View}) {
  const anchor = useMemo(() => position(doc,current),[doc,current]);
  const id = doc.item.id;
  const [at, setAt] = useState(() => current.at ?? ((doc.focus || current.spot) && anchor.named ? {sheet: anchor.named, cell: letter(anchor.column) + anchor.start} : {cell: 'A1'}));
  const [state, setState] = useState<{data?: Worksheet; error?: string}>({});
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let live = true;
    bookmark.at = at;
    setState(previous => ({data: previous.data}));
    sheetView(id, at.sheet, at.cell).then(data => {if (live) setState({data});}, e => {if (live) setState({error: (e as Error).message});});
    return () => {live = false;};
  }, [id, at, retry, bookmark]);
  const media = useMemo(() => (part: string) => sourcePath(id) + '/media?part=' + encodeURIComponent(part), [id]);
  if (state.error) return <div className="gov-original-note" role="alert"><p>{state.error}</p>
    <button className="button-secondary" onClick={() => setRetry(n => n + 1)}>다시 시도</button></div>;
  if (!state.data) return <p className="gov-original-note" role="status">원본 시트를 그리는 중…</p>;
  return <SourceErrorBoundary key={id}><WorksheetSource key={state.data.sheet + '!' + state.data.cell} data={state.data} scope={'standards:' + id} media={media}
    spotlight={anchor.exact && anchor.named === state.data.sheet ? letter(anchor.column) : undefined}
    onLocation={next => setAt({sheet: next.sheet ?? undefined, cell: next.cell || 'A1'})}/></SourceErrorBoundary>;
}

function PdfOriginal({doc, current, bookmark}: {doc: Preview; current: View; bookmark: View}) {
  const id = doc.item.id;
  const [page, setPage] = useState(current.page ?? position(doc).page);
  const [find, setFind] = useState(current.find ?? firstLine(current.token || current.quote || ''));
  const [draft, setDraft] = useState(find);
  useEffect(() => {Object.assign(bookmark, {page, find});}, [bookmark, page, find]);
  const marking = useMemo(() => find.trim() ? {query: {text: find.trim(), ignoreSpaces: true}, page: null, occurrence: -1} : null, [find]);
  return <>
    <div className="gov-view-tools">
      <form className="gov-find" onSubmit={e => {e.preventDefault(); setFind(firstLine(draft));}}>
        <input type="search" aria-label="쪽 안에서 찾아 칠하기" placeholder="쪽 안에서 찾아 칠하기" value={draft} onChange={e => setDraft(e.target.value)}/>
        <button aria-label="찾아 칠하기"><Search size={15}/></button>
      </form>
      {marking && <button className="text-button" onClick={() => {setFind(''); setDraft('');}}>칠하기 끄기</button>}
      <span className="std-spacer"/><span>{marking ? '찾은 글자를 쪽 그림 위에 칠합니다' : '브라우저 PDF 보기'}</span>
    </div>
    <div className="gov-original compare-source-expanded">
      <OriginalFind.Provider value={marking}>
        <PdfSource href={sourcePath(id) + '/original?inline=true'} page={page} expanded={false} pages={doc.item.pages || undefined}
          onPage={next => setPage(Math.min(Math.max(1, next), doc.item.pages || next))}
          pageImage={number => sourcePath(id) + '/pages/' + number} findOnPage={(number, query, signal) => pageFind(id, number, query, signal)}/>
      </OriginalFind.Provider>
    </div>
  </>;
}

function MarkdownLine({value,term}: {value:string;term:string}) {
  const marker = /^(#{1,6}\s+|>\s*|[-*]\s+)/.exec(value)?.[0] || '';
  const style = marker.startsWith('#') ? marker.startsWith('##') ? 'sub' : 'title' :
    marker.startsWith('>') ? 'quote' : marker ? 'item' : 'text';
  return <span className={'gov-md is-'+style}>{value.slice(marker.length).split(/(\x60[^\x60]+\x60|\*\*.+?\*\*)/).map((part,i) => {
    const inline = i%2 === 1;
    const Tag = inline ? part.startsWith('*') ? 'strong' : 'code' : 'span';
    const strip = inline ? Tag === 'strong' ? 2 : 1 : 0;
    return <Tag key={i}><Highlight value={part.slice(strip,part.length-strip)} term={term}/></Tag>;
  })}</span>;
}

function TextPane({doc, current, bookmark}: {doc: Preview; current: View; bookmark: View}) {
  const anchor = useMemo(() => position(doc,current),[doc,current]);
  const [raw,setRaw] = useState(false);
  const [sheet, setSheet] = useState(current.sheet ?? anchor.sheet);
  const [page, setPage] = useState(current.page ?? anchor.page);
  const [find, setFind] = useState(current.find ?? (current.token || current.quote || ''));
  const area = useRef<HTMLDivElement>(null);
  const {item, focus} = doc;
  const rows = doc.sheets[sheet]?.rows ?? [];
  const grid = ['xlsx','xlsm','csv','tsv'].includes(item.format);
  const pages = Math.max(1, Math.ceil(rows.length / BLOCK));
  const offset = (page - 1) * BLOCK;
  const visible = rows.slice(offset, offset + BLOCK);
  const width = Math.max(0,...visible.map(r => r.length));
  const needle = find.trim().toLowerCase();
  const [match, setMatch] = useState<number>();
  const [missing, setMissing] = useState(false);
  const first = useRef(true);

  useEffect(() => {
    const pane = area.current;
    if (!pane) return;
    if (first.current) pane.focus({preventScroll:true});
    if (first.current && current.top !== undefined) {
      pane.scrollTop = current.top;
      pane.scrollLeft = current.left || 0;
    } else {
      pane.scrollTop = 0;
      pane.scrollLeft = 0;
      const selected = pane.querySelector('[data-match] mark') || pane.querySelector('[data-match]') || pane.querySelector('.is-cited mark') ||
        pane.querySelector('.is-cited') || pane.querySelector('mark');
      selected?.scrollIntoView?.({block:'center', inline:'center'});
    }
    first.current = false;
    Object.assign(bookmark, {sheet, page, top:pane.scrollTop, left:pane.scrollLeft});
  }, [sheet, page, match]);

  function jump(next: number) {
    setPage(next); setMatch(undefined); setMissing(false);
  }
  function locate() {
    if (!needle) return;
    const from = match === undefined ? 0 : match + 1;
    for (let i=0; i<rows.length; i++) {
      const index = (from+i) % rows.length;
      if (rows[index].some(v => matchAt(v,needle) >= 0)) {
        setPage(1 + Math.floor(index/BLOCK)); setMissing(false); setMatch(index);
        if (match === index) area.current?.querySelector('[data-match]')?.scrollIntoView?.({block:'center'});
        return;
      }
    }
    setMissing(true);
  }
  return <>
    <div className="gov-view-tools">
      {item.format === 'md' && <button className="button-secondary" aria-pressed={raw} onClick={() => setRaw(!raw)}>{raw ? '서식 보기' : 'Markdown 원문'}</button>}
      {doc.sheets.length > 1 ? <select className="ui-select" aria-label="시트 선택" value={sheet} onChange={e => {setSheet(Number(e.target.value));jump(1);}}>
        {doc.sheets.map((s,i) => <option key={i} value={i}>{s.name}</option>)}</select> : grid && <strong>{doc.sheets[0]?.name}</strong>}
      <form onSubmit={e => {e.preventDefault(); locate();}} className="gov-find">
        <input type="search" aria-label="문서 안에서 찾기" placeholder={grid ? '시트에서 찾기' : '문서 안에서 찾기'} value={find}
          onChange={e => {setFind(e.target.value);bookmark.find=e.target.value;setMatch(undefined);setMissing(false);}}/>
        <button aria-label="다음 일치 위치" disabled={!needle}><Search size={15}/></button>
      </form>
      {missing && <span role="status">일치 없음</span>}
      <span className="std-spacer"/>
      {pages > 1 && <button className="button-quiet" aria-label="이전 쪽" disabled={page === 1} onClick={() => jump(page-1)}><ChevronLeft size={15}/></button>}
      <span>{(rows.length ? (offset+1) + '–' + (offset+visible.length) + ' / ' : '') + rows.length.toLocaleString() + (grid ? '행' : '줄')}</span>
      {pages > 1 && <button className="button-quiet" aria-label="다음 쪽" disabled={page === pages} onClick={() => jump(page+1)}><ChevronRight size={15}/></button>}
    </div>
    <div className="gov-sheet-view" ref={area} tabIndex={0} aria-label="자료 본문"
      onScroll={e => {bookmark.top=e.currentTarget.scrollTop; bookmark.left=e.currentTarget.scrollLeft;}}>
      <table className={grid ? 'gov-sheet-grid' : 'gov-sheet-lines'}>
        {grid && <thead><tr><th>#</th>{Array.from({length:width},(_,i) => <th key={i} data-spotlight={anchor.exact && sheet === anchor.sheet && i === anchor.column || undefined}>{letter(i)}</th>)}</tr></thead>}
        <tbody>{visible.map((row,i) => {
          const line = offset+i+1;
          const cited = item.format === 'excerpt' ? row[1] === focus?.body : sheet === anchor.sheet && line >= anchor.start && line <= anchor.end;
          return <tr key={line} className={cited ? 'is-cited' : ''} data-match={match === line-1 || undefined}>
            <th scope="row">{line}</th>
            {row.map((value,j) => <td key={j} data-spotlight={grid && anchor.exact && sheet === anchor.sheet && j === anchor.column || undefined}>{item.format === 'md' && !raw ? <MarkdownLine value={value} term={find.trim()}/> : <Highlight value={value} term={find.trim()}/>}</td>)}
          </tr>;
        })}</tbody>
      </table>
    </div>
  </>;
}

function KeptOriginal({item}: {item: Preview['item']}) {
  const image = IMAGE_FORMATS.includes(item.format);
  return <div className="gov-original compare-source-expanded gov-kept">
    {image ? <img src={sourcePath(item.id) + '/original?inline=true'} alt={item.title}/>
      : <p className="gov-original-note">{item.format.toUpperCase()} 파일은 화면에서 미리 보지 않습니다. 위의 ‘원본 내려받기’로 열어 보세요.</p>}
  </div>;
}

function caption(item: Preview['item'], mode: Mode) {
  if (item.error) return '검색·AI에 본문을 반영하지 못했습니다. 사전 PC에서 파일 열람 권한을 확인하고 자료 새로고침을 눌러 주세요.';
  if (item.format === 'excerpt') return '추출한 글만 남은 자료입니다. 기준 폴더에 같은 파일을 넣으면 원본으로 볼 수 있습니다.';
  if (KEPT_FORMATS.includes(item.format)) return '글자를 읽지 않고 원본만 보관한 자료입니다. 검색·AI에서는 빠집니다. 내용이 필요하면 글을 인터뷰 메모로 추가하세요.';
  if (item.format === 'pdf') return !item.size ? '글자 층이 없어 검색되지 않습니다. 추출한 글을 자료로 추가하고 직접 연결하세요.' : '원문과 대조의 원본 보기와 같은 그림입니다. 검색·AI는 이 PDF의 글자 층을 읽습니다.';
  if (WORKBOOK.includes(item.format)) return mode === 'original' ? 'Excel 서식·병합·숨김·도형을 재현한 원본입니다. 검색·AI가 읽는 셀 값은 ‘읽은 글’에서 봅니다.'
    : '검색·AI가 읽는 저장된 셀 값입니다(보이는 시트만). 서식·그림은 ‘원본 문서’에서 봅니다.';
  return ['csv','tsv'].includes(item.format) ? '파일의 칸 값 그대로입니다.' : savedAt(item.created) + ' 저장';
}

function SourcePane({doc, current, bookmark}: {doc: Preview; current: View; bookmark: View}) {
  const {item} = doc;
  const workbook = WORKBOOK.includes(item.format);
  const [mode, setMode] = useState<Mode>(current.mode ?? 'original');
  useEffect(() => {bookmark.mode = mode;}, [bookmark, mode]);
  return <div className="gov-preview" data-title={item.title}>
    <Focus doc={doc} current={current}/>
    {workbook && !item.error && <div className="gov-source-switch">
      <Segmented value={mode} label="보기" onChange={setMode} options={[{id:'original',label:'원본 문서'},{id:'text',label:'읽은 글'}]}/>
      <small>{mode === 'original' ? item.format.toUpperCase() + ' · 서식·도형 재현' : '검색·AI가 읽는 셀 값 · 인용 행 표시'}</small>
    </div>}
    {KEPT_FORMATS.includes(item.format) ? <KeptOriginal item={item}/>
      : item.format === 'pdf' ? <PdfOriginal doc={doc} current={current} bookmark={bookmark}/>
      : workbook && (item.error || mode === 'original') ? <div className="gov-original compare-source-expanded"><SheetOriginal doc={doc} current={current} bookmark={bookmark}/></div>
      : item.error ? <p className="gov-original-note">본문 미리보기를 준비하지 못했습니다. 원본 내려받기로 파일을 확인하세요.</p>
      : <TextPane doc={doc} current={current} bookmark={bookmark}/>}
    <small className="gov-view-caption">{caption(item, workbook ? mode : 'text')}</small>
  </div>;
}

function useConnections(source:number, token?:string, changed?:()=>void) {
  const [items,setItems] = useState<Related[]>();
  const [error,setError] = useState('');
  const [failure,setFailure] = useState<{id:number;message:string}>();
  const [busy,setBusy] = useState<number>();
  const [retry,setRetry] = useState(0);
  const revision = useRef(0);
  useEffect(() => {
    let live = true;
    revision.current++;
    setItems(undefined);setError('');setFailure(undefined);
    getLinks(source,token).then(data => {if (live) setItems(data);}, e => {if (live) setError(e.message);});
    return () => {live=false;};
  }, [source,token,retry]);

  async function toggle(item: Related) {
    if (busy) return;
    const started = revision.current;
    setBusy(item.id);setFailure(undefined);
    try {
      const result = await saveLink(source,item.id,!item.saved);
      if (started === revision.current) setItems(list => list?.map(i => i.id === item.id ? {...i,saved:result.saved} : i));
      else setRetry(n => n+1);
      changed?.();
    } catch(e) {
      if (started === revision.current) setFailure({id:item.id,message:(e as Error).message});
    }
    finally {setBusy(undefined);}
  }
  function recovered() {
    setRetry(n => n+1);
    changed?.();
  }
  return {items,error,failure,busy,toggle,recovered,reload:()=>setRetry(n => n+1)};
}

type ConnectionsState = ReturnType<typeof useConnections>;

function LinkError({links}: {links: ConnectionsState}) {
  return <span className="gov-link-error" role="alert">{links.error}
    <button className="text-button" onClick={links.reload}>다시 시도</button></span>;
}

function Connections({links,open,compare,selected,domain,dismiss}: {
  links:ConnectionsState; open:(view:View)=>void; compare:(id:number)=>void; selected?:number; domain:string; dismiss:()=>void;
}) {
  const [query,setQuery] = useState('');
  const [filter,setFilter] = useState<'all'|'free'|'saved'>('all');
  const {items,error,busy,failure,toggle} = links;
  const available = items?.filter(i => i.id !== selected) ?? [];
  const saved = available.filter(i => i.saved).length;
  const visible = available.filter(i => (filter === 'all' || (filter === 'saved') === !!i.saved) &&
    (i.folder+'/'+i.title).toLowerCase().includes(query.trim().toLowerCase()));
  const filters = [['all','전체',available.length],['free','미연결',available.length-saved],['saved','연결됨',saved]] as const;
  return <aside className="gov-links" aria-label="비교할 문서">
    <header>
      <h3><Columns2 size={17}/>비교할 문서</h3><small>{domain} · 모든 폴더</small>
      {selected && <button className="button-quiet" aria-label="목록 닫기" title="목록 닫기" onClick={dismiss}><X size={16}/></button>}
      <input className="gov-hint" type="search" autoFocus={!!selected} aria-label="비교할 문서 검색" placeholder="폴더·파일명 검색" value={query} onChange={e => setQuery(e.target.value)}/>
      <div className="gov-link-filters">{filters.map(([id,label,count]) =>
        <button key={id} aria-pressed={filter === id} onClick={() => setFilter(id)}>{label} <b>{count}</b></button>)}</div>
    </header>
    {error ? <LinkError links={links}/> : !items ? <p role="status">자료를 찾는 중…</p> :
      !visible.length ? <p>{available.length ? '조건에 맞는 문서가 없습니다.' : '이 최상위 폴더에 비교할 다른 문서가 없습니다.'}</p> :
      visible.map(item => {
        function jump(match = item.matches[0]) {
          open({source:item.id, passage:match?.passage, token:match?.token});
        }
        return <article key={item.id}>
          <button className="gov-related-title" title={selected ? '비교 자료로 선택' : '이 문서로 이동'} onClick={() => selected ? compare(item.id) : jump()}>
            <span>{item.title}</span><ArrowRight size={15}/></button>
          <small className="gov-link-meta">{item.saved && <b><Link2 size={13}/>연결됨</b>}{item.folder || '최상위'} · #{item.id}</small>
          {!!item.matches.length && !selected && <div className="gov-match-list">{item.matches.map(m =>
            <button key={m.token} title={m.location + ' 열기'} onClick={() => jump(m)}>{m.token}</button>)}</div>}
          <div className="gov-link-actions">
            <button className="rel-launch" aria-label={item.title+' 나란히 보기'} onClick={() => compare(item.id)}><Columns2 size={15}/>나란히 보기</button>
            {!selected && (item.saved || !!item.matches.length) &&
              <button className="text-button" disabled={!!busy} onClick={() => toggle(item)}>
                {item.saved ? <><Link2Off size={13}/>연결 해제</> : <><Link2 size={13}/>연결 저장</>}</button>}
          </div>
          {failure?.id === item.id && <span className="gov-link-error" role="alert">{failure.message}</span>}
        </article>;
      })}
  </aside>;
}

function PairLink({links,item,other,domain}: {links: ConnectionsState; item?:Related; other:Preview; domain:string}) {
  const {busy,error,failure,toggle,items} = links;
  if (other.item.domain !== domain) return <span className="gov-different">다른 최상위 폴더의 문서와는 비교만 가능합니다.</span>;
  if (error) return <LinkError links={links}/>;
  if (!item) return <span role="status">{items ? '연결 대상을 찾지 못했습니다.' : '연결 확인 중…'}</span>;
  return <div className="gov-pair-link">
    {failure?.id === item.id && <span className="gov-link-error" role="alert">{failure.message}</span>}
    <span role="status" data-saved={!!item.saved}>{busy === item.id ? '저장 중…' : item.saved ? <><Link2 size={15}/>연결됨</> : '미연결'}</span>
    <button className={item.saved ? 'text-button' : 'button-primary'} disabled={!!busy} onClick={() => toggle(item)}
      title={item.saved ? '두 문서의 연결만 해제합니다' : '양쪽 문서에서 이 연결을 볼 수 있습니다'}>
      {item.saved ? <><Link2Off size={15}/>연결 해제</> : <><Link2 size={16}/>두 문서 연결</>}
    </button>
  </div>;
}

type ReaderProps = {
  target:SourceTarget; close:()=>void; changed?:()=>void; record?:RecordRef;
  compareWith?:SourceTarget; onCompare?:(ids:[number,number])=>void; onExplore?:(id:number)=>void;
};

export default function DocumentReader({target, close, changed, onExplore, compareWith, onCompare, record}:ReaderProps) {
  const [other,setOther] = useState(compareWith);
  const [activeToken,setActiveToken] = useState<string>();
  const [wide,setWide] = useState(!!compareWith);
  const [picker,setPicker] = useState(false);
  const [collapsed,setCollapsed] = useState(false);
  const panelId = useId();
  const [wanted,setWanted] = usePaneSize('standards.reader.list',315);
  const [host,limit] = usePaneLimit(240,360);
  const listWidth = Math.min(limit,Math.max(240,wanted));
  const panelLabel = collapsed ? '비교할 문서 열기' : '비교할 문서 접기';
  const [spotlight,setSpotlight] = useState(true);
  const [trail,setTrail] = useState<View[]>([target]);
  const [index,setIndex] = useState(0);
  const [doc,setDoc] = useState<Preview>();
  const [error,setError] = useState('');
  const bookmark = useRef<View>({...target});
  const current = trail[index];
  const links = useConnections(current.source,current.token,changed);
  const related = links.items?.find(i => i.id === other?.source);
  const pinned = !!(other?.passage || other?.quote || other?.token);
  const matches = !pinned && related ? related.matches : [];
  const first = matches.find(m => m.token === current.token) ?? matches[0];
  const pair:Pair | undefined = other && {
    other:first ? {...other,passage:first.passage,token:first.token} : other,
    matches,title:related?.title ?? '',
  };
  useEffect(() => {
    let live = true;
    readSource(current).then(data => {
      if (!live) return;
      setDoc(data);
      if (data.recovered) links.recovered();
    }, e => {if (live) setError(e.message);});
    return () => {live=false;};
  }, [current]);
  function move(to: number, next?: View) {
    const path = next ? trail.slice(0,index+1).concat(next) : [...trail];
    path[index] = {...bookmark.current};
    bookmark.current = {...path[to]};
    setOther(undefined);setActiveToken(undefined);setPicker(false);setTrail(path);setIndex(to);setDoc(undefined);setError('');
  }
  function compare(source:number) {
    setOther({source});setActiveToken(undefined);setWide(true);setPicker(false);
    onCompare?.([current.source,source]);
  }
  return <Modal open size="xl" flush title={doc?.item.title || '원문 보기'} onClose={picker ? () => setPicker(false) : close}
    subtitle={doc && [doc.item.domain,doc.item.folder,'#'+doc.item.id].filter(Boolean).join('  /  ')}
    extra={<div className="gov-reader-actions" data-wide={wide}>
      {doc && !pair && <button className="button-quiet gov-panel-toggle" aria-label={panelLabel} data-tip={panelLabel}
        aria-controls={panelId} aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>
        {collapsed ? <PanelRightOpen size={17}/> : <PanelRightClose size={17}/>}<span>비교할 문서</span></button>}
      <button className="button-quiet" aria-label={wide ? '창 크기 복원' : '크게 보기'} title={wide ? '창 크기 복원' : '크게 보기'} onClick={() => setWide(!wide)}>
        {wide ? <Minimize2 size={17}/> : <Maximize2 size={17}/>}</button>
      <button className="button-quiet" aria-label="근거 강조" aria-pressed={spotlight} title="근거 강조 켜기 · 끄기" onClick={() => setSpotlight(!spotlight)}><ScanSearch size={18}/></button>
      {doc && onExplore && <button className="rel-launch" onClick={() => onExplore(current.source)}><Network size={16}/>관련 용어</button>}
      <button className="button-quiet" data-tip="이전 문서" aria-label="이전 문서" disabled={!index} onClick={() => move(index-1)}><ArrowLeft size={17}/></button>
      <button className="button-quiet" data-tip="다음 문서" aria-label="다음 문서" disabled={index === trail.length-1} onClick={() => move(index+1)}><ArrowRight size={17}/></button>
      {doc && <a className="button-quiet" aria-label="새 탭에서 원문 열기" data-tip="현재 자료를 새 탭에서 열기" target="_blank" rel="noopener noreferrer"
        href={workspaceHref({page:'evidence',source:current.source,passage:current.passage})}><ExternalLink size={16}/></a>}
      {doc && doc.item.format !== 'excerpt' && <a className="button-secondary" download href={sourcePath(current.source)+'/original'} aria-label="원본 내려받기"><Download size={15}/><span>원본 내려받기</span></a>}
    </div>}>
    {doc && <RecordActions key={doc.item.id} reader token={pair ? activeToken ?? pair.other.token : current.token} record={record} title={doc.item.title}/>}
    {error ? <p role="alert" className="std-error">{error}</p> : !doc ? <p className="std-none" role="status">자료를 여는 중입니다.</p> :
      <div ref={host} style={{'--picker-width':listWidth+'px'} as React.CSSProperties} className={'gov-reader'+(pair ? ' is-pair' : collapsed ? ' is-collapsed' : '')+(spotlight ? '' : ' is-muted')}>
        {pair && !pinned && !links.items && !links.error ? <p role="status" className="std-none">비교할 문서를 여는 중…</p> :
          pair ? <PairView key={pair.other.source} base={doc} current={bookmark.current} pair={pair} links={links} related={related}
            onExplore={onExplore} onToken={setActiveToken}
            open={next => move(index+1,next)} pick={() => setPicker(!picker)} stop={() => {setOther(undefined);setPicker(false);}}/>
          : <SourcePane doc={doc} current={bookmark.current} bookmark={bookmark.current}/>}
        {!pair && <PaneDivider label="비교할 문서 너비" from="right" value={listWidth} min={240} max={limit} reset={315} change={setWanted} hidden={collapsed}/>}
        {(!pair || picker) && <div className="gov-picker" id={panelId} inert={!pair && collapsed} aria-hidden={!pair && collapsed}>
          <Connections links={links} domain={doc.item.domain} selected={other?.source} open={next => move(index+1,next)}
            compare={compare} dismiss={() => setPicker(false)}/>
        </div>}
      </div>}
  </Modal>;
}

export function qualifiedPath(quote:string,token:string) {
  if (!token || !/^[a-z0-9_]+$/i.test(token)) return '';
  const cells = quote.toUpperCase().split(/\s*\|\s*/);
  if (cells[2] === token.toUpperCase()) return cells.slice(0,3).join('.');
  return quote.toUpperCase().match(new RegExp('[A-Z0-9_]+\\.[A-Z0-9_]+\\.'+token.toUpperCase()+'(?![A-Z0-9_])'))?.[0] ?? '';
}

function SpotPane({doc,view,side,children,prefer,onSpot,memory}: {memory?:View;onSpot?:(path:string)=>void;prefer?:string;doc:Preview;view:View;side:string;children?:React.ReactNode}) {
  const [cursor,setCursor] = useState<number>();
  const token = view.token || '';
  const bookmark = useRef<View>({...view});
  const spots = useMemo(() => {
    const found:Spot[] = [];
    if (token) doc.sheets.forEach((sheet,s) => sheet.rows.forEach((row,i) => row.forEach((value,j) => {
      if (matchAt(value,token) >= 0) found.push({sheet:s,row:i+1,column:j});
    })));
    return found;
  },[doc.sheets,token]);
  const anchor = position(doc,view);
  const preferred = prefer ? spots.findIndex(p => qualifiedPath(doc.sheets[p.sheet].rows[p.row-1].join(' | '),token) === prefer) : -1;
  const initial = preferred >= 0 ? preferred : spots.findIndex(p => p.sheet === anchor.sheet && p.row === anchor.start && p.column === anchor.column);
  const at = cursor ?? Math.max(0,initial);
  const spot = spots[at];
  const focus = spot ? {source:view.source,token,spot,quote:cursor === undefined && initial >= 0 ? view.quote : undefined} : view;
  function step(delta:number) {
    const index = (at+spots.length+delta)%spots.length;
    setCursor(index);
    const next = spots[index];
    onSpot?.(qualifiedPath(doc.sheets[next.sheet].rows[next.row-1].join(' | '),token));
  }
  return <section className="gov-side" aria-label={side}>
    <header><b>{side}</b><strong title={[doc.item.domain,doc.item.folder,doc.item.title].filter(Boolean).join('/')}>{doc.item.title}</strong>
      {spots.length > 1 && <>
        <button className="button-quiet" aria-label={side+' 이전 위치'} onClick={() => step(-1)}><ChevronLeft size={15}/></button>
        <small>{at+1} / {spots.length}</small>
        <button className="button-quiet" aria-label={side+' 다음 위치'} onClick={() => step(1)}><ChevronRight size={15}/></button>
      </>}{children}</header>
    {prefer && preferred < 0 && !!spots.length && <small className="gov-different">같은 원천 경로를 찾지 못했습니다. 식별자만 일치합니다.</small>}
    <SourcePane key={at} doc={doc} current={focus} bookmark={memory ?? bookmark.current}/>
  </section>;
}

function PairView({base,current,pair,stop,pick,open,onExplore,onToken,links,related}: {
  links:ConnectionsState; related?:Related;
  onToken:(token:string)=>void;
  base:Preview; current:View; pair:Pair; stop:()=>void; pick:()=>void; open:(view:View)=>void; onExplore?:(id:number)=>void;
}) {
  const [selected,setSelected] = useState(pair.other);
  const [movedTo,setMovedTo] = useState<string>();
  const [doc,setDoc] = useState<Preview>();
  const [error,setError] = useState('');
  useEffect(() => {
    let live = true;
    readSource(selected).then(data => {
      if (!live) return;
      setDoc(data);
      if (data.recovered) links.recovered();
    }, e => {if (live) setError(e.message);});
    return () => {live=false;};
  },[selected]);
  const token = selected.token;
  const match = pair.matches.find(m => m.token === token);
  const stay = !match || current.token === token && !!current.quote;
  const left = stay ? current : {source:current.source,token};
  const source = stay || !match.origin_location ? base : {...base,focus:{location:match.origin_location,body:token || ''}};
  const anchor = position(source,left);
  const line = source.sheets[anchor.sheet]?.rows[anchor.start-1]?.join(' | ') || '';
  const prefer = movedTo ?? (token && left.token === token ? qualifiedPath(line,token) : '');
  const [share,setShare] = usePaneSize('standards.reader.pair',50);
  return <div className="gov-pair" style={{'--pair-share':share/100} as React.CSSProperties}>
    <div className="gov-pair-bar">
      <strong><Columns2 size={16}/> 나란히 보기</strong>
      {pair.matches.length > 0 ? <div className="gov-match-list" aria-label="공통 식별자">
        {pair.matches.map(m => <button key={m.token} aria-pressed={token === m.token} onClick={() => {
          if (token === m.token) return;
          setDoc(undefined);setError('');setMovedTo(undefined);onToken(m.token);setSelected({source:pair.other.source,token:m.token,passage:m.passage});
        }}>{m.token}</button>)}
      </div> : token && token === left.token && <span>공통 식별자 · {token}</span>}
      {prefer && <code className="gov-active-path">{prefer}</code>}
      <span className="std-spacer"/>
      {doc && <PairLink links={links} item={related} other={doc} domain={base.item.domain}/>}
      <button className="button-secondary" onClick={pick}>비교 자료 변경</button>
      <button className="button-quiet" onClick={stop}><X size={15}/>비교 닫기</button>
    </div>
    <SpotPane key={'base'+left.token} doc={source} view={left} side="기준" memory={stay && !left.token ? current : undefined} onSpot={left.token === token ? setMovedTo : undefined}/>
    <PaneDivider label="두 문서 너비" percent value={share} min={20} max={80} reset={50} change={setShare}/>
    {doc ? <SpotPane key={'other'+token+prefer} doc={doc} view={selected} side="비교" prefer={prefer}>
      {onExplore && <button className="button-quiet" aria-label="비교 자료 관련 용어" title="비교 자료 관련 용어" onClick={() => onExplore(doc.item.id)}><Network size={16}/></button>}
      <button className="button-quiet" aria-label="비교 자료로 이동" title="이 문서를 기준으로 열기" onClick={() => open(selected)}><ArrowRight size={16}/></button>
    </SpotPane> : error ? <p role="alert" className="std-error">{error}</p> : <p className="std-none" role="status">{pair.title} 여는 중…</p>}
  </div>;
}
