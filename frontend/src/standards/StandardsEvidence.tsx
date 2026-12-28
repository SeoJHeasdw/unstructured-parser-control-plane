import { Transfer } from './Transfer';
import type { Progress } from './api';
import { useEffect, useMemo, useState } from 'react';
import RelationExplorer from './RelationExplorer';
import LibraryTree from './LibraryTree';
import { Network, ArrowUp, ClipboardPaste, Copy, FileImage, FolderOpen, MoreHorizontal, MoveRight, Scissors, Trash2, ArrowLeftRight, Columns2, ChevronRight, CircleAlert, FileSpreadsheet, FileText, Folder, FolderPlus, HardDrive, Info, Link2, Pencil, RefreshCw, Search, Sparkles, Upload, X } from 'lucide-react';
import { HelpTip, Modal, Segmented, toast } from '../ui';
import type { WorkspaceRoute } from '../navigation';
import { copySource, evidence, moveFolder, moveSource, note, removeSource, trashFolder } from './governance';
import { collect, destination, draggedFolders, draggedSources, dragFolders, dragSources, folderAt, fromFiles, fullPath, inside, skippedText, useDropZone } from './dropFiles';
import { uploadCollection } from './libraryUpload';
import type { Collected, FolderRef } from './dropFiles';
import { DeleteDialog, FolderTrashDialog, PlaceDialog, RenameDialog, placeText } from './FileActions';
import TreeMenu from './TreeMenu';
import { IMAGE_FORMATS, UPLOAD_ACCEPT } from './formats';
import type { MenuAt } from './TreeMenu';
import type { DropTarget } from './LibraryTree';
import type { Source, Hit, SourceTarget } from './governance';
import DocumentReader, {Highlight, matchAt} from './DocumentReader';
import { useSources } from './useSources';
import { SourceProgress } from './SourceProgress';
import { AskDocuments, SourceAnalysis } from './SourceAI';
import { FolderEditor, FolderGuide, mapRows } from './FolderMap';
import type { FolderEdit, MapRow } from './FolderMap';
import '../folderImport.css';
import './standards.css';
import './explorer.css';

export function Passages({ items, select, chosen, token, changed }: {changed?: () => void; token?: string; items: Hit[]; select?: (hit: Hit) => void; chosen?: number}) {
  const [target,setTarget] = useState<SourceTarget>();
  return <div className="gov-hits">{items.map(item => <article key={item.id}>
    <header><strong>{item.title}</strong><span>{item.location} · #{item.id}</span>
      {select && token && (matchAt(item.body,token) >= 0
        ? <span className="std-code is-ok">컬럼명 일치</span> : <span className="std-code is-warn">관련어만 일치</span>)}
      <button className="text-button" onClick={() => setTarget({source:item.source,passage:item.id,token})}>원문 열기</button>
      {select && <button className="text-button" onClick={() => select(item)}>{chosen === item.id ? '선택됨' : '근거로 선택'}</button>}</header>
    <p><Highlight value={item.body} term={token || ''}/></p>
  </article>)}{target && <DocumentReader target={target} changed={changed} close={() => setTarget(undefined)}/>}</div>;
}

function Register({ initial, places, close, done }: {initial: FolderRef; places: FolderRef[]; close: () => void; done: (domain: string, folder: string, message: string) => void}) {
  const [mode,setMode] = useState<'file'|'folder'|'note'>('file');
  const [folder,setFolder] = useState(fullPath(initial));
  const [batch,setBatch] = useState(() => fromFiles([]));
  const [extension,setExtension] = useState('.txt');
  const [title,setTitle] = useState('');
  const [text,setText] = useState('');
  const [transfer,setTransfer] = useState<Progress>();
  const [errors,setErrors] = useState<string[]>([]);
  const busy = !!transfer;
  const parent = folderAt(folder);
  const ready = mode === 'note' ? title.trim() && text.trim() : batch.files.length || batch.folders.length;
  function append(next: Collected) {
    setErrors([]);
    setBatch(prev => ({files:[...prev.files,...next.files], folders:[...new Set([...prev.folders,...next.folders])],
      errors:[...prev.errors,...next.errors], skipped:[...prev.skipped,...next.skipped]}));
  }
  const drop = useDropZone(async (_: string, transfer: DataTransfer) => {
    if (busy || mode === 'note') return;
    setTransfer({stage:'폴더 읽는 중'});
    try {append(await collect(transfer));}
    catch (e) {setErrors([(e as Error).message]);}
    finally {setTransfer(undefined);}
  });
  async function submit() {
    setTransfer({stage:'저장 중'});
    try {
      if (mode === 'note') {
        const place = destination(parent,'');
        const result = await note(place.domain,title.trim().replace(/\.(txt|md)$/i,'')+extension,text,place.path);
        if (result.error) setErrors([result.error]);
        else done(place.domain,place.path,result.duplicate ? '같은 메모가 있습니다.' : '메모를 저장했습니다.');
        return;
      }
      const {saved,detail,errors} = await uploadCollection(batch,parent,places,setTransfer);
      const report = saved + '건 저장' + detail;
      const place = batch.files.every(f => !f.dir) && !batch.folders.length ? destination(parent,'') : parent;
      if (errors.length) setErrors([report,...errors]);
      else done(place.domain,place.path,report);
    } catch (e) {setErrors([(e as Error).message]);}
    finally {setTransfer(undefined);}
  }
  return <Modal open submitOnEnter title="파일 올리기" subtitle="접속 가능한 팀원 모두가 원본을 내려받을 수 있습니다. 숨긴 시트 등 공유할 수 없는 내용은 먼저 제거하세요." onClose={() => !busy && close()}
    footer={<div className="std-dialog-foot"><Transfer title="파일 올리는 중" value={transfer}/><span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>닫기</button>
      <button className="button-primary" onClick={submit} disabled={busy || !ready}>올리기</button></div>}>
    <fieldset className={'gov-form' + (drop.over ? ' lib-dropping' : '')} disabled={busy} {...drop.bind('upload','')}>
      <label className="wide">저장할 폴더<input list="gov-register-folders" maxLength={581} value={folder} placeholder="업무자료 /" onChange={e => setFolder(e.target.value)}/></label>
      <datalist id="gov-register-folders">{places.map(p => <option key={fullPath(p)} value={fullPath(p)}/>)}</datalist>
      <p className="wide gov-folder-hint">{parent.domain ? '업무자료 / ' + fullPath(parent) : '폴더는 업무자료 바로 아래에, 개별 파일과 메모는 일반 폴더에 저장합니다.'}</p>
      <div className="wide"><Segmented value={mode} label="자료 종류" onChange={next => {setMode(next); setErrors([]);}} options={[{id:'file',label:'파일'},{id:'folder',label:'폴더째 올리기'},{id:'note',label:'인터뷰 메모'}]}/></div>
      {mode !== 'note' ? <>
        <label className="wide lib-upload-zone"><span>{mode === 'file' ? '파일 선택 · 여러 개 가능' : '폴더 선택 · 하위 경로 유지'}</span>
          <span>여러 폴더와 파일을 여기에 끌어 놓거나 선택해서 추가하세요.</span>
          <input key={mode} type="file" multiple accept={UPLOAD_ACCEPT}
            ref={el => {if(el && mode === 'folder') el.setAttribute('webkitdirectory','');}}
            onChange={e => {append(fromFiles(Array.from(e.target.files ?? [])));e.target.value='';}}/></label>
        {(batch.files.length > 0 || batch.folders.length > 0) && <div className="wide lib-batch">
          <details className="gov-file-list"><summary>등록할 파일 {batch.files.length}개 · 폴더 {new Set([...batch.folders,...batch.files.map(f => f.dir).filter(Boolean)]).size}개</summary>
            {batch.folders.map(path => <p key={path}>{path}/</p>)}
            {batch.files.map(({file,dir},i) => <p key={i}>{[dir,file.name].filter(Boolean).join('/')}</p>)}</details>
          <button type="button" className="text-button" onClick={() => {setBatch(fromFiles([]));setErrors([]);}}>목록 비우기</button></div>}
        {!!batch.skipped.length && <p className="wide">지원하지 않는 형식 제외 · {skippedText(batch.skipped)}</p>}
        {!!batch.errors.length && <p className="wide std-error">{batch.errors.join(', ')}</p>}
        <p className="wide">Excel, PDF, CSV, TSV, TXT, MD는 글을 읽어 검색합니다. Word·PowerPoint·한글·구형 Excel·이미지와 스캔 PDF는 원본만 보관하며 검색·AI에서는 빠집니다. OCR은 실행하지 않습니다.</p>
      </> : <>
        <label><span>출처 · 파일 이름</span><input required value={title} maxLength={251} placeholder="예) 정비팀 1차 인터뷰" onChange={e => {
          setTitle(e.target.value);
          const suffix = /\.(txt|md)$/i.exec(e.target.value)?.[0];
          if (suffix) setExtension(suffix.toLowerCase());
        }}/></label>
        <label>저장 형식<select className="ui-select" value={extension} onChange={e => {setExtension(e.target.value);setTitle(title.replace(/\.(txt|md)$/i,''));}}>
          <option value=".txt">일반 메모 (.txt)</option><option value=".md">Markdown (.md)</option></select></label>
        <label className="wide"><span>인터뷰 내용</span><textarea required rows={8} placeholder={extension === '.md' ? '# 인터뷰 주제\n\n## 확인한 내용\n- 업무 규칙과 관련 컬럼' : '업무 메모를 입력하세요. 시스템.테이블.컬럼을 함께 적으면 사전에서 찾을 수 있습니다.'} maxLength={200000} value={text} onChange={e => setText(e.target.value)}/></label>
      </>}
      {errors.length > 0 && <div role="alert" className="std-error wide">{errors.map((m,i) => <p key={i}>{m}</p>)}</div>}
    </fieldset>
  </Modal>;
}

type Props = {route: WorkspaceRoute; active: boolean; onNavigate: (route: WorkspaceRoute) => void};
const SHEETS = ['xlsx','xlsm','csv','tsv'];

function size(bytes: number) {
  return !bytes ? '' : bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(bytes / 1024)) + ' KB';
}

function Glyph({format}: {format: string}) {
  return <span className={'ex-glyph' + (SHEETS.includes(format) ? ' is-sheet' : '')} aria-hidden="true">
    {SHEETS.includes(format) ? <FileSpreadsheet size={22} strokeWidth={1.6}/> : IMAGE_FORMATS.includes(format) ? <FileImage size={22} strokeWidth={1.6}/> : <FileText size={22} strokeWidth={1.6}/>}</span>;
}

const changed = new Intl.DateTimeFormat('ko-KR', {year:'2-digit', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false});
const when = (value: string) => {const date = new Date(value); return Number.isFinite(+date) ? changed.format(date) : '';};

export default function StandardsEvidence({route, active, onNavigate}: Props) {
  const catalog = useSources(active);
  const [domain, setDomain] = useState<string | null>(null);
  const [folder,setFolder] = useState('');
  const [query,setQuery] = useState('');
  const [deep,setDeep] = useState(false);
  const [selection,setSelection] = useState<number[]>([]);
  const [comparing,setComparing] = useState(false);
  const index = useMemo(() => new Map(catalog.sources.map(s => [s.id,s])),[catalog.sources]);
  const picked = selection.flatMap(id => index.get(id) ?? []);
  const ids = picked.map(s => s.id);
  const selected = new Set(ids);
  const paired = comparing && picked.length === 2 && !route.source;
  const [checkedFolders,setCheckedFolders] = useState<FolderRef[]>([]);
  function selectFiles(next: number[]) {
    setCheckedFolders([]);
    setSelection(next);
  }
  function check(file: Source, tree = false) {
    const checked = selected.has(file.id);
    return <input type="checkbox" className="lib-pick" checked={checked}
      aria-label={(tree ? '트리에서 ' : '') + file.title + ' 선택'}
      onChange={event => mark(file,event.nativeEvent as MouseEvent,true)}/>;
  }
  const [trace,setTrace] = useState<number>();
  const [analysis,setAnalysis] = useState<Source>();
  const [adding,setAdding] = useState(false);
  const [editing,setEditing] = useState<FolderEdit>();
  const [hits,setHits] = useState<Hit[]>();
  const [menu,setMenu] = useState<MenuAt>();
  const [moving,setMoving] = useState<Source[]>();
  const [deleting,setDeleting] = useState<Source[]>();
  const [folderMoving,setFolderMoving] = useState<FolderRef[]>();
  const [deletingFolder,setDeletingFolder] = useState<{folder:FolderRef; sources:number[]}>();
  const [renaming,setRenaming] = useState<FolderRef>();
  const [anchor,setAnchor] = useState<number>();
  const [clip,setClip] = useState<{mode:'copy'|'cut'; ids: number[]} | {mode:'cut'; folders: FolderRef[]}>();
  const [transfer,setTransfer] = useState<Progress>();
  const [error,setError] = useState('');
  const notify = (text: string) => { toast(text); };
  const warn = (text: string, hold = false) => { toast(text, {tone:'warn', hold}); };
  const target = paired ? {source:ids[0]} : route.source ? {source:route.source,passage:route.passage} : undefined;
  useEffect(() => {
    const item = catalog.sources.find(i => i.id === route.source);
    if (item) {setDomain(item.domain);setFolder(item.folder);}
  },[route.source,catalog.sources]);
  const current = domain === null ? (catalog.domains.length === 1 ? catalog.domains[0] : '') : catalog.domains.includes(domain) ? domain : '';
  const byDomain = useMemo(() => new Map(catalog.domains.map(d => [d,mapRows(d,catalog.sources,catalog.folders)])),[catalog.sources,catalog.folders]);
  const places = (d: string) => byDomain.get(d) ?? [];
  const rows = current ? places(current) : [];
  const here = rows.find(r => r.path === folder) ?? rows[0];
  const at = here?.path ?? '';
  const depth = at ? at.split('/').length : 0;
  const q = query.trim().toLowerCase();
  const subfolders = !current ? catalog.domains.map(d => places(d)[0]).sort((a,b) => a.name.localeCompare(b.name,'ko'))
    : rows.filter(r => r.depth === depth + 1 && (!at || r.path.startsWith(at + '/')));
  const documents = catalog.sources.filter(d => d.domain === current);
  const under = (s: Source) => !current || (s.domain === current && (!at || s.folder === at || s.folder.startsWith(at + '/')));
  const files = (q ? catalog.sources.filter(s => under(s) && (s.domain + '/' + s.folder + '/' + s.title).toLowerCase().includes(q))
    : deep && current ? documents.filter(under) : documents.filter(s => s.folder === at))
    .sort((a,b) => a.folder === b.folder ? a.title.localeCompare(b.title,'ko') : a.folder.localeCompare(b.folder,'ko'));
  const folders = deep && current ? [] : q ? subfolders.filter(r => r.name.toLowerCase().includes(q)) : subfolders;
  const sub = (s: Source) => q || deep ? (current ? (at ? s.folder.slice(at.length + 1) : s.folder) : [s.domain, s.folder].filter(Boolean).join('/')) : '';
  useEffect(() => {
    let live = true;
    setHits(undefined);setError('');
    if (!active || !current || !query.trim()) return;
    const timer = window.setTimeout(() => evidence(current,query).then(
      result => {if(live) setHits(result);},e => {if(live) setError(e.message);}),180);
    return () => {live=false;window.clearTimeout(timer);};
  }, [current,query,catalog.sources,active]);
  function close() {setAdding(false);catalog.reload();}
  function choose(d: string, path: string) {setDomain(d);setFolder(path);setQuery('');setDeep(false);setCheckedFolders([]);setAnchor(undefined);}
  function shaped(d: string, path: string, text: string) {
    const edit = editing;
    setEditing(undefined);catalog.reload();
    if (edit?.create) choose(edit.domain ? d : '', edit.path);
    else choose(d, path);
    notify(text);
  }
  async function dropped(place: DropTarget, transfer: DataTransfer) {
    const sources = draggedSources(transfer), dirs = draggedFolders(transfer);
    if (sources.length) {
      if (!place.domain) warn('옮길 폴더 위에 놓아 주세요.');
      else await carry('move',sources,place);
      return;
    }
    if (dirs.length) {await moveFoldersInto(dirs,place);return;}
    setTransfer({stage:'폴더 읽는 중'});
    try {
      const batch = await collect(transfer);
      if (!batch.files.length && !batch.folders.length) {
        warn(batch.errors[0] || '올릴 수 있는 파일이 없습니다. ' + skippedText(batch.skipped),true);
        return;
      }
      const {saved,detail,errors} = await uploadCollection(batch,place,allPlaces,setTransfer);
      catalog.reload();
      const target = !batch.folders.length && batch.files.every(f => !f.dir) ? destination(place,'') : place;
      choose(target.domain,target.path);
      const report = (placeText(target) || '업무자료') + '에 ' + saved + '건 올렸습니다' + detail;
      if (errors.length || batch.skipped.length) warn(report + (errors.length ? ' · 확인 ' + errors.length + '건 · ' + errors.slice(0,3).join(', ') : ''),true);
      else notify(report);
    } catch (e) {warn('끌어다 놓은 파일을 읽지 못했습니다. ' + (e as Error).message,true);}
    finally {setTransfer(undefined);}
  }
  const drop = useDropZone<DropTarget>(dropped);
  function openMenu(domain: string, row: MapRow | null, event: React.MouseEvent) {
    event.preventDefault();event.stopPropagation();
    const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
    const keyboard = !event.clientX && !event.clientY;
    const at = {x: keyboard ? box.left + 16 : event.clientX, y: keyboard ? box.bottom : event.clientY};
    if (!row) {
      setMenu({...at, title:'업무자료', items:[{label:'새 폴더', icon:<FolderPlus size={15}/>, run:() => setEditing({domain:'',path:'',note:'',count:0,create:true})}]});
      return;
    }
    const path = row.path, title = [domain,path].filter(Boolean).join(' / ');
    const edit = {domain,path,note:row.note,count:row.count};
    const folder = {domain,path};
    const group = folderGroup(folder);
    const count = group.length > 1 ? ' (' + group.length + '개)' : '';
    setMenu({...at, title, items:[
      {label:'새 하위 폴더', icon:<FolderPlus size={15}/>, run:() => setEditing({...edit,note:'',create:true})},
      {label:'여기에 파일 올리기', icon:<Upload size={15}/>, run:() => {choose(domain,path);setAdding(true);}},
      {label:'폴더 열기', icon:<FolderOpen size={15}/>, run:() => choose(domain,path)},
      {label:'설명 고치기', icon:<Pencil size={15}/>, run:() => setEditing(edit)},
      ...(clip ? [{label:'여기에 붙여넣기', icon:<ClipboardPaste size={15}/>, run:() => void paste(folder)}] : []),
      {label:'폴더 잘라내기' + count, icon:<Scissors size={15}/>, run:() => setClip({mode:'cut',folders:group})},
      {label:'다른 폴더로 옮기기' + count, icon:<MoveRight size={15}/>, run:() => setFolderMoving(group)},
      {label:'이름 바꾸기', icon:<Pencil size={15}/>, run:() => setRenaming(folder)},
      {label:'폴더 삭제', icon:<Trash2 size={15}/>, run:() => askTrash(folder)},
    ]});
  }
  function spot(event: React.MouseEvent) {
    event.preventDefault();event.stopPropagation();
    const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
    return !event.clientX && !event.clientY ? {x: box.left + 16, y: box.bottom} : {x: event.clientX, y: event.clientY};
  }
  function openFileMenu(file: Source, event: React.MouseEvent) {
    const items = selected.has(file.id) ? picked : [file];
    const count = items.length > 1 ? ' (' + items.length + '개)' : '';
    setMenu({...spot(event), title: items.length > 1 ? '파일 ' + items.length + '개' : file.title, items:[
      {label:'열기', icon:<FileText size={15}/>, run:() => onNavigate({page:'evidence',source:file.id})},
      {label:'복사' + count, icon:<Copy size={15}/>, run:() => setClip({mode:'copy',ids:items.map(f => f.id)})},
      {label:'잘라내기' + count, icon:<Scissors size={15}/>, run:() => setClip({mode:'cut',ids:items.map(f => f.id)})},
      ...(clip && current ? [{label:'붙여넣기', icon:<ClipboardPaste size={15}/>, run:() => void pasteHere()}] : []),
      {label:'다른 폴더로 옮기기' + count, icon:<MoveRight size={15}/>, run:() => setMoving(items)},
      {label:'지우기' + count, icon:<Trash2 size={15}/>, run:() => setDeleting(items)},
    ]});
  }
  const sourceOf = (id:number) => index.get(id);
  const dragOf = (id:number) => dragSources(selected.has(id) ? ids : [id]);
  const allPlaces: FolderRef[] = catalog.domains.flatMap(d => places(d).map(r => ({domain:d,path:r.path})));
  const folderGroup = (f:FolderRef) => checkedFolders.some(p => fullPath(p) === fullPath(f)) ? checkedFolders : [f];
  const folderDrag = (f:FolderRef) => dragFolders(folderGroup(f));
  function askTrash(folder:FolderRef) {
    const sources = catalog.sources.filter(s => inside({domain:s.domain,path:s.folder},folder)).map(s => s.id);
    setDeletingFolder({folder,sources});
  }
  async function carry(mode: 'move' | 'copy', ids: number[], place: FolderRef) {
    const items = ids.flatMap(id => sourceOf(id) ?? []);
    const where = placeText(place), target = mode === 'move' ? where + '(으)로' : where + '에', verb = mode === 'move' ? '옮겼습니다' : '복사했습니다';
    let done = 0, same = 0;
    const failed: string[] = [], retry: number[] = [];
    for (const [i,file] of items.entries()) {
      if (items.length > 1) setTransfer({stage:(mode === 'move' ? '옮기는 중 ' : '복사 중 ') + (i+1) + ' / ' + items.length + ' · ' + file.title});
      try {
        const result = mode === 'move' ? await moveSource(file.id,place.domain,place.path) : await copySource(file.id,place.domain,place.path);
        if ('moved' in result && !result.moved) same++; else done++;
      } catch (e) {retry.push(file.id);failed.push(file.title + ' · ' + (e as Error).message);}
    }
    setTransfer(undefined);catalog.reload();selectFiles(retry);
    const head = !done && !same ? '파일을 ' + (mode === 'move' ? '옮기지' : '복사하지') + ' 못했습니다'
      : !done ? (items.length === 1 ? items[0].title + ' 파일은' : '선택한 파일은') + ' 이미 ' + where + '에 있습니다'
      : items.length === 1 && !same && !failed.length ? items[0].title + ' 파일을 ' + target + ' ' + verb
      : '파일 ' + done + '개를 ' + target + ' ' + verb + (same ? ' · 이미 있던 ' + same + '개 제외' : '');
    const report = head + (failed.length ? ' · 실패 ' + failed.length + '건: ' + failed.slice(0,3).join(', ') : '') + '.';
    if (failed.length || !done && !same) warn(report, true); else if (!done) toast(report, {tone:'info'}); else toast(report);
  }
  async function erase(items: Source[]) {
    let done = 0;
    const failed: string[] = [], retry: number[] = [];
    for (const file of items) {
      try {await removeSource(file.id,file.digest);done++;} catch (e) {retry.push(file.id);failed.push(file.title + ' · ' + (e as Error).message);}
    }
    catalog.reload();selectFiles(retry);
    const report = (items.length === 1 && !failed.length ? items[0].title + ' 파일을 지웠습니다' : '파일 ' + done + '개를 지웠습니다')
      + (failed.length ? ' · 실패 ' + failed.length + '건: ' + failed.slice(0,3).join(', ') : '') + '.';
    if (failed.length) warn(report, true); else toast(report);
  }
  async function shift(from: FolderRef, to: FolderRef, text: string) {
    const result = await moveFolder(from.domain,from.path,to.domain,to.path);
    catalog.reload();setCheckedFolders([]);
    if (result.moved && current === from.domain && (!from.path || at === from.path || at.startsWith(from.path + '/'))) choose(to.domain,to.path + at.slice(from.path.length));
    if (result.moved) notify(text); else toast(placeText(from) + ' 폴더는 이미 그 위치에 있습니다.', {tone:'info'});
  }
  async function moveFoldersInto(group: FolderRef[], parent: FolderRef) {
    if (group.some(f => inside(parent,f))) {warn('폴더를 자기 아래로 옮길 수 없습니다.');return;}
    const failed: string[] = [];
    let moved = 0;
    for (const from of group) {
      const to = destination(parent,fullPath(from).split('/').pop()!);
      try {
        const result = await moveFolder(from.domain,from.path,to.domain,to.path);
        if (!result.moved) continue;
        moved++;
        if (inside({domain:current,path:at},from)) {
          const next = folderAt(fullPath(to) + fullPath({domain:current,path:at}).slice(fullPath(from).length));
          choose(next.domain,next.path);
        }
      } catch (e) {failed.push(fullPath(from) + ' · ' + (e as Error).message);}
    }
    catalog.reload();setCheckedFolders([]);
    if (failed.length) warn('폴더 ' + moved + '개 이동 · 실패 ' + failed.length + '개 · ' + failed.slice(0,3).join(', '),true);
    else if (moved) notify('폴더 ' + moved + '개를 ' + (placeText(parent) || '업무자료') + '(으)로 옮겼습니다.');
    else toast('이미 같은 위치에 있습니다.',{tone:'info'});
  }
  const pasteHere = () => paste({domain:current,path:at});
  async function paste(place: FolderRef) {
    if (!clip) return;
    if ('folders' in clip) await moveFoldersInto(clip.folders,place);
    else await carry(clip.mode === 'cut' ? 'move' : 'copy',clip.ids,place);
    if (clip.mode === 'cut') setClip(undefined);
  }
  function mark(file: Source, event: Pick<MouseEvent,'shiftKey'|'metaKey'|'ctrlKey'>, toggle=false) {
    const index = files.findIndex(f => f.id === file.id), from = files.findIndex(f => f.id === anchor);
    if (event.shiftKey && from >= 0 && index >= 0) selectFiles(files.slice(Math.min(from,index),Math.max(from,index) + 1).map(f => f.id));
    else {
      selectFiles(toggle || event.metaKey || event.ctrlKey ? (selected.has(file.id) ? ids.filter(id => id !== file.id) : [...ids,file.id]) : [file.id]);
      setAnchor(file.id);
    }
  }
  function shortcuts(event: React.KeyboardEvent<HTMLElement>) {
    const target = event.target as HTMLElement;
    if (!event.currentTarget.contains(target) || target.closest('input:not([type=checkbox]),textarea,select,[contenteditable]') || window.getSelection()?.toString()) return;
    const mod = event.ctrlKey || event.metaKey, key = event.key.toLowerCase();
    const focused = sourceOf(Number(target.closest('[data-source]')?.getAttribute('data-source')));
    const picks = picked.length ? picked : focused && !checkedFolders.length ? [focused] : [];
    if (mod && key === 'a' && (files.length || folders.length)) {
      event.preventDefault();
      if (files.length) selectFiles(files.map(f => f.id));
      else {setSelection([]);setCheckedFolders(folderRows);}
    }
    else if (mod && key === 'x' && checkedFolders.length) {event.preventDefault();setClip({mode:'cut',folders:checkedFolders});}
    else if (event.key === 'Delete' && checkedFolders.length === 1) {event.preventDefault();askTrash(checkedFolders[0]);}
    else if (mod && (key === 'c' || key === 'x') && picks.length) {event.preventDefault();setClip({mode:key === 'c' ? 'copy' : 'cut',ids:picks.map(f => f.id)});}
    else if (mod && key === 'v' && clip && (current || 'folders' in clip)) {event.preventDefault();void pasteHere();}
    else if (picks.length && (event.key === 'Delete' || (mod && (key === 'd' || key === 'backspace')))) {event.preventDefault();setDeleting(picks);}
    else if (event.key === 'Escape' && (clip || ids.length || checkedFolders.length)) {if (clip) setClip(undefined);else selectFiles([]);}
  }
  const crumbs = current ? [{label:current, path:''}, ...(at ? at.split('/').map((name,i,all) => ({label:name, path:all.slice(0,i+1).join('/')})) : [])] : [];
  const where = [current, at].filter(Boolean).join(' / ');
  const empty = catalog.loaded && !catalog.domains.length;
  const folderRows = folders.map(r => ({domain:current || r.name,path:r.path}));
  const visibleSelected = files.filter(file => selected.has(file.id)).length;
  const allSelected = files.length > 0 && visibleSelected === files.length;
  const parent = folderAt(fullPath({domain:current,path:at}).split('/').slice(0,-1).join('/'));
  return <div className="std-page">
    <Transfer title="업무 자료 처리 중" value={transfer}/>
    {(catalog.error || error) && <p className="std-error" role="alert">{catalog.error || error}</p>}
    <AskDocuments key={current} domain={current} connected={catalog.connected} changed={catalog.reload}/>
    <SourceProgress catalog={catalog} compact/>
    <div className={empty ? '' : 'lib-shell'} onKeyDown={shortcuts}>
    {!empty && <LibraryTree domains={catalog.domains} folders={catalog.folders} sources={catalog.sources} current={current} at={at}
      choose={choose} open={(file,event) => event.ctrlKey || event.metaKey || event.shiftKey ? mark(file,event,true) : onNavigate({page:'evidence',source:file.id})} check={file => check(file,true)}
      menu={openMenu} fileMenu={openFileMenu} drag={dragOf} folderDrag={folderDrag} drop={drop} create={() => setEditing({domain:current,path:at,note:'',count:0,create:true})}/>}
    <section className={'fi-root std-library' + (drop.over === 'here' ? ' is-drop' : '')} aria-label="업무 자료 폴더"
      {...drop.bind('here',{domain:current,path:at})}>
      <div className="fi-where">
        <HardDrive size={16} aria-hidden="true"/>
        <code title={catalog.root}>{catalog.root?.split(/[\\/]/).slice(-2).join(' / ') || '업무자료'}</code>
        <span className="fi-setting" data-tip="기준 폴더는 .env의 DOCOPS_STANDARDS_ROOT로 정합니다(비우면 프로젝트의 samples/standards). 바꾼 뒤 run을 다시 실행하세요. 탐색기에서 넣거나 지운 파일은 새로고침하면 반영됩니다.">
          <Info size={14} aria-hidden="true"/>기준 폴더 · 탐색기와 같은 파일</span>
      </div>
      <div className="fi-tools">
        <nav className="fi-crumbs" aria-label="현재 위치">
          <button {...drop.bind('root',{domain:'',path:''})} data-drop={drop.over === 'root' || undefined} onClick={() => choose('', '')} aria-current={!current ? 'location' : undefined}>업무자료</button>
          {crumbs.map((c,i) => <span key={c.path + i}><ChevronRight size={14} aria-hidden="true"/>
            <button {...drop.bind('crumb:'+c.path,{domain:current,path:c.path})} data-drop={drop.over === 'crumb:'+c.path || undefined} onClick={() => choose(current, c.path)} aria-current={i === crumbs.length - 1 ? 'location' : undefined}>{c.label}</button></span>)}
        </nav>
        <div className="fi-row-tools">
          <label className="fi-search"><Search size={15} aria-hidden="true"/><input aria-label="자료 검색" maxLength={250} value={query}
            placeholder={current ? '이 폴더 아래 이름·본문 검색' : '파일 이름 검색'} onChange={e => setQuery(e.target.value)}/>
            {query && <button type="button" onClick={() => setQuery('')} aria-label="검색어 지우기"><X size={14}/></button>}</label>
          {current && <label className="fi-check"><input type="checkbox" checked={deep} onChange={e => setDeep(e.target.checked)}/>하위 폴더 포함</label>}
          <button type="button" className="fi-icon" aria-label="자료 새로고침" data-tip="폴더를 다시 읽고 검색에 반영하지 못한 파일도 다시 시도합니다." onClick={catalog.retry}><RefreshCw size={15}/></button>
          <button type="button" className="button-secondary lib-btn" onClick={() => setEditing({domain:current,path:at,note:'',count:0,create:true})}>
            <FolderPlus size={15} aria-hidden="true"/>새 폴더</button>
          <button type="button" className="fi-primary" onClick={() => setAdding(true)}><Upload size={15} aria-hidden="true"/>파일 올리기</button>
        </div>
      </div>
      {current && <div className="lib-note">
        <span className={here?.note ? '' : 'is-empty'}>{here?.note || '이 폴더에 넣을 자료를 한 줄로 적어 두면 AI가 근거를 읽을 때 함께 봅니다.'}</span>
        <button className="text-button" onClick={() => setEditing({domain:current,path:at,note:here?.note ?? '',count:here?.count ?? 0})}>
          <Pencil size={13}/>{here?.note ? '설명 고치기' : '설명 적기'}</button>
        <button className="fi-icon" aria-label="현재 폴더 삭제" data-tip="폴더 삭제" onClick={() => askTrash({domain:current,path:at})}><Trash2 size={15}/></button>
      </div>}
      {!current && <div className="lib-note">여러 폴더를 한 번에 끌어 놓으세요. 개별 파일은 일반 폴더에 저장됩니다.</div>}
      {(picked.length > 0 || checkedFolders.length > 0 || clip) && <div className="lib-bar" role="group" aria-label="선택한 자료">
        {picked.length > 0 && <>
          <b>{picked.length}개 선택</b>
          {visibleSelected < picked.length && <span>현재 목록 밖 {picked.length - visibleSelected}개 포함</span>}
          <button className="text-button" onClick={() => setMoving(picked)}><MoveRight size={14}/>옮기기</button>
          <button className="text-button" onClick={() => setClip({mode:'copy',ids})}><Copy size={14}/>복사</button>
          <button className="text-button" onClick={() => setClip({mode:'cut',ids})}><Scissors size={14}/>잘라내기</button>
          <button className="text-button" onClick={() => setDeleting(picked)}><Trash2 size={14}/>지우기</button></>}
        {checkedFolders.length > 0 && <>
          <b>폴더 {checkedFolders.length}개 선택</b>
          <button className="text-button" onClick={() => setFolderMoving(checkedFolders)}><MoveRight size={14}/>옮기기</button>
          <button className="text-button" onClick={() => setClip({mode:'cut',folders:checkedFolders})}><Scissors size={14}/>잘라내기</button>
          {checkedFolders.length === 1 && <button className="text-button" onClick={() => askTrash(checkedFolders[0])}><Trash2 size={14}/>폴더 삭제</button>}</>}
        {!!(picked.length || checkedFolders.length) && <button className="text-button" onClick={() => selectFiles([])}>선택 해제</button>}
        <span className="std-spacer"/>
        {clip && <>
          <span role="status">{'folders' in clip ? '잘라낸 폴더 ' + clip.folders.length + '개' : (clip.mode === 'cut' ? '잘라낸' : '복사한') + ' 파일 ' + clip.ids.length + '개'}</span>
          <button className="button-secondary lib-btn" disabled={!current && 'ids' in clip} onClick={() => void pasteHere()}><ClipboardPaste size={14}/>여기에 붙여넣기</button>
          <button className="text-button" onClick={() => setClip(undefined)}>비우기</button></>}
      </div>}
      {picked.length > 0 && picked.length <= 2 && <div className="lib-compare" data-count={picked.length} role="group" aria-label="문서 비교">
        <div className="lib-pair" aria-live="polite">
          {picked.map((file,index) => <span key={file.id}>
            {index === 1 && <button className="button-quiet" aria-label="기준과 비교 순서 바꾸기" title="좌우 바꾸기" onClick={() => setSelection([ids[1],ids[0]])}><ArrowLeftRight size={15}/></button>}
            <button className="lib-chip" title={[file.domain,file.folder,file.title].filter(Boolean).join('/')}
              aria-label={file.title+' 선택 해제'} onClick={() => setSelection(ids.filter(id => id !== file.id))}>
              <b>{index ? '비교' : '기준'}</b><span>{file.title}</span><X size={14}/></button>
          </span>)}
          {picked.length === 1 && <span>다른 폴더에서도 한 개 더 고를 수 있어요.</span>}
        </div>
        <button className="button-primary" aria-label="나란히 보기" disabled={picked.length !== 2} onClick={() => setComparing(true)}>
          <Columns2 size={16}/>나란히 보기</button>
      </div>}
      {empty ? <div className="fi-empty"><Folder size={26} strokeWidth={1.5} aria-hidden="true"/><h3>같은 업무의 문서를 함께 올리세요</h3>
        <p>원천 정의서와 인터뷰에 같은 컬럼명이 있으면 서로 오가며 확인할 수 있습니다.</p>
        <p>폴더를 선택하면 하위 폴더 구조를 유지합니다. 메모는 직접 적어도 됩니다.</p>
        <FolderGuide initial="" create={() => setEditing({domain:'',path:'',note:'',count:0,create:true})} done={(d,text) => {catalog.reload();choose(d,'');notify(text);}}/>
      </div> : <div className="fi-list">
        <div className="fi-head fi-grid"><span className="fi-name">
          {!!files.length && <input type="checkbox" className="lib-pick" aria-label="목록 파일 전체 선택" checked={allSelected}
            ref={el => {if(el) el.indeterminate = !allSelected && !!visibleSelected;}}
            onChange={() => selectFiles(allSelected ? [] : files.map(f => f.id))}/>}
          이름<HelpTip text="체크 또는 Ctrl·⌘ 클릭으로 여러 개를 고르고 Shift 클릭으로 범위를 선택하세요. 파일 두 개를 고르면 나란히 볼 수 있습니다."/></span>
          <span>크기</span><span>상태</span><span/></div>
        {current && !deep && !q && <button type="button" className={'fi-folder fi-grid' + (drop.over === 'up' ? ' is-drop' : '')}
          {...drop.bind('up',parent)} onClick={() => choose(parent.domain,parent.path)}>
          <span className="fi-name"><ArrowUp size={16} aria-hidden="true"/><b>상위 폴더</b></span><span/><span/><span/></button>}
        {folders.map((r,i) => {
          const ref = folderRows[i], key = fullPath(ref);
          const checked = checkedFolders.some(f => fullPath(f) === key);
          function toggle() {
            setSelection([]);
            setCheckedFolders(checked ? checkedFolders.filter(f => fullPath(f) !== key) : [...checkedFolders,ref]);
          }
          return <div key={'folder:'+key} className={'lib-folder-row' + (checked ? ' is-marked' : '') + (drop.over === 'row:'+key ? ' is-drop' : '')}
            onContextMenu={event => openMenu(ref.domain,r,event)} {...drop.bind('row:'+key,ref)}>
            <input type="checkbox" className="lib-pick" aria-label={r.name+' 폴더 선택'} checked={checked} onChange={toggle}/>
            <button type="button" className="fi-folder fi-grid" aria-label={'폴더 ' + r.name} {...folderDrag(ref)}
              onClick={e => e.ctrlKey || e.metaKey ? toggle() : choose(ref.domain,ref.path)}>
              <span className="fi-name"><Folder size={16} aria-hidden="true"/><span><b>{r.name}</b><small className={r.note ? '' : 'is-empty'}>{r.note || '설명 없음'}</small></span></span>
              <span className="fi-size">{r.count ? '자료 ' + r.count + '건' : '비어 있음'}</span>
              <span/><span className="fi-open">열기<ChevronRight size={14} aria-hidden="true"/></span></button>
            <button type="button" className="fi-icon" aria-label={r.name+' 폴더 더보기'} data-tip="이름 바꾸기·옮기기·삭제" onClick={e => openMenu(ref.domain,r,e)}><MoreHorizontal size={15}/></button>
          </div>;
        })}
        {files.map(s => <div key={s.id} className={'fi-file fi-grid' + (selected.has(s.id) ? ' is-marked' : '') + (clip && 'ids' in clip && clip.mode === 'cut' && clip.ids.includes(s.id) ? ' is-cut' : '')}
          data-source={s.id} tabIndex={-1}
          onClick={event => {if (!(event.target as HTMLElement).closest('button,input')) mark(s,event);}} onContextMenu={event => openFileMenu(s,event)} {...dragOf(s.id)}>
          <span className="fi-name">{check(s)}<Glyph format={s.format}/><span>
            <button className="lib-name" onClick={e => e.ctrlKey || e.metaKey || e.shiftKey ? mark(s,e) : onNavigate({page:'evidence',source:s.id})} aria-label={s.title} title={s.title}>{s.title}</button>
            <small>{sub(s) && <>{sub(s)} · </>}#{s.id}{when(s.created) && ' · ' + when(s.created)}</small></span></span>
          <span className="fi-size">{s.format.toUpperCase()}{s.bytes ? ' · ' + size(s.bytes) : ''}</span>
          <span className="fi-states">
            {s.error ? <span className="fi-state is-warn" tabIndex={0}
              data-tip={'검색·AI에 본문을 반영하지 못했습니다. ' + (s.error.includes('DRM') ? '사전 PC에서 파일 열람 권한을 확인하고 자료 새로고침을 눌러 주세요.' : s.error)}>
              <CircleAlert size={12} aria-hidden="true"/>검색 미반영</span>
              : s.size ? <span className="fi-state is-indexed" data-tip={'본문 ' + s.size.toLocaleString() + '자를 검색과 AI 근거로 사용할 수 있습니다.'}>검색 가능</span>
              : <span className="fi-state is-off" data-tip="글자 층이 없어 검색·AI에서 빠집니다. 원본은 볼 수 있습니다.">원본만</span>}
            {!!s.links && <span className="fi-state is-known"><Link2 size={12} aria-hidden="true"/>연결 {s.links}건</span>}
          </span>
          <span className="lib-go"><button className="rel-launch" aria-label={s.title+' 관련 용어'} onClick={() => setTrace(s.id)}><Network size={15}/>관련 용어</button>
            <button className="gov-analyze" aria-label={s.title + ' AI 분석'} disabled={!!s.error} onClick={() => setAnalysis(s)}><Sparkles size={15}/>AI 분석</button>
            <button className="fi-icon" aria-label={s.title + ' 더보기'} data-tip="복사·옮기기·지우기" onClick={event => openFileMenu(s,event)}><MoreHorizontal size={15}/></button></span>
        </div>)}
        {!folders.length && !files.length && <div className="fi-placeholder lib-empty">
          <span>{q ? '이름이 맞는 항목이 없습니다.' : !current ? '폴더가 없습니다.' : at ? '빈 폴더입니다.' + (here?.note ? ' 넣을 자료: ' + here.note : '') : '아직 자료가 없습니다.'}</span>
          {!q && current && <button type="button" className="button-secondary lib-btn" onClick={() => setAdding(true)}><Upload size={15}/>{at ? '이 폴더에 파일 올리기' : '파일 올리기'}</button>}
        </div>}
      </div>}
    </section>
    </div>
    {active && trace && <RelationExplorer start={{kind:'source',line:trace}} close={() => {setTrace(undefined);catalog.reload();}}/>}
    {hits && <section className="ex-hits"><h3 className="gov-hits-title">본문 검색 <small>{where} 아래 · 최대 20개 구간</small></h3>
      {hits.length ? <Passages items={hits} token={query} changed={catalog.reload}/> : <p className="std-none">일치하는 본문이 없습니다. 두 글자 이상 입력하세요.</p>}</section>}
    {active && target && !trace && <DocumentReader onExplore={setTrace} key={paired ? 'pair' : target.source + '-' + target.passage} target={target}
      compareWith={paired ? {source:ids[1]} : undefined}
      onCompare={paired ? setSelection : undefined}
      close={() => paired ? setComparing(false) : onNavigate({page:'evidence'})} changed={catalog.reload}/>}
    {active && analysis && <SourceAnalysis doc={analysis} connected={catalog.connected} changed={catalog.reload}
      others={documents.filter(d => d.id !== analysis.id && d.size).length} close={() => setAnalysis(undefined)}/>}
    {menu && <TreeMenu menu={menu} close={() => setMenu(undefined)}/>}
    {moving && <PlaceDialog title="다른 폴더로 옮기기" action="옮기기" places={allPlaces}
      subtitle={moving.length > 1 ? '파일 ' + moving.length + '개' : moving[0].title + ' · 지금 ' + placeText({domain:moving[0].domain,path:moving[0].folder})}
      here={moving.length === 1 ? {domain:moving[0].domain,path:moving[0].folder} : undefined} close={() => setMoving(undefined)}
      pick={async place => {const ids = moving.map(f => f.id);setMoving(undefined);await carry('move',ids,place);}}/>}
    {deleting && <DeleteDialog files={deleting} close={() => setDeleting(undefined)} confirm={async () => {await erase(deleting);setDeleting(undefined);}}/>}
    {deletingFolder && <FolderTrashDialog folder={deletingFolder.folder} count={deletingFolder.sources.length}
      close={() => setDeletingFolder(undefined)} confirm={async () => {
        const {folder,sources} = deletingFolder;
        await trashFolder(folder.domain,folder.path,sources);
        setDeletingFolder(undefined);setCheckedFolders([]);setClip(undefined);
        setSelection(ids.filter(id => !sources.includes(id)));
        if (inside({domain:current,path:at},folder)) {
          const next = folderAt(fullPath(folder).split('/').slice(0,-1).join('/'));
          choose(next.domain,next.path);
        }
        catalog.reload();notify(fullPath(folder) + ' 폴더를 휴지통으로 옮겼습니다.');
      }}/>}
    {folderMoving && <PlaceDialog title="폴더 옮기기" action="옮기기" subtitle={folderMoving.map(placeText).join(', ')}
      places={[{domain:'',path:''},...allPlaces].filter(place => !folderMoving.some(f => inside(place,f)))}
      here={folderAt(fullPath(folderMoving[0]).split('/').slice(0,-1).join('/'))} close={() => setFolderMoving(undefined)}
      pick={async place => {await moveFoldersInto(folderMoving,place);setFolderMoving(undefined);}}/>}
    {renaming && <RenameDialog title="폴더 이름 바꾸기"  subtitle={placeText(renaming)}
      initial={renaming.path ? renaming.path.split('/').pop()! : renaming.domain} close={() => setRenaming(undefined)}
      save={async name => {
        const parent = renaming.path.split('/').slice(0,-1);
        await shift(renaming,renaming.path ? {domain:renaming.domain,path:[...parent,name].join('/')} : {domain:name,path:''},
          placeText(renaming) + ' 이름을 ' + name + '(으)로 바꿨습니다.');
        setRenaming(undefined);
      }}/>}
    {editing && <FolderEditor edit={editing} close={() => setEditing(undefined)} done={shaped}/>}
    {adding && <Register initial={{domain:current,path:at}} places={allPlaces} close={close} done={(d,f,m) => {
      choose(d,f.split('/').map(v => v.trim()).filter(Boolean).join('/'));notify(m);close();
    }}/>}
  </div>;
}
