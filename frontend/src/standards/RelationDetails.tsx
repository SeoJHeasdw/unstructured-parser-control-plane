import { useState } from 'react';
import { ArrowRight, BookOpen, Check, ChevronLeft, ChevronRight, Columns2, FileSpreadsheet, FileText, Link2, Link2Off, Search } from 'lucide-react';
import { json, send } from './api';
import { Highlight, qualifiedPath } from './DocumentReader';
import type { SourceTarget } from './governance';
import type { Graph, Hit, Jump, Node } from './RelationExplorer';

type Context = {graph:Graph; go:Jump};
type Props = Context & {read:(target:SourceTarget,other?:SourceTarget)=>void; reload:()=>void};

function TermRows({terms,go}: {terms:Node[];go:Jump}) {
  const [limit,setLimit] = useState(30);
  return <div className="rd-terms">
    {terms.slice(0,limit).map(n => <button className="rd-term" key={n.line} onClick={() => go(n)}>
      <span><b>{n.label}</b><small>{n.meta || '원천 미연결'}</small></span>
      {n.description && <span>{n.description}</span>}<ChevronRight size={17}/>
    </button>)}
    {terms.length>limit && <button className="text-button" onClick={() => setLimit(limit+30)}>용어 더 보기</button>}
  </div>;
}

function Parts({graph:{nodes,focus},go}:Context) {
  const words = nodes.filter(n => n.kind === 'words');
  const domains = nodes.filter(n => n.kind === 'domains');
  const term = focus.kind === 'terms';
  return <div className="rd-parts">
    {(!!words.length || term) && <div><span>{term ? '구성 단어' : '분류어'}</span>
      {words.map((word,i) => <span key={word.line}>{i>0 && ' + '}<button data-kind="words" title={word.description || word.meta}
        aria-label={word.via+' '+word.label} onClick={() => go(word)}>{word.label}<ChevronRight size={13}/></button></span>)}
      {!words.length && (focus.entry?.words || '미등록')}</div>}
    {(!!domains.length || term) && <div><span>{term ? '도메인' : '사용 가능한 도메인'}</span>
      {domains.map(n => <button data-kind="domains" key={n.line} aria-label={n.via+' '+n.label} onClick={() => go(n)}>
        {n.label}<ChevronRight size={13}/></button>)}
      {!domains.length && (focus.entry?.domain || '미지정')}</div>}
  </div>;
}

function TermSummary({graph,go}:Context) {
  const {nodes,focus} = graph;
  const paths = nodes.filter(n => n.kind === 'origin');
  const same = nodes.filter(n => n.via === '동명 용어');
  const shared = nodes.filter(n => n.via === '원천 공유');
  return <>
    <p className="rd-definition">{focus.description || '아직 용어 설명이 없습니다.'}</p>
    <Parts graph={graph} go={go}/>
    {focus.checks?.map(v => <p className="rd-warning" key={v}>{v}</p>)}
    <section>
      <h3>어디에서 쓰나요? <small>원천 컬럼 {paths.length}개</small></h3>
      {!paths.length ? <p>연결한 원천이 없습니다. 수정 요청에서 시스템과 테이블, 컬럼을 지정할 수 있습니다.</p> :
        <div className="rd-paths">
          <div><span>시스템</span><span>테이블</span><span>컬럼</span></div>
          {paths.map(n => {
            const fields = n.path?.split('.') ?? [];
            return <button key={n.path} aria-label={n.path+' 사용 용어 보기'} title="이 컬럼에 연결된 용어와 문서 보기" onClick={() => go(n)}>
              <b>{fields.at(-3) || '미상'}</b><span>{fields.at(-2)}</span><strong>{n.label}</strong><ChevronRight size={16}/>
            </button>;
          })}
        </div>}
    </section>
    {!!same.length && <section className="rd-other">
      <h3>이름이 같은 다른 용어 <small>{same.length}개</small></h3>
      <TermRows terms={same} go={go}/>
    </section>}
    {!!shared.length && <section><h3>같은 원천 컬럼을 쓰는 용어</h3><TermRows terms={shared} go={go}/></section>}
  </>;
}

function Usage({graph,go}:Context) {
  const [query,setQuery] = useState('');
  const [system,setSystem] = useState('');
  const terms = graph.nodes.filter(n => n.kind === 'terms');
  const paths = new Set(terms.flatMap(n => n.paths ?? []));
  const systems = [...new Set([...paths].filter(p => p.split('.').length >= 3).map(p => p.split('.')[0]))];
  const matches = terms.filter(n => (!system || n.paths?.some(p => p.startsWith(system+'.'))) &&
    [n.label,n.meta,n.description].join(' ').toLowerCase().includes(query.toLowerCase().trim()));
  const type = graph.focus.kind === 'words' ? '단어를' : '도메인을';
  return <div className="rd-main rd-usage">
    {graph.focus.description && <p className="rd-definition">{graph.focus.description}</p>}
    <Parts graph={graph} go={go}/>
    <section>
      <h3>변경 영향 범위</h3>
      <p>이 {type} 쓰는 용어는 <b>{terms.length}개</b>이고, 연결된 원천 컬럼은 <b>{paths.size}개</b>입니다.</p>
      <div className="rd-search">
        <h4>사용 용어 {matches.length}개</h4>
        {!!systems.length && <select className="ui-select" value={system} aria-label="사용 시스템" onChange={e => setSystem(e.target.value)}>
          <option value="">모든 시스템</option>{systems.map(s => <option key={s}>{s}</option>)}</select>}
        <label><Search size={15}/><input type="search" value={query} aria-label="사용 용어 검색" placeholder="용어명, ID, 원천 검색" onChange={e => setQuery(e.target.value)}/></label>
      </div>
      {matches.length ? <TermRows key={system+query} terms={matches} go={go}/> :
        <p>{terms.length ? '이 조건에 맞는 용어가 없습니다.' : '승인 사전에서 이 항목을 사용하는 용어가 없습니다.'}</p>}
    </section>
  </div>;
}

function Origin({graph:{nodes},go}:Context) {
  const owners = nodes.filter(n => n.via === '매핑 용어');
  const others = nodes.filter(n => n.via === '같은 테이블');
  return <>
    <section><h3>이 컬럼에 연결된 용어</h3><TermRows terms={owners} go={go}/></section>
    {!!others.length && <section><h3>같은 테이블의 다른 용어</h3><TermRows terms={others} go={go}/></section>}
  </>;
}

const reason:Record<string,string> = {
  '원천 경로 일치':'시스템·테이블·컬럼 일치','테이블·컬럼 일치':'테이블·컬럼 일치',
  '컬럼명 후보':'컬럼명만 일치','용어명 후보':'용어명만 일치','약어 후보':'약어만 일치',
};
const hitKey = (hit:Hit) => [hit.passage,hit.term,hit.quote].join('/');
const sheet = (hit:Hit) => /\.xls[mx]$/i.test(hit.title);

function counterpart(hit:Hit,hits:Hit[]) {
  const others = hits.filter(h => h.source !== hit.source && (h.saved || h.match.includes('일치')));
  const path = qualifiedPath(hit.quote,hit.token);
  const exact = path && others.find(h => qualifiedPath(h.quote,hit.token) === path);
  return exact || others.find(h => h.token === hit.token && sheet(h)) || others.find(h => h.token === hit.token);
}

function Evidence({graph,go,read,reload}:Props) {
  const {focus,hits,nodes} = graph;
  const fromFile = focus.kind === 'source';
  const [saving,setSaving] = useState(false);
  const [error,setError] = useState('');
  const [savedOnly,setSavedOnly] = useState(false);
  const [limit,setLimit] = useState(12);
  const [chosen,setChosen] = useState<Record<number,string>>({});
  const linked = hits.filter(h => h.saved);
  const rows = new Map<number,Hit[]>();
  for (const h of savedOnly ? linked : hits) {
    const id = fromFile ? h.term : h.source;
    if (!rows.has(id)) rows.set(id,[]);
    rows.get(id)!.push(h);
  }
  const groups = [...rows.entries()];
  const entities = new Map(nodes.filter(n => n.kind === (fromFile ? 'terms' : 'source')).map(n => [n.line,n]));
  async function pin(h:Hit,term:Node) {
    setSaving(true);setError('');
    try {
      const {source,passage,quote,digest} = h;
      await send('/api/standards/relations/evidence',json('POST',{source,passage,quote,digest,line:term.line,version:term.version,enabled:!h.saved}));
      if (h.saved && linked.length === 1) setSavedOnly(false);
      reload();
    } catch(e) {setError((e as Error).message);}
    finally {setSaving(false);}
  }
  return <section className="rd-evidence" aria-label="연결 상세">
    <header>
      <h3>{fromFile ? '이 문서에서 찾은 용어' : '관련 문서'} <small>{groups.length}개</small></h3>
      {!!linked.length && <button className="rd-saved" aria-pressed={savedOnly} onClick={() => setSavedOnly(!savedOnly)}>
        <Check size={14}/>연결한 근거만 {linked.length}</button>}
    </header>
    {!!hits.length && <p>{focus.kind === 'origin' ? '왼쪽에서 용어를 열면 문장을 근거로 연결할 수 있습니다.' :
      '자동으로 찾은 문장입니다. 원본을 확인하고 근거가 되는 문장만 연결하세요.'}</p>}
    {error && <p className="std-error" role="alert">{error}</p>}
    {!groups.length && <p>{fromFile ? '이 문서에서 승인된 용어의 이름이나 원천 컬럼을 찾지 못했습니다.' :
      '업무 자료에 일치하는 내용이 없습니다. 원천 정의서나 인터뷰를 등록한 뒤 다시 확인하세요.'}</p>}
    {groups.slice(0,limit).map(([id,group]) => {
      const index = Math.max(0,group.findIndex(h => hitKey(h) === chosen[id]));
      const h = group[index];
      const next = entities.get(id);
      const term = fromFile ? next : focus;
      const peer = counterpart(h,hits);
      const name = next?.label || h.title;
      const Glyph = fromFile ? BookOpen : sheet(h) ? FileSpreadsheet : FileText;
      const step = (delta:number) => setChosen({...chosen,[id]:hitKey(group[(index+delta+group.length)%group.length])});
      return <article key={id} aria-label={name} data-saved={h.saved}>
        <div className="rd-file">
          <Glyph size={17}/>
          {next ? <button className="rd-name" onClick={() => go(next)} title={fromFile ? '용어 사용처와 근거 보기' : '이 문서에 나오는 용어 보기'}>
            {name}<ChevronRight size={15}/></button> : <strong>{name}</strong>}
          {group.length>1 && <div className="rd-step">
            <button aria-label={name+' 이전 문장'} onClick={() => step(-1)}><ChevronLeft size={16}/></button>
            <span>{index+1} / {group.length}</span>
            <button aria-label={name+' 다음 문장'} onClick={() => step(1)}><ChevronRight size={16}/></button>
          </div>}
        </div>
        {fromFile && <small>{term?.meta}</small>}
        <div className="rd-reason"><b>{h.saved ? '근거로 연결됨' : reason[h.match] ?? h.match}</b><span>{h.location}</span></div>
        <blockquote aria-live="polite"><Highlight value={h.quote} term={h.token}/></blockquote>
        <div className="rd-actions">
          <button className="text-button" onClick={() => read(h)}><BookOpen size={14}/>원본 보기</button>
          {peer && <button className="text-button" title={peer.title+'와 비교'} onClick={() => read(h,peer)}><Columns2 size={14}/>나란히 보기</button>}
          {term?.kind === 'terms' && <button className="text-button" onClick={() => pin(h,term)} disabled={saving}>
            {h.saved ? <><Link2Off size={14}/>연결 해제</> : <><Link2 size={14}/>근거로 연결</>}</button>}
        </div>
      </article>;
    })}
    {groups.length>limit && <button className="button-secondary" onClick={() => setLimit(limit+12)}>더 보기</button>}
  </section>;
}

export default function RelationDetails(props:Props) {
  const {graph,go,read} = props;
  const {focus,nodes} = graph;
  if (focus.kind === 'words' || focus.kind === 'domains') return <Usage graph={graph} go={go}/>;
  const files = nodes.filter(n => n.kind === 'source');
  if (focus.kind === 'source') return <div className="rd-source">
    <div className="rd-docs">
      <button className="button-secondary" onClick={() => read({source:focus.line})}><BookOpen size={15}/>원본 보기</button>
      {files.length ? <><strong>연결된 문서</strong>{files.map(n =>
        <button key={n.line} className="rd-name" onClick={() => go(n)}>{n.label}<ArrowRight size={14}/></button>)}</> :
        <span>원본에서 다른 문서를 나란히 보고 연결할 수 있습니다.</span>}
    </div>
    <Evidence {...props}/>
  </div>;
  return <div className="rd-split">
    <div className="rd-main">{focus.kind === 'terms' ? <TermSummary graph={graph} go={go}/> : <Origin graph={graph} go={go}/>}</div>
    <Evidence {...props}/>
  </div>;
}
