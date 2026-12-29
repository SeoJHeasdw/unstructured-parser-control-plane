import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, BookOpen, ChevronRight, Database, FileText, Layers, Network, Search, WholeWord } from 'lucide-react';
import { LoadBar, Modal } from '../ui';
import { send } from './api';
import RecordActions from './RecordActions';
import type { Kind, Entry } from './api';
import DocumentReader from './DocumentReader';
import RelationDetails from './RelationDetails';
import type { SourceTarget } from './governance';
import { useSyncProgress } from './useSources';
import './relations.css';

type Category = Kind | 'origin' | 'source';
export type Point = {kind: Category; line: number; path?: string; version?: string; label?: string};
export type Node = Point & {entry?:Entry;label: string; meta: string; via: string; description?: string; checks?: string[]; paths?: string[]; system?: string; table?: string};
export type Hit = {source: number; passage: number; title: string; digest: string; term: number; location: string; quote: string; token: string; match: string; saved: boolean};
export type Graph = {focus: Node; nodes: Node[]; hits: Hit[]};
export type Jump = (next: Point) => void;
const names = {words:'단어', terms:'용어', domains:'도메인', origin:'원천 컬럼', source:'업무 자료'};
const icons = {words:WholeWord, terms:BookOpen, domains:Layers, origin:Database, source:FileText};
const key = (n:Point) => [n.kind, n.path || n.line].join('/');
const label = (n:Node) => [n.label,n.meta].filter(Boolean).join(' · ');

function Neighbors({graph,go}: {graph:Graph; go:Jump}) {
  const {nodes,focus} = graph;
  const [filter,setFilter] = useState('');
  const [query,setQuery] = useState('');
  const [limit,setLimit] = useState(40);
  const [active,setActive] = useState('');
  const all = nodes.filter(n => (!filter || n.kind === filter) && (label(n)+' '+n.via).toLowerCase().includes(query.trim().toLowerCase()));
  const terms = all.filter(n => n.kind === 'terms');
  const left = all.filter(n => n.kind === 'words' || n.kind === 'domains');
  const right = all.filter(n => n.kind === 'origin' || n.kind === 'source');
  for (const n of terms) (left.length <= right.length ? left : right).push(n);
  const lanes = [left, right];
  for (const lane of lanes) {
    const extra = lane.findIndex(n => n.kind !== lane[0]?.kind);
    if (extra >= 4) lane.splice(3,0,...lane.splice(extra,1));
  }
  const points = lanes.flatMap((lane,side) => lane.slice(0,4).map((n,i,shown) => ({
    n,side,y:50+(i-(shown.length-1)/2)*24,
  })));
  const Icon = icons[focus.kind];
  return <section className="rel-neighbors">
    <div className="rel-controls">
      {['', ...new Set(nodes.map(n => n.kind))].map(k => <button key={k} aria-pressed={k === filter}
        onClick={() => {setFilter(k);setLimit(40);}}>{k ? names[k as Category] : '전체'} <b>{k ? nodes.filter(n => n.kind === k).length : nodes.length}</b></button>)}
      <label><Search size={15}/><input type="search" aria-label="연결 항목 검색" placeholder="연결 찾기" value={query} onChange={e => setQuery(e.target.value)}/></label>
    </div>
    <div className="rel-map" aria-label="관계 지도">
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        {points.map(({n,side,y}) => <path key={key(n)} data-kind={n.kind} data-hot={key(n) === active} vectorEffect="non-scaling-stroke"
          d={side ? 'M 62 50 C 69 50 66 '+y+' 74 '+y : 'M 38 50 C 31 50 34 '+y+' 26 '+y}/>)}
      </svg>
      <div className="rel-center" title={label(focus)}>
        <span><Icon size={17}/>{names[focus.kind]}</span>
        <strong>{focus.label}</strong><small>{focus.path || focus.meta}</small>
      </div>
      {points.map(({n,side,y}) => {
        const Glyph = icons[n.kind];
        return <button key={key(n)} className="rel-node" data-kind={n.kind} style={{top:y+'%',left:side?'72%':'2%'}}
          onMouseEnter={() => setActive(key(n))} onMouseLeave={() => setActive('')} onFocus={() => setActive(key(n))} onBlur={() => setActive('')}
          onClick={() => go(n)} title={label(n)} aria-label={n.via+' '+label(n)}>
          <span><Glyph size={14}/>{n.via}</span><strong>{n.label}</strong>{n.meta && <small>{n.meta}</small>}
        </button>;
      })}
    </div>
    <div className="rel-list-head"><b>연결 {all.length.toLocaleString()}개</b><span>{points.length < all.length ? '지도에 '+points.length+'개 표시 · 목록에서 전체 탐색' : '항목을 선택하면 그 지점에서 이어집니다'}</span></div>
    <div className="rel-list">
      {!all.length && <p>{nodes.length ? '검색어나 선택한 종류를 확인하세요.' : '승인된 연결을 찾지 못했습니다.'}</p>}
      {all.slice(0,limit).map(n => {
        const Glyph = icons[n.kind];
        return <button key={key(n)} data-kind={n.kind} onClick={() => go(n)} title={n.description || label(n)}>
          <Glyph size={16}/><span>{n.via}</span><b>{n.path || n.label}</b><small>{!n.path && n.meta}</small><ChevronRight size={14}/>
        </button>;
      })}
      {all.length > limit && <button className="text-button" onClick={() => setLimit(limit+40)}>더 보기</button>}
    </div>
  </section>;
}

export default function RelationExplorer({start,close}: {start:Point;close:()=>void}) {
  const [trail,setTrail] = useState<(Point & {entry?:Entry})[]>([start]);
  const [index,setIndex] = useState(0);
  const [reading,setReading] = useState<{first:SourceTarget;other?:SourceTarget}>();
  const [map,setMap] = useState(false);
  const [refresh,setRefresh] = useState(0);
  const [graph,setGraph] = useState<Graph>();
  const [error,setError] = useState('');
  const waiting = useSyncProgress(!graph && !error);
  const current = trail[index];
  const reload = () => setRefresh(v => v+1);
  useEffect(() => {
    let live = true;
    const params = new URLSearchParams({kind:current.kind,line:String(current.line),path:current.path || '',version:current.version || ''});
    send<Graph>('/api/standards/relations?'+params).then(data => {if(live) {setGraph(data);setError('');}},
      e => {if(live) {setGraph(undefined);setError(e.message);}});
    return () => {live=false;};
  },[current,refresh]);
  function move(i:number) {setMap(false);setGraph(undefined);setError('');setIndex(i);}
  function go(point:Point) {
    setReading(undefined);setMap(false);
    if(key(point) === key(current)) {reload();return;}
    setTrail([...trail.slice(0,index),graph?.focus ?? current,point]);move(index+1);
  }
  const heading = useRef<HTMLSpanElement>(null);
  useEffect(() => {heading.current?.focus({preventScroll:true});},[current]);
  const focus = graph?.focus;
  const record = focus?.entry && focus.version ? {kind:focus.kind as Kind,entry:focus.entry,version:focus.version} : undefined;
  const title = focus?.path || focus?.label || current.path || current.label || '상세 보기';
  const kind = names[current.kind];
  const subtitle = focus?.kind === 'source' ? focus.meta :
    [focus?.entry?.id,focus?.entry?.abbr,focus?.entry?.english].filter(Boolean).join('  ·  ');
  return <>
    <Modal open size="xl" flush title={<span className="rel-heading" ref={heading} tabIndex={-1}><small>{kind}</small>{title}</span>}
      subtitle={subtitle} onClose={close} extra={graph && <div className="rel-nav">
        {!map && record && <RecordActions key={key(graph.focus)} record={record}/>}
        <button className="button-secondary" onClick={() => setMap(!map)}>{map ? <><ArrowLeft size={15}/>상세로 돌아가기</> : <><Network size={15}/>관계도 보기</>}</button>
      </div>}>
      <nav className="rel-trail" aria-label="탐색 경로" hidden={trail.length < 2} data-reading={!!reading}>
        <button aria-label="이전 관계" disabled={!index} onClick={() => move(index-1)}><ArrowLeft size={16}/>이전</button>
        <button aria-label="다음 관계" disabled={index+1 === trail.length} onClick={() => move(index+1)}><ArrowRight size={16}/></button>
        {trail.slice(0,index+1).map((n,i) => <button key={i} aria-current={i === index ? 'page' : undefined} disabled={i === index}
          onClick={() => move(i)}>{i>0 && <ChevronRight size={14}/>}{n.path || n.label || title} {n.kind === 'terms' && (i === index ? focus : n)?.entry?.id}</button>)}
      </nav>
      {graph ? <div className={'rel-body'+(map ? ' is-map' : '')}>
        {map ? <Neighbors graph={graph} go={go}/> : <RelationDetails key={key(graph.focus)} graph={graph} go={go}
          read={(first,other) => setReading({first,other})} reload={reload}/>}
      </div> : error ? <p role="alert" className="std-error">{error} <button className="text-button" onClick={reload}>다시 확인</button></p>
        : <LoadBar label={waiting ? '새로 바뀐 업무 자료를 읽는 중입니다.' : '사전과 업무 자료를 확인하고 있어요…'} done={waiting?.done} total={waiting?.total}/>}
    </Modal>
    {reading && <DocumentReader record={record} target={reading.first} compareWith={reading.other}
      close={() => {setReading(undefined);reload();}} onExplore={id => go({kind:'source',line:id})}/>}
  </>;
}
