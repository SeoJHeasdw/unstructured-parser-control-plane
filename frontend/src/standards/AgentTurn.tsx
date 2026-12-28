import { useEffect, useState } from 'react';
import { ArrowDownRight, Check, CheckCheck, ChevronDown, CircleAlert, Eye, ListPlus, LoaderCircle, Minus, Quote, Square } from 'lucide-react';
import { Citation } from './AgentPanel';
import type { SourceTarget } from './governance';
import type { Found } from './stream';
import { StreamText } from './StreamText';
import { span, Thinking } from './Thinking';
import type { Basis, Offer, RowRun, Turn } from './useRegistrationAgent';

const BASIS:Record<Basis,string> = {cited:'문서 인용', term:'용어 사전', words:'단어 조합', ai:'추정'};
/** 진행 중에 펼쳐 둘 끝난 행 수. 그 앞은 한 줄로 접는다. */
const RECENT = 4;

function useNow(running:boolean) {
  const [now,setNow]=useState(Date.now);
  useEffect(()=>{
    if(!running)return;
    const timer=window.setInterval(()=>setNow(Date.now()),1000);
    return ()=>window.clearInterval(timer);
  },[running]);
  return now;
}

export function Shimmer({children}:{children:string}) { return <span className="agent-shimmer">{children}</span>; }

const drafted = (row:RowRun) => [...new Set(row.drafts.map(d=>d.name))];

function Passage({item,more}:{item:Found['items'][number];more?:string}) {
  const text=item.text ?? '', at=item.mark ? text.indexOf(item.mark) : -1;
  return <span>{text && <q>{at<0 ? text : <>{text.slice(0,at)}<mark>{item.mark}</mark>{text.slice(at+item.mark!.length)}</>}</q>}
    <small>{item.title} · {item.location}{more}</small></span>;
}

function Evidence({found}:{found:Found}) {
  const first=found.items[0];
  if(!first)return <p className="agent-fact"><Minus size={13} aria-hidden="true"/><span>업무 자료에 나오지 않아 원천 정보로 살핍니다.</span></p>;
  return <p className="agent-fact is-found"><Quote size={12} aria-hidden="true"/><Passage item={first} more={found.total>1 ? ' 외 '+(found.total-1)+'곳' : ''}/></p>;
}

const GLYPH = {waiting:Minus,active:Minus,done:Check,empty:Minus,failed:CircleAlert,review:Eye};

function Row({row,reveal}:{row:RowRun;reveal:(line:number)=>void}) {
  const Icon=GLYPH[row.state], names=drafted(row);
  return <li className={'is-'+row.state}>
    <button onClick={()=>reveal(row.line)} aria-label={row.line+'행 '+row.column+' 작업표에서 보기'}>
      {row.state==='active' ? <LoaderCircle size={13} className="ui-spin" aria-hidden="true"/> : <Icon size={13} aria-hidden="true"/>}<code>{row.column}</code>
      {row.pick ? <span className="agent-pick" data-origin={row.pick.from}><b>{row.pick.name}</b><small>{BASIS[row.pick.from]}</small></span> :
        row.state==='empty' ? <small>단서 부족</small> : row.state==='failed' ? <small>처리 실패</small> : row.state==='review' ? <small>직접 확인</small> : null}
    </button>
    {row.state==='active' && <div className="agent-live">
      {row.evidence && <Evidence found={row.evidence}/>}
      {!!row.dictionary?.total && <p className="agent-fact"><Check size={13} aria-hidden="true"/><span>사전에서 {row.dictionary.items.map((item,i)=>
        <span key={i} className="agent-word" data-tip={item.abbr}>{item.name}</span>)}{row.dictionary.total>row.dictionary.items.length && ' 외 '+(row.dictionary.total-row.dictionary.items.length)+'건'}</span></p>}
      <p className="agent-step"><Shimmer>{row.step}</Shimmer>{names.map(name=><span key={name} className="agent-ghost">{name}</span>)}</p>
      {row.thought && <Thinking thought={row.thought}/>}
    </div>}
    {row.state!=='active' && row.thought && <Thinking thought={row.thought}/>}
    {row.state==='failed' && row.note && <p className="agent-fact is-bad"><span>{row.note}</span></p>}
  </li>;
}

/** 무엇을 찾고 확인했는지의 기록. 진행 중에는 펼쳐 두고 끝나면 한 줄로 접는다. */
function Work({turn,reveal,read}:{turn:Turn;reveal:(line:number)=>void;read:(target:SourceTarget)=>void}) {
  const running=turn.state==='running';
  const now=useNow(running);
  const [picked,setPicked]=useState<boolean>();
  const [all,setAll]=useState(false);
  const open=picked ?? running;
  const {rows,sources}=turn;
  const finished=rows.filter(r=>!['waiting','active'].includes(r.state)), active=rows.filter(r=>r.state==='active');
  const waiting=rows.length-finished.length-active.length;
  const elapsed=(turn.ended ?? now)-turn.started;
  const left=running && finished.length>1 && waiting+active.length ? elapsed/finished.length*(rows.length-finished.length) : 0;
  if(!running && !rows.length && !sources?.total && !turn.thought)return null;
  const hidden=all || !running ? 0 : Math.max(0,finished.length-RECENT);
  const label=rows.length ? rows.length===1 ? running?'1행 추천':'1행 작업' : running ? finished.length+' / '+rows.length+'행' : finished.length+'행 작업' :
    running ? turn.step : sources?.total ? '업무 자료 '+sources.total+'곳 확인' : '요청 확인';
  const body=!!rows.length || !!sources || !!turn.thought;
  return <section className={'agent-work'+(running?' is-running':'')} aria-label="작업 기록">
    <button className="agent-work-head" aria-expanded={body?open:undefined} disabled={!body} onClick={()=>setPicked(!open)}>
      {running ? <LoaderCircle size={14} className="ui-spin" aria-hidden="true"/> : turn.state==='stopped' ? <Square size={12} aria-hidden="true"/> : <Check size={14} aria-hidden="true"/>}
      {running && !rows.length ? <Shimmer>{label}</Shimmer> : <b>{label}</b>}
      <span className="agent-clock" aria-hidden="true">{span(elapsed)}{left>4000 && ', 약 '+span(left)+' 남음'}</span>
      {body && <ChevronDown size={14} aria-hidden="true"/>}
    </button>
    {rows.length>1 && running && <span className="agent-meter" role="progressbar" aria-label="추천 진행" aria-valuemin={0} aria-valuemax={rows.length} aria-valuenow={finished.length}>
      <i style={{width:finished.length/rows.length*100+'%'}}/></span>}
    <div className={'agent-fold'+(open && body?' is-open':'')} inert={!open || !body}><div>
      {turn.thought && <Thinking thought={turn.thought}/>}
      {!!turn.queries.length && <p className="agent-queries">검색어 {turn.queries.map(q=><span key={q} className="agent-word">{q}</span>)}</p>}
      {turn.instruction && <p className="agent-queries">이번 기준: {turn.instruction}</p>}
      {rows.length ? <ol className="agent-rows">
        {!!hidden && <li className="is-more"><button onClick={()=>setAll(true)}>먼저 끝난 {hidden}행 보기</button></li>}
        {finished.slice(hidden).map(row=><Row key={row.line} row={row} reveal={reveal}/>)}
        {active.map(row=><Row key={row.line} row={row} reveal={reveal}/>)}
        {!!waiting && <li className="is-waiting"><small>{running?'대기':'남은 행'} {waiting}행</small></li>}
      </ol> : sources && <ol className="agent-found">{sources.items.map((item,i)=><li key={i}>
        <button onClick={()=>item.source && read({source:item.source,passage:item.passage})} data-tip="원문 열기">
          <Quote size={12} aria-hidden="true"/><Passage item={item}/></button></li>)}
        {!sources.total && <li><small>업무 자료에는 관련 구간이 없어 저장된 값과 후보로 답합니다.</small></li>}
        {sources.total>sources.items.length && <li><small>외 {sources.total-sources.items.length}곳</small></li>}</ol>}
    </div></div>
  </section>;
}

export function AgentTurn({turn,read,reveal,take,busy}:{
  turn:Turn;busy:boolean;read:(target:SourceTarget)=>void;reveal:(line:number)=>void;take:(offer:Offer)=>void;
}) {
  const running=turn.state==='running';
  return <article className={'agent-turn is-'+turn.state}>
    <p className="from-user">{turn.user}</p>
    {turn.say && <p className="agent-say"><StreamText text={turn.say}/></p>}
    <Work turn={turn} reveal={reveal} read={read}/>
    {turn.answer && <div className={'agent-answer'+(turn.verified?' is-verified':'')}>
      <p><StreamText text={turn.answer}/></p>
      {running && <small className="agent-unverified">작성 중, 인용 확인 전</small>}
      {turn.verified && <strong className="agent-verified" data-tip="인용한 글이 제공한 근거에 있는지 확인했습니다."><CheckCheck size={14} aria-hidden="true"/>인용 확인 완료</strong>}
      {turn.citation && <Citation text={turn.citation} open={turn.target && (()=>read(turn.target!))}/>}
    </div>}
    {turn.closing && <p className="agent-closing"><StreamText text={turn.closing}/></p>}
    {turn.error && <p className="is-error"><CircleAlert size={14} aria-hidden="true"/><span>{turn.error}</span></p>}
    {!!turn.offers.length && <div className="agent-offers" role="group" aria-label="이어서 할 일">{turn.offers.map(offer=>
      <button key={offer.label} disabled={busy} onClick={()=>take(offer)}>{offer.run?<ListPlus size={14} aria-hidden="true"/>:<Eye size={14} aria-hidden="true"/>}{offer.label}<ArrowDownRight size={13} aria-hidden="true"/></button>)}</div>}
  </article>;
}
