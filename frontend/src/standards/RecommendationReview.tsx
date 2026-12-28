import { useEffect, useState } from 'react';
import { LoadBar, Modal, toast } from '../ui';
import { getDictionary, RequestError, rememberName, rememberedName } from './api';
import type { SourceTarget } from './governance';
import type { Candidate } from './register';
import { Citation } from './AgentPanel';
import * as api from './recommendations';
import { CompareCell } from './TermColumns';
import EntryEditor from './EntryEditor';
import type { Edit } from './EntryEditor';
import { recommendations } from './RegistrationCells';
import { nonstandard, TermName, WordRequests } from './TermPieces';
import TermReview from './TermReview';

const fields = ['name','english','abbr','domain','definition'] as const;
type Differences = Record<string,{before:string;after:string}>;
type Checks = {differences?:Differences; merge_groups?:number[][]; existing_terms?:Record<string,number>};
function checks(error:unknown):Checks {
  return error instanceof RequestError && error.status===409 && typeof error.detail==='object' && error.detail ?
    error.detail as Checks : {};
}

export type AppliedRow = api.Applied & Pick<api.BoardRow,'line'|'system'|'schema'|'table'|'column'> & {applied_version:number};
type ReviewProps = {
  id:number;line:number;close:()=>void;read:(target:SourceTarget)=>void;applied:(row:AppliedRow)=>void;
  again:(line:number)=>void;
};

export function RowReview({id,line,close,read,applied,again}:ReviewProps) {
  const [row,setRow]=useState<api.RowDetail>();
  const [candidate,setCandidate]=useState<Candidate>();
  const [values,setValues]=useState<Partial<api.Values>>({});
  const [estimates,setEstimates]=useState(false);
  const [diff,setDiff]=useState<Differences>();
  const [confirmed,setConfirmed]=useState(false);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [key,setKey]=useState(api.key);
  const [word,setWord]=useState<Edit>(), [waiting,setWaiting]=useState<string[]>([]);
  useEffect(()=>{
    let live=true;
    api.detail(id,line).then(r=>{if(live)setRow(r);},e=>{if(live)setError(e.message);});
    return ()=>{live=false;};
  },[id,line]);
  function reset() {
    setDiff(undefined);setConfirmed(false);setError('');setKey(api.key());
  }
  function pick(c:Candidate) {
    reset();setCandidate(c);setValues({});setEstimates(false);
  }
  async function choose() {
    if(!row?.candidate_revision || !row.proposal || !candidate || busy) return;
    setBusy(true);setError('');
    try {
      const result=await api.post<api.Applied & {applied_version:number}>(id,'rows/'+line+'/choose',{
        request_key:key, version:row.choice?.applied_version ?? row.input.version, candidate_revision:row.candidate_revision,
        origin:candidate.origin, number:(row.proposal[candidate.origin] ?? []).indexOf(candidate)+1, values,
        accept_estimates:estimates,confirm_replace:!!diff && confirmed,
      });
      applied({...row.input,...result});
    } catch(e) {setError((e as Error).message);setDiff(checks(e).differences);setConfirmed(false);setBusy(false);}
  }
  async function request(text:string) {
    setError('');
    try {
      setWord({mode:'add',seed:{name:text},base:(await getDictionary()).words?.fingerprint ?? null,label:[row?.input.table,row?.input.column].filter(Boolean).join('.').slice(0,120),
        note:'표준 단어가 아닌 말입니다. 뜻과 영문 약어를 적어 신청하세요. 승인되면 이 말을 넣은 용어를 신청할 수 있습니다.'});
    } catch(e) {setError((e as Error).message);}
  }
  const changed=values.name!==undefined && values.name.trim()!==candidate?.name;
  const proposal=row?.proposal;
  const lists=recommendations(proposal);
  if(word)return <EntryEditor kind="words" edit={word} close={()=>setWord(undefined)} done={receipt=>{
    setWaiting([...waiting,word.seed!.name!]);setWord(undefined);toast('단어 신청 #'+receipt.batch+'을 승인 관리로 보냈습니다.');
  }}/>;
  return <Modal open size="lg" title={line+'행 · 후보 비교와 적용'} onClose={()=>{if(!busy)close();}}
    subtitle={row && [row.input.system,row.input.schema,row.input.table,row.input.column,api.label(row.state)].filter(Boolean).join(' · ')}
    footer={<div className="std-dialog-foot">
      {error && <p role="alert" className="std-error">{error}</p>}
      {row && !row.choice?.batch && ['completed','needs_review','failed'].includes(row.state) &&
        <button className="text-button" disabled={busy} onClick={()=>again(line)}>이 행 다시 추천</button>}
      <span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>닫기</button>
      <button className="button-primary" disabled={busy || !candidate || (!!diff && !confirmed)} onClick={choose}>선택 적용</button>
    </div>}>
    {!row && !error && <LoadBar label="행과 근거를 확인하는 중…"/>}
    {row && <div className="bulk-review">
      <div className="prior-term">초안 저장값 · {fields.map(k=>row.input[k]).filter(Boolean).join(' · ') || '없음'}
        {row.choice && <p><b>적용값 · {row.choice.generation}차 추천 · 원천 판 {row.choice.applied_version}</b>{' '}
          {row.selected ? fields.map(k=>row.selected?.[k]).filter(Boolean).join(' · ') : '원천 변경됨'}</p>}</div>
      {row.state==='stale' && <p className="std-error">원천이나 자료가 바뀌었습니다. 최신 목록에서 다시 준비하세요.</p>}
      <details><summary>단계별 기록과 이전 추천 비교</summary>
        {row.steps.map(s=><div className="bulk-history" key={s.generation+s.stage}>
          {(s.stage==='standard' || s.result?.dictionary) && row.instructions[s.generation] && <p>담당자 지시 · {row.instructions[s.generation]}</p>}
          <b>{s.generation}차 · {api.label(s.stage)} · {api.label(s.status)} {api.label(s.reason)}</b>
          {s.result && [...s.result.standard,...(s.result.dictionary ?? []),...s.result.nonstandard].map(c=><p key={c.origin+c.name}>
            {api.label(c.origin)} · {fields.map(k=>c[k]).filter(Boolean).join(' · ')} {c.citation}</p>)}
        </div>)}</details>
      {row.state==='needs_review' && <p className="std-note is-warn">현재 추천은 검토가 끝나지 않았습니다. 작업표에서 실패한 단계를 재시도하거나 추가 지시와 함께 다시 추천하세요.</p>}
      {proposal && <>
        <div className="bulk-comparison">{(['standard','nonstandard'] as const).map(kind=><div key={kind}>
          <strong>{kind==='standard'?'표준 용어 추천 · 기존 용어 사전':'비표준 용어 추천 · 단어 조합과 새 표현'}</strong>
          {lists[kind].map((c,i)=><div className="bulk-candidate" key={i}>
            <button className="button-secondary" aria-pressed={c===candidate} disabled={!row.candidate_revision || !!row.choice?.batch || busy}
              onClick={()=>pick(c)}><span><TermName name={c.name} pieces={c.pieces}/></span></button> {c.domain}
            <WordRequests pieces={c.pieces} waiting={waiting} disabled={busy} request={request}/>
            <p>{c.definition}</p>
            {c.basis && <small>{c.basis}</small>}
            {c.reason && <p>AI 추천 이유 · {c.reason}</p>}
            {c.comparison && <p>AI 의견 · {c.comparison}</p>}
            {c.target && <Citation text={c.citation ?? ''} open={()=>read(c.target!)}/>}
            <CompareCell items={c.compare}/>
          </div>)}
          {proposal.errors[kind] && <p className="std-note is-warn">{proposal.errors[kind]}</p>}
        </div>)}</div>
        <p>AI 검토 · {proposal.review || proposal.errors.review || '검토 전'}</p>
      </>}
      {candidate && <fieldset className="gov-form bulk-fields" disabled={busy}>
        <legend>{candidate.name} 적용값</legend>
        {!changed && !!nonstandard(candidate.pieces).length && <p className="wide std-note is-warn">
          {candidate.pieces?.some(piece=>piece.uncertain)?'단어 경계가 모호합니다. 이름을 편집해 단어 사이를 띄어 주세요.':
            '비표준 단어가 있어 적용해도 바로 신청할 수 없습니다. 위에서 비표준 단어를 눌러 먼저 신청하세요.'}</p>}
        {!!Object.keys(candidate.draft_fields ?? {}).length && !changed && <label className="wide std-check">
          <input type="checkbox" checked={estimates} onChange={e=>{reset();setEstimates(e.target.checked);}}/>
          AI 추정값 확인 후 포함 · {Object.entries(candidate.draft_fields!).map(([k,v])=>api.label(k)+' '+v).join(' · ')}</label>}
        {changed && <p className="wide std-note is-warn">이름을 바꾸면 인용이 해제됩니다. 설명을 다시 적어 주세요. 빈 영문명·약어·도메인은 사전으로 다시 계산합니다.</p>}
        {fields.map(k=>{
          const estimate=estimates && k!=='name' && k!=='definition' ? candidate.draft_fields?.[k] : '';
          const value=values[k] ?? (changed?'':candidate[k] || estimate || '');
          const change=(v:string)=>{reset();setValues(k==='name'?{name:v}:{...values,[k]:v});if(k==='name')setEstimates(false);};
          return <label key={k} className={k==='definition'?'wide':''}>{api.label(k)}
            {k==='definition'?<textarea value={value} rows={2} onChange={e=>change(e.target.value)}/>:
              <input value={value} onChange={e=>change(e.target.value)}/>}</label>;
        })}
        {diff && <div className="wide">{Object.entries(diff).map(([k,d])=><p key={k}>{api.label(k)} · {d.before} → {d.after}</p>)}
          <label className="std-check"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>직접 편집한 값을 위와 같이 교체합니다</label></div>}
      </fieldset>}
    </div>}
  </Modal>;
}

export function SubmitReview({id,rows,close,done,unfinished}:{id:number;rows:AppliedRow[];close:()=>void;
  done:(receipt:{batch:number;count:number;rows:number})=>void;unfinished:number}) {
  const [by,setBy]=useState(rememberedName), [note,setNote]=useState('');
  const [error,setError]=useState(''), [busy,setBusy]=useState(false);
  const [required,setRequired]=useState<Checks>({});
  const [merge,setMerge]=useState(false), [existing,setExisting]=useState(false);
  const [key,setKey]=useState(api.key);
  function reset() {
    setRequired({});setMerge(false);setExisting(false);setError('');setKey(api.key());
  }
  async function submit(selected:AppliedRow[]) {
    setBusy(true);setError('');
    try {
      const result=await api.post<{batch:number;count:number;rows:number}>(id,'submit',{
        request_key:key,author:by.trim(),note,lines:selected.map(r=>r.line),
        versions:Object.fromEntries(selected.map(r=>[r.line,r.applied_version])),
        merge_groups:merge?required.merge_groups:[],existing_terms:existing?required.existing_terms:{},
      });
      rememberName(by);done(result);
    } catch(e) {
      const more=checks(e);
      if(more.merge_groups){setRequired({merge_groups:more.merge_groups});setMerge(false);setExisting(false);}
      if(more.existing_terms){setRequired({...required,existing_terms:more.existing_terms});setExisting(false);}
      setError((e as Error).message);setBusy(false);
    }
  }
  return <TermReview rows={rows} by={by} setBy={value=>{setBy(value);setKey(api.key());}} note={note}
    setNote={value=>{setNote(value);setKey(api.key());}} error={error} busy={busy} confirm={submit} close={close}
    selectionChanged={reset} blocked={!!required.merge_groups && !merge || !!required.existing_terms && !existing}
    checks={<div className="bulk-checks">
      <p>전체 작업 중 추천 미완료 {unfinished}행 · 적용한 판만 신청합니다.</p>
      {required.merge_groups && <label><input type="checkbox" disabled={busy} checked={merge} onChange={e=>setMerge(e.target.checked)}/>
        다른 테이블의 동명 용어를 같은 의미로 합칩니다 · {required.merge_groups.map(group=>group.join(', ')+'행').join(' / ')}</label>}
      {required.existing_terms && <label><input type="checkbox" disabled={busy} checked={existing} onChange={e=>setExisting(e.target.checked)}/>
        기존 승인 용어 변경을 확인했습니다 · {Object.entries(required.existing_terms).map(([line,term])=>line+'행 → 사전 '+term+'행').join(' / ')}</label>}
    </div>}/>;
}

export function Conflicts({job,open,review}:{job:api.Detail;open:(line:number)=>void;review:(id:string,revision:number)=>void}) {
  const [page,setPage]=useState(0);
  const [report,setReport]=useState<api.Report>();
  const [error,setError]=useState('');
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{
    let live=true;
    setError('');
    api.conflicts(job.id,page).then(result=>{if(live)setReport(result);},e=>{if(live)setError(e.message);});
    return ()=>{live=false;};
  },[job.id,job.job_revision,job.applied,job.submitted,page,refresh]);
  return <section className="bulk-conflicts">
    <div className="design-footer">
      {report && <b>충돌 {report.total}묶음 · 미완료 또는 판 변경 {report.missing.length}행</b>}
      <button className="text-button" onClick={()=>setRefresh(refresh+1)}>다시 대조</button>
      <span className="std-spacer"/>
      <button className="button-secondary" disabled={!page} onClick={()=>setPage(page-1)}>이전</button>
      {page+1}쪽
      <button className="button-secondary" disabled={!report || (page+1)*10>=report.total} onClick={()=>setPage(page+1)}>다음</button>
    </div>
    {error && <p role="alert" className="std-error">{error}</p>}
    {report?.items.map(g=><details key={g.id}>
      <summary>{g.members[0].name} · {g.lines.length}행 · {g.reasons.map(api.label).join(' / ')} {g.review && ' · AI '+api.label(g.review.status)}</summary>
      {g.review?.opinion && <p>후보 설명 기반 AI 의견 · {g.review.opinion.note}
        {g.review.opinion.citations.map(c=><small key={c.id}> {g.members[c.id-1]?.line}행 “{c.quote}”</small>)}</p>}
      {!g.review && g.members.length<=12 && g.reasons.some(r=>!['duplicate','schema'].includes(r)) &&
        <button className="button-secondary" disabled={!['completed','partial'].includes(job.status)}
          onClick={()=>review(g.id,report.job_revision)}>AI 의미 대조 · 1회</button>}
      {g.members.map((m,i)=><div className="bulk-history" key={i}>
        <button className="text-button" onClick={()=>open(m.line)}>{m.line}행 · {[m.system,m.schema,m.table,m.column].filter(Boolean).join('.')}</button>
        <p>{api.label(m.origin)} · {fields.map(k=>m[k]).filter(Boolean).join(' · ')} {m.citation}
          {!!m.estimates.length && ' · 추정 '+m.estimates.map(api.label).join(', ')}</p>
      </div>)}
    </details>)}
  </section>;
}

export function MetricsDialog({id,close}:{id:number;close:()=>void}) {
  const [data,setData]=useState<api.Metrics>();
  const [error,setError]=useState('');
  const [reviewed,setReviewed]=useState(''), [adopted,setAdopted]=useState('');
  useEffect(()=>{
    let live=true;
    api.metrics(id).then(r=>{if(live)setData(r);},e=>{if(live)setError(e.message);});
    return ()=>{live=false;};
  },[id]);
  const denominator=Number(reviewed), numerator=Number(adopted);
  const valid=!!data && Number.isInteger(denominator) && denominator>0 && denominator<=data.rows &&
    adopted!=='' && Number.isInteger(numerator) && numerator>=0 && numerator<=denominator;
  const ratio=valid ? numerator/denominator : null;
  function download() {
    if(!data)return;
    const human=valid ? {reviewed:denominator,adopted:numerator,rate:ratio}:null;
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([JSON.stringify({...data,human_acceptance:human},null,2)],{type:'application/json'}));
    link.download='recommendation-metrics.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  }
  const counts=(record:Record<string,number>)=>Object.entries(record).map(([k,n])=>api.label(k)+' '+n).join(' · ') || '없음';
  const latency=(d:api.Metrics['latency_ms'])=>[d.p50,d.p95,d.p99].map(t=>t ?? '—').join(' / ');
  return <Modal open size="lg" title="작업 측정값" onClose={close}
    subtitle="창을 연 시점의 집계입니다. 원문, 원천 이름, 지시와 모델 식별자는 저장 파일에 포함되지 않습니다."
    footer={<div className="std-dialog-foot"><button className="button-quiet" onClick={close}>닫기</button>
      <button className="button-primary" disabled={!data || (!!(reviewed || adopted) && !valid)} onClick={download}>집계 JSON 저장</button></div>}>
    {error && <p role="alert" className="std-error">{error}</p>}
    {data && <div className="bulk-review">
      <p><b>{api.label(data.status)} · {data.rows}행</b>　첫 검토 {data.first_review_ms===null?'미측정':data.first_review_ms+' ms'} · 실행 {data.usage.seconds.toFixed(2)}초 · {counts(data.states)}</p>
      <div className="std-table-wrap"><table className="std-table"><thead><tr><th>단계</th><th>전송</th><th>요청 바이트</th><th>지연 p50 / p95 / p99 (ms)</th></tr></thead>
        <tbody>{[...Object.entries(data.stages),['전체',{...data.usage,latency_ms:data.latency_ms}] as const].map(([stage,v])=>
          <tr key={stage}><td>{api.label(stage)}</td><td>{v.attempts}</td><td>{v.request_bytes.toLocaleString()}</td><td>{latency(v.latency_ms)}</td></tr>)}</tbody>
      </table></div>
      <p>지연 측정 {data.timed}회 · 429 응답 {data.http_429}회 · 5xx 응답 {data.http_5xx}회 · {counts(data.outcomes)}</p>
      <p>미신청 행 중 대조 제외 {data.missing}행 · 충돌 사유별 묶음 수 (중복 가능) · {counts(data.conflict_reasons)}</p>
      <p>원천에 적용한 후보 (직접 수정 포함) · {counts(data.choices)}</p>
      <div className="gov-form">
        <p className="wide">사람 채택률 · 검토자가 원문과 대조한 결과를 입력하세요. 두 칸을 비우면 미측정으로 저장합니다.</p>
        <label>직접 검토한 행 수<input type="number" min={1} max={data.rows} value={reviewed} onChange={e=>setReviewed(e.target.value)}/></label>
        <label>그중 수정 없이 채택한 행 수<input type="number" min={0} max={denominator} value={adopted} onChange={e=>setAdopted(e.target.value)}/></label>
        <output>{ratio===null ? (reviewed || adopted?'대상 수와 채택 수를 확인하세요.':'미측정') : (ratio*100).toFixed(1)+'%'}</output>
      </div>
    </div>}
  </Modal>;
}
