import { Fragment, useEffect, useState } from 'react';
import { ArrowRight, Check, ChevronRight, ClipboardList, Columns3, GitCompareArrows, Layers, Plug, Search, Send } from 'lucide-react';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { practice, savedAt } from './api';
import { setupHint } from './ai';
import { master, recentWork } from './designs';
import type { Row, Work } from './designs';
import * as jobs from './recommendations';
import type { Job } from './recommendations';
import './register.css';

export type States = Partial<Record<Row['state'], number>>;
const sum = (states: States, keys: Row['state'][]) => keys.reduce((n, key) => n + (states[key] ?? 0), 0);

/** 행 상태 아홉 가지를 할 일 네 가지로 묶는다: 끝남, 바로 신청 가능, 확인하면 신청 가능, 채워야 함. */
export function progressOf(states: States) {
  return [
    {key:'sent', label:'신청·매핑됨', n:sum(states, ['pending','approved','linked','deleted'])},
    {key:'ready', label:'검토 완료', n:sum(states, ['reviewed'])},
    {key:'check', label:'사전값 확인', n:sum(states, ['ready'])},
    {key:'open', label:'용어 필요', n:sum(states, ['missing','ai','rejected'])},
  ] as const;
}

export function WorkMeter({states, legend}: {states: States; legend?: boolean}) {
  const parts = progressOf(states).filter(part => part.n);
  return <div className="work-meter">
    <div className="work-bar" role="img" aria-label={parts.map(part => part.label + ' ' + part.n + '행').join(', ')}>
      {parts.map(part => <i key={part.key} data-part={part.key} style={{flexGrow:part.n}}/>)}</div>
    {legend && <ul>{parts.map(part => <li key={part.key} data-part={part.key}>{part.label}<b>{part.n}</b></li>)}</ul>}
  </div>;
}

/** 다음에 할 일 한 줄. 막힌 것(반려)부터, 그다음 바로 끝낼 수 있는 것 순이다. */
function nextStep(states: States, left: number) {
  if (states.rejected) return {text:'반려 '+states.rejected+'행을 고쳐 다시 신청하세요', tone:'is-bad'};
  if (states.reviewed) return {text:'검토한 '+states.reviewed+'행을 신청할 수 있습니다', tone:'is-ready'};
  if (states.ready) return {text:'사전값 '+states.ready+'행을 확인하세요', tone:''};
  return {text:'용어 '+left+'행을 채우세요', tone:''};
}

/** 같은 테이블의 작업이 여럿일 때 가려낼 첫 컬럼 이름 */
const detail = (work: Work) => ['#'+work.id, work.author, work.tables?.length && work.origin && work.origin.split('.').at(-1)+(work.count > 1 ? ' 외 '+(work.count - 1)+'개 컬럼' : '')].filter(Boolean).join(', ');

/** 원천 테이블로 작업을 알아본다. 이름이 길어지면 앞의 둘과 나머지 수만 쓴다. */
function subject(work: Work) {
  const tables = work.tables ?? [];
  if (!tables.length) return work.origin || '원천 '+work.total+'행';
  return tables.slice(0, 2).join(', ') + (tables.length > 2 ? ' 외 '+(tables.length - 2)+'개 테이블' : '');
}

function dayOf(value: string) {
  const text = savedAt(value).slice(0, 10), today = new Date();
  if (text === savedAt(today.toISOString()).slice(0, 10)) return '오늘';
  if (text === savedAt(new Date(today.getTime() - 86_400_000).toISOString()).slice(0, 10)) return '어제';
  const [year, month, day] = text.split('-').map(Number);
  return day ? (year === today.getFullYear() ? '' : year+'년 ')+month+'월 '+day+'일' : '날짜 없음';
}
const timeOf = (value: string) => savedAt(value).slice(11);

type Entry = {key: string; created: string; text: string} & ({kind:'work'; work: Work} | {kind:'bulk'; job: Job});
const KINDS = {'':'전체', work:'용어 등록', bulk:'대량 추천'} as const;
const running = ['queued','running','pausing'];

const STEPS = [
  {icon:Columns3, title:'원천 고르기', text:'원천 매핑 현황에서 용어가 빈 행을 최대 100행까지 고릅니다.'},
  {icon:GitCompareArrows, title:'후보 비교', text:'문서에서 인용한 용어, 사전 값, AI가 추정한 표현을 나란히 봅니다.'},
  {icon:Send, title:'신청', text:'고른 행만 모아 승인 관리로 보냅니다.'},
];

type Props = {active: boolean; configured?: boolean; onNavigate: (route: WorkspaceRoute) => void};

/** 용어 등록 신청의 첫 화면: 하던 작업을 이어서 열고, 무엇이 남았는지 본다. */
export default function RegisterHome({active, configured, onNavigate}: Props) {
  const [works, setWorks] = useState<Work[]>();
  const [bulk, setBulk] = useState<Job[]>([]);
  const [error, setError] = useState('');
  const [kind, setKind] = useState<keyof typeof KINDS>('');
  const [query, setQuery] = useState('');
  useEffect(() => {
    if (!active) return;
    let live = true;
    setError('');
    master().then(async ({design}) => {
      const [own, large] = await Promise.allSettled([recentWork(design), jobs.recent(design)]);
      if (!live) return;
      setWorks(own.status === 'fulfilled' && Array.isArray(own.value) ? own.value : []);
      setBulk(large.status === 'fulfilled' && Array.isArray(large.value) ? large.value : []);
      const failed = [own, large].find(result => result.status === 'rejected');
      if (failed?.status === 'rejected') setError((own.status === 'rejected' ? '신청 작업' : '대량 추천')+' 목록을 읽지 못했습니다. '+(failed.reason as Error).message);
    }, e => { if (live) { setWorks([]); setError((e as Error).message); } });
    return () => { live = false; };
  }, [active]);

  if (!works) return <div className="std-page term-register"><p role="status" className="std-blank">신청 작업을 불러오는 중…</p></div>;
  const entries: Entry[] = [
    ...works.map(work => ({kind:'work' as const, key:'w'+work.id, created:work.created, work, text:['#'+work.id, ...(work.tables ?? []), work.origin, work.author].join(' ')})),
    ...bulk.map(job => ({kind:'bulk' as const, key:'b'+job.id, created:job.created, job, text:['#'+job.id, '대량 추천', job.author, jobs.label(job.status)].join(' ')})),
  ].sort((a, b) => b.created.localeCompare(a.created));
  const latest = works[0];
  const states = latest?.states ?? {};
  const words = query.trim().toLowerCase();
  const others = entries.filter(entry => entry.kind === 'bulk' || entry.work !== latest);
  const shown = others.filter(entry => (!kind || entry.kind === kind) && entry.text.toLowerCase().includes(words));
  const start = <WorkspaceLink className={latest ? 'button-secondary' : 'button-primary'} to={{page:'mapping'}} onNavigate={onNavigate}><Columns3 size={15}/>원천 매핑 현황에서 행 고르기</WorkspaceLink>;

  return <div className="std-page term-register register-home">
    {error && <p className="std-error" role="alert">{error}</p>}
    {configured === false && <p className="register-off"><Plug size={15} aria-hidden="true"/><span>생성 모델이 연결되지 않아 AI 추천은 쉬고 있습니다. 사전값 확인과 직접 입력, 신청은 그대로 할 수 있습니다.{' '}
      {practice ? setupHint : <a href="/?view=models&tab=chat">생성 모델 연결하기</a>}</span></p>}
    {latest ? <section className="register-resume" aria-label="이어서 할 작업">
      <div className="register-resume-main">
        <h2>{subject(latest)}</h2>
        <p>작업 #{latest.id}{latest.author && ', '+latest.author}, {dayOf(latest.created)} {timeOf(latest.created)} 시작</p>
        <WorkMeter states={latest.states ?? {missing:latest.count, pending:latest.total-latest.count}} legend/>
      </div>
      <div className="register-resume-next">
        <strong>{latest.count}<small>행 남음</small></strong>
        <p>{nextStep(states, latest.count).text}</p>
        <WorkspaceLink className="button-primary" to={{page:'register', work:latest.id}} onNavigate={onNavigate}>이어서 하기<ArrowRight size={15}/></WorkspaceLink>
      </div>
    </section> : <section className="register-start">
      <h2>아직 이어서 할 작업이 없습니다</h2>
      <p>원천 컬럼에 붙일 표준 용어를 고르고 승인을 요청하는 곳입니다. 다 신청한 작업은 이 목록에서 빠집니다.</p>
      <ol>{STEPS.map(({icon:Icon, title, text}) => <li key={title}><Icon size={19} aria-hidden="true"/><b>{title}</b><span>{text}</span></li>)}</ol>
      {start}
    </section>}
    {!!latest && !others.length && <div>{start}</div>}
    {!!others.length && <section className="register-list" aria-label="다른 신청 작업">
      <header>
        <h2>{latest ? '다른 작업' : '최근 작업'}</h2>
        {!!bulk.length && !!works.length && <div className="ui-seg" role="group" aria-label="작업 종류">{(Object.keys(KINDS) as (keyof typeof KINDS)[]).map(key =>
          <button key={key} type="button" aria-pressed={kind === key} onClick={() => setKind(key)}>{KINDS[key]}</button>)}</div>}
        <span className="std-spacer"/>
        {others.length > 6 && <label className="search-box"><Search size={15}/><input type="search" aria-label="작업 검색" value={query} placeholder="번호, 테이블, 작성자" onChange={e => setQuery(e.target.value)}/></label>}
        {latest && start}
      </header>
      <div className="register-rows">{shown.map((entry, index) => {
        const day = dayOf(entry.created), first = !index || dayOf(shown[index - 1].created) !== day;
        const heading = first && <h3>{day}</h3>;
        if (entry.kind === 'bulk') {
          const {job} = entry, busy = running.includes(job.status);
          return <Fragment key={entry.key}>{heading}<WorkspaceLink className="register-row" to={{page:'register', bulk:job.id}} onNavigate={onNavigate}>
            <span className="register-icon is-bulk"><Layers size={16} aria-hidden="true"/></span>
            <span className="register-name"><b>대량 추천 {job.target.toLocaleString()}행</b><small>#{job.id}{job.author && ', '+job.author}</small></span>
            <span className="register-meter"/>
            <span className={'register-step'+(busy ? ' is-busy' : job.status === 'failed' ? ' is-bad' : '')}>{jobs.label(job.status)}</span>
            <time>{timeOf(entry.created)}</time><ChevronRight size={16} aria-hidden="true"/>
          </WorkspaceLink></Fragment>;
        }
        const {work} = entry, step = nextStep(work.states ?? {}, work.count);
        return <Fragment key={entry.key}>{heading}<WorkspaceLink className="register-row" to={{page:'register', work:work.id}} onNavigate={onNavigate}>
          <span className="register-icon">{step.tone === 'is-ready' ? <Check size={16} aria-hidden="true"/> : <ClipboardList size={16} aria-hidden="true"/>}</span>
          <span className="register-name"><b>{subject(work)}</b><small>{detail(work)}</small></span>
          <span className="register-meter"><WorkMeter states={work.states ?? {missing:work.count, pending:work.total-work.count}}/><small>남은 {work.count.toLocaleString()} / {work.total.toLocaleString()}행</small></span>
          <span className={'register-step '+step.tone}>{step.text}</span>
          <time>{timeOf(entry.created)}</time><ChevronRight size={16} aria-hidden="true"/>
        </WorkspaceLink></Fragment>;
      })}
      {!shown.length && <p className="std-none">조건에 맞는 작업이 없습니다. <button className="text-button" onClick={() => {setQuery(''); setKind('');}}>전체 보기</button></p>}</div>
    </section>}
  </div>;
}
