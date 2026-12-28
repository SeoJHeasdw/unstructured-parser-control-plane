import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent } from 'react';
import { ArrowRight, Check, ChevronRight, ClipboardList, Columns3, GitCompareArrows, Layers, Pencil, Plug, Search, Send, Trash2, Undo2 } from 'lucide-react';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { practice, savedAt } from './api';
import { setupHint } from './ai';
import { master, recentWork } from './designs';
import type { Row, Work } from './designs';
import * as jobs from './recommendations';
import type { Job } from './recommendations';
import { closeWork, restoreWork, tableNames, workName } from './works';
import type { WorkKind } from './works';
import { WorkNameForm, WorkTitle } from './WorkTitle';
import './register.css';
import { LoadBar } from '../ui';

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
  if (states.linked && !states.missing && !states.ai) return {text:'직접 고른 매핑 '+left+'행을 확인하세요', tone:''};
  return {text:'용어 '+left+'행을 채우세요', tone:''};
}

/** 같은 테이블의 작업이 여럿일 때 가려낼 첫 컬럼 이름. 이름을 붙인 작업에는 테이블도 쓴다. */
const detail = (work: Work) => ['#'+work.id, work.name && subject(work), work.author, work.tables?.length && work.origin && work.origin.split('.').at(-1)+(work.count > 1 ? ' 외 '+(work.count - 1)+'개 컬럼' : '')].filter(Boolean).join(', ');

/** 이름을 붙이지 않은 작업은 원천 테이블로 알아본다. */
const subject = (work: Work) => tableNames(work.tables ?? []) || work.origin || '원천 '+work.total+'행';
const bulkSubject = (job: Job) => '대량 추천 '+job.target.toLocaleString()+'행';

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
  {icon:Columns3, title:'원천 고르기', text:'원천 마스터에서 용어가 빈 행을 최대 100행까지 고릅니다.'},
  {icon:GitCompareArrows, title:'확정 용어 정하기', text:'표준 용어 추천과 비표준 용어 추천을 나란히 보고 확정 용어를 고르거나 적습니다.'},
  {icon:Send, title:'신청 검토', text:'영문명·약어·설명을 만들어 확인하고 승인 관리로 보냅니다.'},
];

type Props = {active: boolean; configured?: boolean; onNavigate: (route: WorkspaceRoute) => void};

/** 용어 등록 신청의 첫 화면: 하던 작업을 이어서 열고, 무엇이 남았는지 본다. */
export default function RegisterHome({active, configured, onNavigate}: Props) {
  const [works, setWorks] = useState<Work[]>();
  const [bulk, setBulk] = useState<Job[]>([]);
  const [error, setError] = useState('');
  const [kind, setKind] = useState<keyof typeof KINDS>('');
  const [query, setQuery] = useState('');
  const [removed, setRemoved] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [moving, setMoving] = useState(false);
  const [naming, setNaming] = useState('');
  const page = useRef<HTMLDivElement>(null);
  const focus = useRef<number>(undefined);
  useEffect(() => {
    if (!active) return;
    let live = true;
    setError('');
    master().then(async ({design}) => {
      const [own, large] = await Promise.allSettled([recentWork(design, removed), jobs.recent(design, removed)]);
      if (!live) return;
      setWorks(own.status === 'fulfilled' && Array.isArray(own.value) ? own.value : []);
      setBulk(large.status === 'fulfilled' && Array.isArray(large.value) ? large.value : []);
      const failed = [own, large].find(result => result.status === 'rejected');
      if (failed?.status === 'rejected') setError((own.status === 'rejected' ? '신청 작업' : '대량 추천')+' 목록을 읽지 못했습니다. '+(failed.reason as Error).message);
    }, e => { if (live) { setWorks([]); setError((e as Error).message); } });
    return () => { live = false; };
  }, [active, removed, refresh]);
  useEffect(() => {
    if (focus.current === undefined) return;
    const buttons = page.current?.querySelectorAll<HTMLElement>('[data-work-action]') ?? [];
    (buttons[Math.min(focus.current, buttons.length - 1)] ?? page.current)?.focus();
    focus.current = undefined;
  }, [works, bulk]);
  function look(next: boolean) { setRemoved(next); setWorks(undefined); setBulk([]); setKind(''); setQuery(''); }
  /** 지운 자리에 다음 작업이 올라오므로 초점도 같은 자리의 단추로 옮긴다. */
  async function act(event: MouseEvent<HTMLElement>, target: WorkKind, id: number) {
    if (moving) return;
    const index = [...page.current?.querySelectorAll('[data-work-action]') ?? []].indexOf(event.currentTarget);
    setMoving(true);
    setError('');
    try {
      await (removed ? restoreWork(target, id) : closeWork(target, id, () => setRefresh(n => n + 1)));
      focus.current = Math.max(0, index);
      setRefresh(n => n + 1);
    } catch (e) { setError((e as Error).message); }
    finally { setMoving(false); }
  }
  function named(target: WorkKind, id: number, name: string) {
    if (target === 'work') setWorks(all => all?.map(work => work.id === id ? {...work, name} : work));
    else setBulk(all => all.map(job => job.id === id ? {...job, name} : job));
  }
  function row(target: WorkKind, id: number, name: string|undefined, fallback: string) {
    const key = target+id;
    return {
      form: naming === key && <div className="register-row is-naming"><WorkNameForm kind={target} id={id} name={name} fallback={fallback} renamed={next => named(target, id, next)}
        close={() => {setNaming(''); requestAnimationFrame(() => page.current?.querySelector<HTMLElement>('[data-rename="'+key+'"]')?.focus());}}/></div>,
      tools: naming !== key && <>{!removed && <button type="button" className="button-quiet work-action is-icon" data-rename={key} aria-label={workName(target, id)+' 이름 바꾸기'} data-tip="이름 바꾸기"
        onClick={() => setNaming(key)}><Pencil size={14}/></button>}{action(target, id, target === 'bulk' && running.includes(bulk.find(job => job.id === id)?.status ?? ''))}</>,
    };
  }
  const action = (target: WorkKind, id: number, busy = false) => removed
    ? <button type="button" className="button-quiet work-action" data-work-action aria-label={workName(target, id)+' 되돌리기'} onClick={event => act(event, target, id)}><Undo2 size={15}/>되돌리기</button>
    : <button type="button" className="button-quiet work-action is-icon is-remove" data-work-action aria-label={workName(target, id)+' 지우기'} disabled={busy}
      data-tip={busy ? '진행 중인 작업은 일시 정지한 뒤 지웁니다.' : '신청하지 않고 목록에서 지웁니다. 저장한 용어는 남습니다.'} onClick={event => act(event, target, id)}><Trash2 size={15}/></button>;

  const entries = useMemo<Entry[]>(() => [
    ...(works ?? []).map(work => ({kind:'work' as const, key:'w'+work.id, created:work.created, work,
      text:['#'+work.id, work.name, ...(work.tables ?? []), work.origin, work.author].join(' ').toLowerCase()})),
    ...bulk.map(job => ({kind:'bulk' as const, key:'b'+job.id, created:job.created, job,
      text:['#'+job.id, job.name, '대량 추천', job.author, jobs.label(job.status)].join(' ').toLowerCase()})),
  ].sort((a, b) => b.created.localeCompare(a.created)), [works, bulk]);
  if (!works) return <div className="std-page term-register register-home"><LoadBar label="신청 작업을 불러오는 중…"/></div>;
  const latest = removed ? undefined : works[0];
  const states = latest?.states ?? {};
  const words = query.trim().toLowerCase();
  const others = entries.filter(entry => entry.kind === 'bulk' || entry.work !== latest);
  const shown = others.filter(entry => (!kind || entry.kind === kind) && entry.text.includes(words));
  const start = <WorkspaceLink className={latest ? 'button-secondary' : 'button-primary'} to={{page:'mapping'}} onNavigate={onNavigate}><Columns3 size={15}/>원천 마스터에서 행 고르기</WorkspaceLink>;

  return <div className="std-page term-register register-home" ref={page} tabIndex={-1}>
    {error && <p className="std-error" role="alert">{error}</p>}
    {configured === false && <p className="register-off"><Plug size={15} aria-hidden="true"/><span>생성 모델이 연결되지 않아 AI 추천은 쉬고 있습니다. 사전값 확인과 직접 입력, 신청은 그대로 할 수 있습니다.{' '}
      {practice ? setupHint : <a href="/?view=models&tab=chat">생성 모델 연결하기</a>}</span></p>}
    {latest ? <section className="register-resume" aria-label="이어서 할 작업">
      <div className="register-resume-main">
        <div className="register-resume-head"><WorkTitle key={latest.id} kind="work" id={latest.id} name={latest.name} fallback={subject(latest)} renamed={name => named('work', latest.id, name)}/>{action('work', latest.id)}</div>
        <p>작업 #{latest.id}{latest.name && ', '+subject(latest)}{latest.author && ', '+latest.author}, {dayOf(latest.created)} {timeOf(latest.created)} 시작</p>
        <WorkMeter states={latest.states ?? {missing:latest.count, pending:latest.total-latest.count}} legend/>
      </div>
      <div className="register-resume-next">
        <strong>{latest.count}<small>행 남음</small></strong>
        <p>{nextStep(states, latest.count).text}</p>
        <WorkspaceLink className="button-primary" to={{page:'register', work:latest.id}} onNavigate={onNavigate}>이어서 하기<ArrowRight size={15}/></WorkspaceLink>
      </div>
    </section> : !removed && <section className="register-start">
      <h2>아직 이어서 할 작업이 없습니다</h2>
      <p>원천 컬럼에 붙일 표준 용어를 고르고 승인을 요청하는 곳입니다. 다 신청한 작업은 이 목록에서 빠집니다.</p>
      <ol>{STEPS.map(({icon:Icon, title, text}) => <li key={title}><Icon size={19} aria-hidden="true"/><b>{title}</b><span>{text}</span></li>)}</ol>
      {start}
    </section>}
    {!!latest && !others.length && <div>{start}</div>}
    {(removed || !!others.length) && <section className="register-list" aria-label={removed ? '지운 작업' : '다른 신청 작업'}>
      <header>
        <h2>{removed ? '지운 작업' : latest ? '다른 작업' : '최근 작업'}</h2>
        {!!bulk.length && !!works.length && <div className="ui-seg" role="group" aria-label="작업 종류">{(Object.keys(KINDS) as (keyof typeof KINDS)[]).map(key =>
          <button key={key} type="button" aria-pressed={kind === key} onClick={() => setKind(key)}>{KINDS[key]}</button>)}</div>}
        <span className="std-spacer"/>
        {others.length > 6 && <label className="search-box"><Search size={15}/><input type="search" aria-label="작업 검색" value={query} placeholder="번호, 이름, 테이블, 작성자" onChange={e => setQuery(e.target.value)}/></label>}
        {latest && start}
      </header>
      <div className="register-rows">{shown.map((entry, index) => {
        const day = dayOf(entry.created), first = !index || dayOf(shown[index - 1].created) !== day;
        const heading = first && <h3>{day}</h3>;
        if (entry.kind === 'bulk') {
          const {job} = entry, busy = running.includes(job.status), {form, tools} = row('bulk', job.id, job.name, bulkSubject(job));
          return <Fragment key={entry.key}>{heading}<div className="register-item">{form || <WorkspaceLink className="register-row" to={{page:'register', bulk:job.id}} onNavigate={onNavigate}>
            <span className="register-icon is-bulk"><Layers size={16} aria-hidden="true"/></span>
            <span className="register-name"><b>{job.name || bulkSubject(job)}</b><small>{['#'+job.id, job.name && bulkSubject(job), job.author].filter(Boolean).join(', ')}</small></span>
            <span className="register-meter"/>
            <span className={'register-step'+(busy ? ' is-busy' : job.status === 'failed' ? ' is-bad' : '')}>{jobs.label(job.status)}</span>
            <time>{timeOf(entry.created)}</time><ChevronRight size={16} aria-hidden="true"/>
          </WorkspaceLink>}{tools}</div></Fragment>;
        }
        const {work} = entry, step = nextStep(work.states ?? {}, work.count), {form, tools} = row('work', work.id, work.name, subject(work));
        return <Fragment key={entry.key}>{heading}<div className="register-item">{form || <WorkspaceLink className="register-row" to={{page:'register', work:work.id}} onNavigate={onNavigate}>
          <span className="register-icon">{step.tone === 'is-ready' ? <Check size={16} aria-hidden="true"/> : <ClipboardList size={16} aria-hidden="true"/>}</span>
          <span className="register-name"><b>{work.name || subject(work)}</b><small>{detail(work)}</small></span>
          <span className="register-meter"><WorkMeter states={work.states ?? {missing:work.count, pending:work.total-work.count}}/><small>남은 {work.count.toLocaleString()} / {work.total.toLocaleString()}행</small></span>
          <span className={'register-step '+step.tone}>{step.text}</span>
          <time>{timeOf(entry.created)}</time><ChevronRight size={16} aria-hidden="true"/>
        </WorkspaceLink>}{tools}</div></Fragment>;
      })}
      {!others.length ? <p className="std-none">지운 작업이 없습니다.</p> : !shown.length && <p className="std-none">조건에 맞는 작업이 없습니다. <button className="text-button" onClick={() => {setQuery(''); setKind('');}}>전체 보기</button></p>}</div>
    </section>}
    <footer className="register-foot">
      {removed ? <button className="text-button" onClick={() => look(false)}>작업 목록으로 돌아가기</button> : <>
        {!!entries.length && <span>다 신청한 작업은 저절로 빠지고, 쓰지 않을 작업은 신청하지 않고 지워도 됩니다.</span>}
        <button className="text-button" onClick={() => look(true)}>지운 작업 보기</button></>}
    </footer>
  </div>;
}
