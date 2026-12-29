import { useEffect, useState } from 'react';
import { AgentPanel, OpenAgent } from './AgentPanel';
import { ArrowLeft, RefreshCw } from 'lucide-react';
import { WorkTitle } from './WorkTitle';
import { WorkspaceLink } from '../WorkspaceLink';
import { LoadBar, toast } from '../ui';
import { workspaceHref } from '../navigation';
import type { WorkspaceRoute } from '../navigation';
import { handover } from './designs';
import { useUpdates } from './sync';
import { practice } from './api';
import DocumentReader from './DocumentReader';
import type { SourceTarget } from './governance';
import * as api from './recommendations';
import { CommandDialog, RecommendationAgent, useProgress } from './RecommendationAgent';
import type { Command } from './RecommendationAgent';
import { Conflicts, MetricsDialog, RowReview, SubmitReview } from './RecommendationReview';
import type { AppliedRow } from './RecommendationReview';
import './register.css';
import './recommendation.css';

type Nav = {onNavigate:(route:WorkspaceRoute)=>void};
const filters:Record<string,string> = {all:'전체',completed:'완료',unsupported:'근거 부족',duplicate:'중복',stale:'판 변경',failed:'실패·확인 필요',applied:'신청 가능'};
type Selection = Record<number,AppliedRow|null>;
type Page = Awaited<ReturnType<typeof api.board>>;
function selection(row:api.BoardRow):AppliedRow|null {
  if(!row.ready || !row.selected || !row.applied_version)return null;
  return {...row,...row.selected,applied_version:row.applied_version};
}

export default function RecommendationBoard({id,onNavigate}:Nav & {id:number}) {
  const {job,events,error:connection,refresh}=useProgress(id);
  const [mode,setMode]=useState('all'), [page,setPage]=useState(0);
  const [result,setResult]=useState<Page>();
  const [failure,setFailure]=useState(''), [problem,setProblem]=useState('');
  const [folded,setFolded]=useState(false), [compare,setCompare]=useState(false);
  const [selected,setSelected]=useState<Selection>({});
  const [line,setLine]=useState<number>(), [reading,setReading]=useState<SourceTarget>();
  const [command,setCommand]=useState<Command>();
  const [asking,setAsking]=useState<AppliedRow[]>();
  const [busy,setBusy]=useState(false);
  const [metrics,setMetrics]=useState(false);
  useUpdates(true, 'requests', refresh);
  useUpdates(true, 'dictionary', () => {
    if (asking || Object.keys(selected).length) toast('사전이 바뀌어 선택을 해제했습니다. 현재 원천에서 용어를 확인하세요.', {tone:'info'});
    setSelected({});
    setAsking(undefined);
    refresh();
  });
  async function reopen(row:api.BoardRow) {
    if (!row.design || busy) return;
    setBusy(true);
    try {
      const work = await handover(row.design, {lines:[row.line]});
      onNavigate({page:'register', work:work.id});
    } catch(e) {setProblem((e as Error).message);}
    finally {setBusy(false);}
  }
  const lines=Object.keys(selected).map(Number);
  const ready=Object.values(selected).filter((r):r is AppliedRow=>!!r);
  useEffect(()=>{
    if(!job || compare)return;
    let live=true;
    api.board(id,mode,page).then(data=>{
      if(!live)return;
      if(page && page*100>=data.total){setPage(Math.max(0,Math.ceil(data.total/100)-1));return;}
      setResult(data);setFailure('');
      setSelected(previous=>{
        const next={...previous};
        for(const row of data.rows) {
          const saved=next[row.line];
          if (row.batch || row.blocked) delete next[row.line];
          else if(saved && (!row.ready || saved.applied_version!==row.applied_version)) next[row.line]=null;
        }
        return next;
      });
    },e=>{if(live)setFailure(e.message);});
    return ()=>{live=false;};
  },[job,id,mode,page,compare]);
  function filter(next:string) {
    setResult(undefined);setMode(next);setPage(0);setCompare(false);
  }
  function move(to:number) {
    setResult(undefined);setPage(to);
  }
  async function pause() {
    if(!job || busy)return;
    setBusy(true);setProblem('');
    try {await api.post(id,'pause',{request_key:api.key(),job_revision:job.job_revision});}
    catch(e) {setProblem((e as Error).message);}
    finally {refresh();setBusy(false);}
  }
  async function again(n:number) {
    setLine(undefined);setProblem('');setBusy(true);
    const message=n+'행 다시 추천';
    try {
      const plan=await api.message(id,message,[n]);
      if(plan.action!=='suggest'){setProblem(plan.message);return;}
      setCommand({title:'재추천 실행',path:'resuggest',revision:plan.job_revision,
        description:n+'행 · '+plan.rows[0].path+' · 최대 '+plan.estimate+'회 (재시도 제외) · 적용값 유지',
        data:{message,lines:[n],scope_digest:plan.scope_digest}});
    } catch(e) {setProblem((e as Error).message);}
    finally {setBusy(false);}
  }
  if(!job)return <div className="std-page">{connection ? <p className="std-error" role="status">{connection}</p> : <LoadBar label="작업표를 읽는 중…"/>}
    {connection && <div className="gov-bar"><WorkspaceLink className="button-secondary" to={{page:'register'}} onNavigate={onNavigate}>신청 작업 목록</WorkspaceLink>
      <button className="button-quiet" onClick={refresh}><RefreshCw size={15}/>다시 연결</button></div>}</div>;
  const status=job.status;
  const issue=connection || failure || problem;
  const trial=practice?'실습 사전에서는 모델을 실행할 수 없습니다.':'';
  return <div className="std-page design-page bulk-board">
    <header className="work-head">
      <WorkspaceLink className="work-back" to={{page:'register'}} onNavigate={onNavigate} aria-label="최근 신청 작업" data-tip="최근 신청 작업"><ArrowLeft size={16}/></WorkspaceLink>
      <div className="work-title"><WorkTitle key={job.id} kind="bulk" id={job.id} name={job.name} fallback={'대량 추천 #'+job.id} renamed={refresh}
        tag={<>{job.name && <span className="work-state">#{job.id}</span>}<span className="work-state" role="status">{api.label(status)}{job.reason && ', '+api.label(job.reason)}</span></>}/>
        <p>{job.author && job.author+', '}{status==='draft' ? '추천 대상 '+job.target+'행, 문서 '+job.documents.length+'개, 예상 '+job.estimate.logical_calls_before_retries+'회 (재시도 제외), '+(job.prompt || '지시 없음') :
          '원천 적용 '+job.applied+'행, 신청 '+job.submitted+'행'}</p></div>
      <span className="std-spacer"/>
      <button className="button-quiet" aria-label="진행 새로고침" data-tip="진행 새로고침" onClick={refresh}><RefreshCw size={15}/></button>
      <button className="button-quiet" onClick={()=>setMetrics(true)}>작업 측정값</button>
      {status==='draft' && <button className="button-primary" disabled={practice} data-tip={trial || undefined}
        onClick={()=>setCommand({title:'추천 시작',path:'start',revision:job.job_revision,description:job.prompt || '기본 지시'})}>추천 시작</button>}
      {['queued','running'].includes(status) && <button className="button-secondary" disabled={busy} onClick={pause}>일시 정지</button>}
      {['paused','partial'].includes(status) && <button className="button-quiet"
        onClick={()=>setCommand({title:'남은 실행 취소',path:'cancel',revision:job.job_revision})}>남은 실행 취소</button>}
      {status==='paused' && <button className="button-primary"
        onClick={()=>setCommand({title:'작업 재개',path:'resume',revision:job.job_revision,description:'대기 중인 단계부터 이어갑니다. 전송 미확인 단계는 별도로 재시도하세요.'})}>작업 재개</button>}
    </header>
    {trial && <p className="std-note">{trial}</p>}
    {issue && <p className="std-error" role="alert">{issue} <button className="text-button" onClick={()=>{setProblem('');refresh();}}>다시 조회</button></p>}
    {['paused','partial'].includes(status) && !!job.retryable.length && <details open className="bulk-retry">
      <summary>재시도 가능 {job.retryable.length}건 · 한 단계씩 확인</summary>
      {job.retryable.map((s,i)=>{
        const title='묶음 '+s.group_id+' · '+(s.line?s.line+'행 · ':'')+api.label(s.stage)+' · '+api.label(s.status);
        return <p key={i}>{title} {api.label(s.reason)} <button className="text-button" onClick={()=>setCommand({
          title:'단계 재시도',path:'retry',revision:job.job_revision,risk:s.status==='unknown_delivery',
          description:title+' · 1회 예상 (재전송 제외). 대기 중인 후속 단계도 재개합니다.',
          data:{group_id:s.group_id,line:s.line,stage:s.stage,conflict:s.conflict},
        })}>재시도 확인</button></p>;
      })}
    </details>}
      <AgentPanel folded={folded} toggle={()=>setFolded(!folded)}>
        <RecommendationAgent job={job} events={events} lines={lines} filter={filter} command={setCommand} read={setReading} open={setLine}/>
      <section className="term-sheet bulk-sheet" aria-label="원천 작업표와 충돌">
      <div className="term-toolbar">
        {folded && <OpenAgent busy={['queued','running','pausing'].includes(status)} state={status==='draft' ? undefined : api.label(status)} open={()=>setFolded(false)}/>}
        <button className="button-secondary" aria-pressed={compare} onClick={()=>setCompare(!compare)}>{compare?'작업표 보기':'충돌 검토'}</button>
        <span>선택 {lines.length}행 · 적용 전 {lines.length-ready.length}행</span>
        {!!lines.length && <button className="text-button" onClick={()=>setSelected({})}>선택 해제</button>}
        <span className="std-spacer"/>
        <button className="button-primary" disabled={!ready.length} data-tip={!ready.length?'적용한 행을 선택하세요.':undefined}
          onClick={()=>setAsking(ready)}>{ready.length}행 신청 검토</button>
      </div>
        {compare ? <Conflicts job={job} open={setLine} review={(key,revision)=>setCommand({
          title:'AI 의미 대조',path:'conflicts/'+key+'/review',revision,description:'후보 설명을 한 번 대조합니다. 결과를 보고 원천별 용어를 구분하세요.'})}/> :
          <>
            <div className="bulk-filters">{Object.entries(filters).map(([k,v])=>
              <button key={k} aria-pressed={mode===k} onClick={()=>filter(k)}>{v}</button>)}</div>
            {mode==='unsupported' && <p className="std-note">행을 체크한 뒤 도우미에 검색할 말과 ‘다시 추천’을 적으세요.
              자료를 추가하려면 <WorkspaceLink className="text-button" to={{page:'mapping'}} onNavigate={onNavigate}>원천 마스터</WorkspaceLink>에서 새 초안을 만드세요.</p>}
            <div className="std-table-wrap bulk-scroll" tabIndex={0} role="region" aria-label="원천 작업표">
              <table className="std-table term-table"><thead><tr>
                <th>선택</th><th>원천 행 · 컬럼</th><th>진행</th><th>저장 용어</th>
                <th className="term-col is-standard">표준 용어 추천<small>기존 용어 사전</small></th>
                <th className="term-col is-nonstandard">비표준 용어 추천<small>단어 조합, 새 표현</small></th><th className="term-col term-final">확정 용어<small>원천 적용값</small></th>
              </tr></thead><tbody>{result?.rows.map(r=><tr key={r.line} className={r.line in selected?'is-picked':''}>
                <td><input type="checkbox" aria-label={r.line+'행 선택'} disabled={!!r.batch && !(r.line in selected)} checked={r.line in selected}
                  onChange={e=>{const next={...selected};if(e.target.checked)next[r.line]=selection(r);else delete next[r.line];setSelected(next);}}/></td>
                <td><button className="text-button bulk-column" aria-label={r.line+'행 후보 비교'} onClick={()=>setLine(r.line)}>{r.line} · {r.column}</button>
                  <small>{[r.system,r.schema,r.table].filter(Boolean).join('.')}</small></td>
                <td>{api.label(r.execution_state)}<small>묶음 {r.group_id}</small></td>
                <td>{r.name || '—'}</td>
                {(['standard','nonstandard'] as const).map(kind=><td key={kind} className={'term-col is-'+kind}>
                  {r[kind].length ? <button className="text-button" onClick={()=>setLine(r.line)}>{r[kind].join(' · ')}</button>:
                    kind==='standard' && r.execution_state==='completed' && !r.dictionary?.length?'맞는 표준 용어 없음':'—'}
                  {kind==='standard' && !!r.dictionary?.length && <button className="text-button term-dictionary" onClick={()=>setLine(r.line)}>이름 일치 · {r.dictionary.join(' · ')}</button>}
                  {kind==='nonstandard' && !!r.composed?.length && <button className="text-button term-dictionary" onClick={()=>setLine(r.line)}>단어 조합 · {r.composed.join(' · ')}</button>}</td>)}
                <td className="term-final"><b>{r.selected?.name || '—'}</b>
                  {r.selected && <small>{[r.selected.english,r.selected.abbr].filter(Boolean).join(' · ')}</small>}<small>{r.batch?'신청 #'+r.batch:r.applied_version?'판 '+r.applied_version:''}</small>
                  {r.blocked && <><small>{r.blocked}</small><button className="text-button" disabled={busy}
                    onClick={()=>reopen(r)}>현재 원천으로 등록 계속</button></>}</td>
              </tr>)}</tbody></table>
              {!result?.rows.length && (result ? <p className="std-note">해당 행이 없습니다.</p> : <LoadBar label="작업표를 불러오는 중…"/>)}
            </div>
            <div className="design-footer">
              <span>{result?.total ?? '…'}행 · 원천 행 번호를 눌러 비교하고 적용하세요.</span><span className="std-spacer"/>
              <button className="button-secondary" disabled={!page || !result} onClick={()=>move(page-1)}>이전</button>
              {page+1} / {Math.max(1,Math.ceil((result?.total || 0)/100))}
              <button className="button-secondary" disabled={!result || (page+1)*100>=result.total} onClick={()=>move(page+1)}>다음</button>
            </div>
          </>}
      </section></AgentPanel>
    {metrics && <MetricsDialog id={id} close={()=>setMetrics(false)}/>}
    {command && <CommandDialog job={job} command={command} close={()=>setCommand(undefined)} refresh={refresh}/>}
    {line && <RowReview key={line} id={id} line={line} close={()=>setLine(undefined)} read={setReading} again={again}
      applied={row=>{
        if (row.blocked) {
          setSelected(prev=>{const next={...prev};delete next[row.line];return next;});setLine(undefined);
          toast(row.line+'행 원천 적용 · '+row.blocked,{tone:'info'});refresh();return;
        }
        setSelected({...selected,[row.line]:row});setLine(undefined);
        toast(row.line+'행에 '+row.name+'을 적용하고 신청 대상으로 선택했습니다.');refresh();}}/>}
    {reading && <DocumentReader target={reading} close={()=>setReading(undefined)}/>}
    {asking && <SubmitReview rows={asking} id={id} unfinished={job.target-(job.counts.completed || 0)}
      close={()=>setAsking(undefined)} done={r=>{const route:WorkspaceRoute={page:'candidates',batch:r.batch};
        toast('원천 '+r.rows+'행 · 용어 '+r.count+'건을 신청했습니다.',{action:{label:'신청 #'+r.batch+' 보기',href:workspaceHref(route),run:()=>onNavigate(route)}});
        setSelected({});setAsking(undefined);refresh();}}/>}
  </div>;
}
