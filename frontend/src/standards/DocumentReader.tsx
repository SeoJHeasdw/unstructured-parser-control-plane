import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, Download, ExternalLink, Link2, Link2Off, Search, X } from 'lucide-react';
import { workspaceHref } from '../navigation';
import { Modal, Segmented } from '../ui';
import { PdfSource, SourceErrorBoundary, WorksheetSource } from '../compare/SourceViewer';
import type { Worksheet } from '../compare/SourceViewer';
import { OriginalFind } from '../compare/originalFind';
import { getLinks, pageFind, readSource, saveLink, sheetView, sourcePath } from './governance';
import type { Preview, Related, SourceTarget } from './governance';
import { savedAt } from './api';
import '../compare/compare.css';
import './reader.css';

const BLOCK = 96;
type Mode = 'original' | 'text';
type View = SourceTarget & {sheet?: number; page?: number; top?: number; left?: number; find?: string; mode?: Mode; at?: {sheet?: string; cell: string}};
const WORKBOOK = ['xlsx', 'xlsm'];

function letter(column: number): string {
  return (column >= 26 ? letter(Math.floor(column / 26) - 1) : '') + String.fromCharCode(65 + column % 26);
}

function position(doc: Preview) {
  const loc = doc.focus?.location || '';
  const span = /^(?:(.*) · )?(\d+)~(\d+)(행|줄)$/.exec(loc);
  const sheet = Math.max(0, doc.sheets.findIndex(s => s.name === span?.[1]));
  const excerpt = doc.item.format === 'excerpt' && doc.focus;
  const index = excerpt ? doc.sheets[0]?.rows.findIndex(row => row[1] === excerpt.body) : -1;
  const start = index >= 0 ? index+1 : Number(span?.[2] || 1);
  const end = index >= 0 ? index+1 : Number(span?.[3] || 0);
  const page = doc.item.pages ? Number.parseInt(loc) || 1 : Math.ceil(start / BLOCK);
  return {sheet, start, end, page, named: span?.[1]};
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
  if (!focus) return null;
  return <div className="gov-focus"><strong>{focus.location}</strong>
    <span>{current.quote || (item.format === 'pdf' ? focus.body : current.token || '인용 구간')}</span></div>;
}

function SheetOriginal({doc, current, bookmark}: {doc: Preview; current: View; bookmark: View}) {
  const anchor = position(doc);
  const id = doc.item.id;
  const [at, setAt] = useState(() => current.at ?? (doc.focus && anchor.named ? {sheet: anchor.named, cell: 'A' + anchor.start} : {cell: 'A1'}));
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

function TextPane({doc, current, bookmark}: {doc: Preview; current: View; bookmark: View}) {
  const anchor = position(doc);
  const [sheet, setSheet] = useState(current.sheet ?? anchor.sheet);
  const [page, setPage] = useState(current.page ?? anchor.page);
  const [find, setFind] = useState(current.find ?? current.quote ?? current.token ?? '');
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
      {doc.sheets.length > 1 ? <select aria-label="시트 선택" value={sheet} onChange={e => {setSheet(Number(e.target.value));jump(1);}}>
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
        {grid && <thead><tr><th>#</th>{Array.from({length:width},(_,i) => <th key={i}>{letter(i)}</th>)}</tr></thead>}
        <tbody>{visible.map((row,i) => {
          const line = offset+i+1;
          const cited = item.format === 'excerpt' ? row[1] === focus?.body : sheet === anchor.sheet && line >= anchor.start && line <= anchor.end;
          return <tr key={line} className={cited ? 'is-cited' : ''} data-match={match === line-1 || undefined}>
            <th scope="row">{line}</th>
            {row.map((value,j) => <td key={j}><Highlight value={value} term={find.trim()}/></td>)}
          </tr>;
        })}</tbody>
      </table>
    </div>
  </>;
}

function caption(item: Preview['item'], mode: Mode) {
  if (item.format === 'excerpt') return '추출한 글만 남은 자료입니다. 기준 폴더에 같은 파일을 넣으면 원본으로 볼 수 있습니다.';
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
  return <div className="gov-preview">
    <Focus doc={doc} current={current}/>
    {workbook && <div className="gov-source-switch">
      <Segmented value={mode} label="보기" onChange={setMode} options={[{id:'original',label:'원본 문서'},{id:'text',label:'읽은 글'}]}/>
      <small>{mode === 'original' ? item.format.toUpperCase() + ' · 서식·도형 재현' : '검색·AI가 읽는 셀 값 · 인용 행 표시'}</small>
    </div>}
    {item.format === 'pdf' ? <PdfOriginal doc={doc} current={current} bookmark={bookmark}/>
      : workbook && mode === 'original' ? <div className="gov-original compare-source-expanded"><SheetOriginal doc={doc} current={current} bookmark={bookmark}/></div>
      : <TextPane doc={doc} current={current} bookmark={bookmark}/>}
    <small className="gov-view-caption">{caption(item, workbook ? mode : 'text')}</small>
  </div>;
}

function Connections({source, token, open, changed}: {source: number; token?: string; open: (view: View) => void; changed?: () => void}) {
  const [items, setItems] = useState<Related[]>();
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [query,setQuery] = useState('');
  const [all,setAll] = useState(false);
  useEffect(() => {
    let live = true;
    getLinks(source,token).then(data => {if (live) setItems(data);}, e => {if (live) setError(e.message);});
    return () => {live=false;};
  }, [source,token]);

  async function toggle(item: Related) {
    setBusy(true);setError('');
    try {
      const result = await saveLink(source,item.id,!item.saved);
      setItems(list => list?.map(i => i.id === item.id ? {...i,saved:result.saved} : i));
      changed?.();
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }

  function card(item: Related) {
    function jump(match = item.matches[0]) {
      open({source:item.id, passage:match?.passage, token:match?.token || token});
    }
    return <article key={item.id}>
      <button className="gov-related-title" onClick={() => jump()}><span>{item.title}</span><ArrowRight size={15}/></button>
      <small>{item.folder || '최상위'} · #{item.id}</small>
      {item.matches.length > 0 && <div className="gov-match-list">{item.matches.map(m =>
        <button key={m.token} title={m.location + ' 열기'} onClick={() => jump(m)}>{m.token}</button>)}</div>}
      <button className="text-button" disabled={busy} onClick={() => toggle(item)}>
        {item.saved ? <><Link2Off size={13}/>연결 해제</> : <><Link2 size={13}/>연결 저장</>}</button>
    </article>;
  }
  const saved = items?.filter(i => i.saved) ?? [];
  const suggestions = items?.filter(i => !i.saved && i.matches.length) ?? [];
  const selectable = items?.filter(i => (i.folder+'/'+i.title).toLowerCase().includes(query.trim().toLowerCase())) ?? [];
  return <aside className="gov-links" aria-label="관련 문서">
    <div className="gov-bar"><h3>{all ? '같은 영역의 자료' : '연결한 문서'} {!all && <small>{saved.length}</small>}</h3>
      <span className="std-spacer"/><button className="text-button" onClick={() => setAll(!all)}>{all ? <><X size={14}/>목록 접기</> : '직접 연결'}</button></div>
    {error && <p role="alert" className="std-error">{error}</p>}
    {items && (all ? <>
      <input className="gov-hint" type="search" aria-label="연결할 문서 검색" placeholder="폴더·파일명 검색" value={query} onChange={e => setQuery(e.target.value)}/>
      {selectable.length ? selectable.map(card) : <p>연결할 다른 자료가 없습니다.</p>}
    </> : <>
      {saved.length ? saved.map(card) : <p>확인한 문서를 연결하면 양쪽에서 바로 열 수 있습니다.</p>}
      <h3>연결 후보 <small>{suggestions.length}</small></h3>
      <p>{suggestions.length ? '같은 식별자를 누르면 해당 위치로 이동합니다.' : '공통 식별자가 없습니다. 직접 연결에서 문서를 고르세요.'}</p>
      {suggestions.map(card)}
    </>)}
  </aside>;
}

export default function DocumentReader({target, close, changed}: {target: SourceTarget; close: () => void; changed?: () => void}) {
  const [trail,setTrail] = useState<View[]>([target]);
  const [index,setIndex] = useState(0);
  const [doc,setDoc] = useState<Preview>();
  const [error,setError] = useState('');
  const bookmark = useRef<View>({...target});
  const dirty = useRef(false);
  function finish() {
    if (dirty.current) changed?.();
    close();
  }
  const current = trail[index];
  useEffect(() => {
    let live = true;
    readSource(current).then(data => {if (live) setDoc(data);}, e => {if (live) setError(e.message);});
    return () => {live=false;};
  }, [current]);
  function move(to: number, next?: View) {
    const path = next ? trail.slice(0,index+1).concat(next) : [...trail];
    path[index] = {...bookmark.current};
    bookmark.current = {...path[to]};
    setTrail(path);setIndex(to);setDoc(undefined);setError('');
  }
  return <Modal open size="xl" flush title={doc?.item.title || '원문 보기'} onClose={finish}
    subtitle={doc && [doc.item.domain,doc.item.folder,'#'+doc.item.id].filter(Boolean).join('  /  ')}
    extra={<div className="gov-reader-actions">
      <button className="button-quiet" data-tip="이전 문서" aria-label="이전 문서" disabled={!index} onClick={() => move(index-1)}><ArrowLeft size={17}/></button>
      <button className="button-quiet" data-tip="다음 문서" aria-label="다음 문서" disabled={index === trail.length-1} onClick={() => move(index+1)}><ArrowRight size={17}/></button>
      {doc && <a className="button-quiet" aria-label="새 탭에서 원문 열기" data-tip="현재 자료를 새 탭에서 열기" target="_blank" rel="noopener noreferrer"
        href={workspaceHref({page:'evidence',source:current.source,passage:current.passage})}><ExternalLink size={16}/></a>}
      {doc && doc.item.format !== 'excerpt' && <a className="button-secondary" download href={sourcePath(current.source)+'/original'} aria-label="원본 내려받기"><Download size={15}/><span>원본 내려받기</span></a>}
    </div>}>
    {error ? <p role="alert" className="std-error">{error}</p> : !doc ? <p className="std-none" role="status">자료를 여는 중입니다.</p> :
      <div className="gov-reader">
        <SourcePane doc={doc} current={current} bookmark={bookmark.current}/>
        <Connections source={current.source} token={current.token} open={next => move(index+1,next)} changed={() => {dirty.current=true;}}/>
      </div>}
  </Modal>;
}
