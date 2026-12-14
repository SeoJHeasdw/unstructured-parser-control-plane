import { useEffect, useState } from 'react';
import { ArrowRight, Files, FileSpreadsheet, FileText, Folder, FolderOpen, Link2, Plus, RefreshCw, Search } from 'lucide-react';
import { Modal, Segmented } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { evidence, sources, upload, note } from './governance';
import type { Source, Hit, SourceTarget } from './governance';
import { savedAt } from './api';
import DocumentReader, {Highlight, matchAt} from './DocumentReader';
import './standards.css';

export function useSources(active: boolean) {
  const [catalog, setCatalog] = useState<{sources: Source[]; connected: boolean}>({sources:[], connected:false});
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    if (!active) return;
    let live = true;
    sources().then(result => {
      if (live) {if (Array.isArray(result.sources)) setCatalog(result); setError('');}
    }, e => {if (live) setError(e.message);});
    return () => {live = false;};
  }, [active, refresh]);
  return {...catalog, domains: Array.from(new Set(catalog.sources.map(i => i.domain))), error, reload: () => setRefresh(v => v+1)};
}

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

function Register({ domains, initial, path, close, done }: {path: string; domains: string[]; initial: string; close: () => void; done: (domain: string, folder: string, message: string) => void}) {
  const [mode, setMode] = useState<'file'|'folder'|'note'>('file');
  const [folder,setFolder] = useState(path);
  const [domain, setDomain] = useState(initial);
  const [files, setFiles] = useState<File[]>([]);
  const [title, setTitle] = useState('');
  const [text, setText] = useState('');
  const [progress, setProgress] = useState('');
  const [errors, setErrors] = useState<string[]>([]);
  const busy = !!progress;
  async function submit() {
    const items = mode !== 'note' ? files : [null];
    const failed: string[] = [];
    let duplicates = 0, empty = 0;
    for (const [index,file] of items.entries()) {
      setProgress((index + 1) + ' / ' + items.length + ' 읽는 중');
      try {
        const relative = file?.webkitRelativePath?.split('/').slice(0,-1).join('/');
        const result = file ? await upload(domain.trim(), file, [folder.trim(),relative].filter(Boolean).join('/')) : await note(domain.trim(), title.trim(), text, folder.trim());
        if (result.duplicate) duplicates++;
        empty += result.empty;
      } catch (e) { failed.push((file?.name ?? title) + ' · ' + (e as Error).message); }
    }
    setProgress('');
    const success = items.length - failed.length;
    const report = (success - duplicates) + '건 등록 · 중복 ' + duplicates + '건 제외' + (empty ? ' · 글자가 없는 쪽 또는 구간 ' + empty + '곳은 원본만 보관' : '');
    if (failed.length) setErrors([report, ...failed]);
    else done(domain.trim(), folder.trim(), report);
  }
  return <Modal open title="업무 자료 등록" subtitle="접속 가능한 팀원 모두가 원본을 내려받을 수 있습니다. 숨긴 시트 등 공유할 수 없는 내용은 먼저 제거하세요." onClose={() => !busy && close()}
    footer={<div className="std-dialog-foot"><span role="status">{progress}</span><span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>닫기</button>
      <button className="button-primary" onClick={submit} disabled={busy || !domain.trim() || (mode !== 'note' ? !files.length : !title.trim() || !text.trim())}>자료 등록</button></div>}>
    <fieldset className="gov-form" disabled={busy}>
      <label>업무 영역<input list="gov-domains" maxLength={80} value={domain} placeholder="기존 영역을 고르거나 새로 입력하세요" onChange={e => setDomain(e.target.value)}/></label>
      <label>저장할 폴더<input maxLength={500} value={folder} placeholder="예: 원천/정의서 (비우면 최상위)" onChange={e => setFolder(e.target.value)}/></label>
      <datalist id="gov-domains">{domains.map(d => <option key={d} value={d}/>)}</datalist>
      <div className="wide"><Segmented value={mode} label="자료 종류" onChange={next => {setMode(next); setFiles([]);}} options={[{id:'file',label:'파일'},{id:'folder',label:'폴더째 올리기'},{id:'note',label:'인터뷰 메모'}]}/></div>
      {mode !== 'note' ? <>
        <label className="wide">{mode === 'file' ? '파일 선택 · 여러 개 가능' : '폴더 선택 · 하위 경로 유지'}
          <input key={mode} type="file" multiple accept=".xlsx,.xlsm,.pdf,.txt,.md,.csv,.tsv"
            ref={el => {if(el && mode === 'folder') el.setAttribute('webkitdirectory','');}}
            onChange={e => setFiles(Array.from(e.target.files ?? []).filter(f => !f.name.startsWith('~$') && !f.name.startsWith('.')
              && /\.(xlsx|xlsm|pdf|txt|md|csv|tsv)$/i.test(f.name) && !f.webkitRelativePath?.split('/').some(s => s.startsWith('.'))))}/></label>
        <p className="wide">Excel, PDF, CSV, TSV, TXT, MD만 등록합니다. 파일당 최대 50MB입니다. 보이는 시트와 PDF 글자 층을 검색합니다. 스캔 PDF는 원본만 보관하며 OCR은 실행하지 않습니다.</p>
        {files.length > 0 && <details className="wide gov-file-list"><summary>등록할 파일 {files.length}개 확인</summary>{files.map((f,i) => <p key={i}>{f.webkitRelativePath || f.name}</p>)}</details>}
      </> : <>
        <label className="wide">출처<input value={title} maxLength={255} placeholder="회의 이름, 날짜 또는 문서명" onChange={e => setTitle(e.target.value)}/></label>
        <label className="wide">인터뷰 내용<textarea rows={7} maxLength={200000} value={text} onChange={e => setText(e.target.value)}/></label>
      </>}
      {errors.length > 0 && <div role="alert" className="std-error wide">{errors.map((m,i) => <p key={i}>{m}</p>)}</div>}
    </fieldset>
  </Modal>;
}

type Props = {route: WorkspaceRoute; active: boolean; onNavigate: (route: WorkspaceRoute) => void};
export default function StandardsEvidence({route, active, onNavigate}: Props) {
  const catalog = useSources(active);
  const [domain, setDomain] = useState('');
  const [folder,setFolder] = useState('');
  const [query,setQuery] = useState('');
  const [adding,setAdding] = useState(false);
  const [hits,setHits] = useState<Hit[]>();
  const [error,setError] = useState('');
  const [message,setMessage] = useState('');
  const target = route.source ? {source:route.source,passage:route.passage} : undefined;
  useEffect(() => {
    const item = catalog.sources.find(i => i.id === route.source);
    if (item) {setDomain(item.domain);setFolder(item.folder);}
  },[route.source,catalog.sources]);
  const current = domain || catalog.domains[0] || '';
  const documents = catalog.sources.filter(d => d.domain === current);
  const paths = new Map<string,number>();
  for (const doc of documents) {
    let path = '';
    for (const part of doc.folder?.split('/').filter(Boolean) ?? []) {
      path = path ? path+'/'+part : part;
      paths.set(path,(paths.get(path) || 0)+1);
    }
  }
  const folders = Array.from(paths.keys()).sort((a,b) => a.localeCompare(b,'ko'));
  const matches = documents.filter(d => (!folder || d.folder === folder || d.folder.startsWith(folder+'/')) &&
    (d.folder+'/'+d.title).toLowerCase().includes(query.trim().toLowerCase()));
  useEffect(() => {
    let live = true;
    setHits(undefined);setError('');
    if (!active || !current || !query.trim()) return;
    const timer = window.setTimeout(() => evidence(current,query).then(
      result => {if(live) setHits(result);},e => {if(live) setError(e.message);}),180);
    return () => {live=false;window.clearTimeout(timer);};
  }, [current,query,catalog.sources,active]);
  function close() {setAdding(false);catalog.reload();}
  function choose(d: string, path: string) {setDomain(d);setFolder(path);setQuery('');setMessage('');}
  return <div className="std-page">
    {message && <p className="gov-success" role="status">{message}</p>}
    {(catalog.error || error) && <p className="std-error" role="alert">{catalog.error || error}</p>}
    <section className="panel gov-panel">
      <div className="gov-bar">
        <h2>공유 자료실 <small>{catalog.sources.length}건</small></h2>
        <span className="std-spacer"/>
        <WorkspaceLink className="text-button" to={{page:'mapping'}} onNavigate={onNavigate}>컬럼 설계로 이동 <ArrowRight size={14}/></WorkspaceLink>
        <button aria-label="자료 새로고침" className="button-quiet" onClick={catalog.reload}><RefreshCw size={15}/></button>
        <button className="button-primary" onClick={() => setAdding(true)}><Plus size={16}/>자료 등록</button>
      </div>
      {catalog.sources.length === 0 ? <div className="gov-empty"><Files size={30}/><h3>같은 업무의 문서를 함께 올리세요</h3>
        <p>원천 정의서와 인터뷰에 같은 컬럼명이 있으면 서로 오가며 확인할 수 있습니다.</p>
        <p>폴더를 선택하면 하위 폴더 구조를 유지합니다. 메모는 직접 적어도 됩니다.</p></div> :
        <div className="gov-layout">
          <aside className="gov-folders" aria-label="업무 영역과 폴더">
            <h3>업무 영역</h3>
            {catalog.domains.map(d => <div key={d}>
              <button onClick={() => choose(d,'')} aria-pressed={d === current && !folder}>
                {d === current ? <FolderOpen size={16}/> : <Folder size={16}/>}<strong>{d}</strong>
                <small>{catalog.sources.filter(i => i.domain === d).length}</small></button>
              {d === current && folders.map(path => <button key={path} title={path} style={{paddingLeft:12+Math.min(5,path.split('/').length)*14}}
                aria-pressed={path === folder} onClick={() => choose(d,path)}>
                {path === folder ? <FolderOpen size={15}/> : <Folder size={15}/>}{path.split('/').at(-1)}<small>{paths.get(path)}</small></button>)}
            </div>)}
          </aside>
          <div className="gov-main">
            <div className="gov-bar">
              <strong>{[current,folder].filter(Boolean).join(' / ')}</strong><span className="std-spacer"/>
              <label className="search-box"><Search size={15}/><input aria-label="자료 검색" type="search" maxLength={250} value={query}
                placeholder="파일명 또는 본문 검색" onChange={e => setQuery(e.target.value)}/></label>
            </div>
            {!!matches.length && <div className="std-table-wrap gov-scroll"><table className="std-table gov-files">
              <thead><tr><th>문서 이름</th><th>연결</th><th>등록일</th></tr></thead>
              <tbody>{matches.map(s => {
                const sheet = ['xlsx','xlsm','csv','tsv'].includes(s.format);
                return <tr key={s.id}><td>
                  <button onClick={() => onNavigate({page:'evidence',source:s.id})} aria-label={s.title}>
                    {sheet ? <FileSpreadsheet className="is-sheet" size={22}/> : <FileText size={22}/>}
                    <span>{s.title}<small>{s.folder || '최상위'} · #{s.id} · {s.format === 'excerpt' ? '추출본' : s.format === 'note' ? '인터뷰 메모' : s.format.toUpperCase()}{!s.size && ' · 원본만'}</small></span>
                  </button></td>
                  <td>{s.links ? <span><Link2 size={14}/> {s.links}건</span> : '—'}</td><td>{savedAt(s.created)}</td></tr>;
              })}</tbody></table></div>}
            {hits && <><h3 className="gov-hits-title">본문 검색 <small>{current} 전체 · 최대 20개 구간</small></h3>
              {hits.length ? <Passages items={hits} token={query} changed={catalog.reload}/> : <p className="std-none">일치하는 본문이 없습니다. 두 글자 이상 입력하세요.</p>}</>}
          </div>
        </div>}
    </section>
    {active && target && <DocumentReader key={target.source + '-' + target.passage} target={target} close={() => onNavigate({page:'evidence'})} changed={catalog.reload}/>}
    {adding && <Register domains={catalog.domains} initial={current} path={folder} close={close} done={(d,f,m) => {
      choose(d,f.split('/').map(v => v.trim()).join('/'));setMessage(m);close();
    }}/>}
  </div>;
}
