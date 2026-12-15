import { Fragment, useEffect, useState } from 'react';
import { Check, Network, CircleAlert, ChevronDown, Inbox, RefreshCw, Search, Sparkles } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import RelationExplorer from './RelationExplorer';
import type { Point } from './RelationExplorer';
import ImpactPreview from './ImpactPreview';
import { practice, savedAt, sourcePathText } from './api';
import { labels } from './EntryEditor';
import { actions, decide, getImpact, getBatches, getChanges, kinds } from './governance';
import type { Batch, Change, Decision, Impact } from './governance';
import { inspect, modelStatus, useQueue } from './ai';
import type { Opinion } from './ai';
import './standards.css';
import './catalog.css';

const PAGE = 50;

function fieldValue(entry: Change['before'], key: keyof typeof labels) {
  if (key === 'sources') return entry?.sources?.map(sourcePathText).join(', ') || '';
  const value = entry?.[key];
  return Array.isArray(value) ? value.join(', ') : String(value ?? '');
}

function summary(item: Change) {
  const entry = item.after || item.before;
  if (item.action === 'edit') {
    const fields = (Object.keys(labels) as (keyof typeof labels)[]).filter(k => fieldValue(item.before,k) !== fieldValue(item.after,k));
    const key = fields[0];
    if (key) return <>
      {item.kind === 'domains' && key === 'domain' ? '표준도메인' : labels[key]}{' '}
      <del>{fieldValue(item.before,key) || '미지정'}</del> → <ins>{fieldValue(item.after,key) || '비우기'}</ins>
      {fields.length > 1 && ' 외 ' + (fields.length-1) + '건'}
    </>;
  }
  if (item.kind === 'domains') return item.action === 'delete' && item.linked_terms ? '사용 중인 규격 · 대체 선택 필요' : entry?.domain;
  return [entry?.abbr, item.kind === 'terms' ? entry?.domain : entry?.english, entry?.classifier === 'Y' && '분류어'].filter(Boolean).join(' · ') || entry?.description || '세부 내용 확인';
}

function Delta({ item }: { item: Change }) {
  return <div className="gov-delta">{(Object.keys(labels) as (keyof typeof labels)[]).map(key => {
    const a = fieldValue(item.before,key), b = fieldValue(item.after,key);
    if (a === b) return null;
    return <div key={key}><small>{item.kind === 'domains' ? key === 'name' ? '분류어' : '표준도메인' : labels[key]}</small>
      {item.before && <del>{a || '비어 있음'}</del>}{item.before && item.after && <span> → </span>}
      {item.after && <ins>{b || '비우기'}</ins>}</div>;
  })}{item.warnings.map(text => <span key={text} className="std-code is-warn">{text}</span>)}</div>;
}

function ReviewNote({opinion}: {opinion?: Opinion | string}) {
  if (!opinion) return null;
  if (typeof opinion === 'string') return <p className="std-error">{opinion}</p>;
  const match = opinion.comparison;
  return <div className={'gov-ai-note' + (opinion.attention ? ' is-warning' : '')}>
    <strong>AI 검토{opinion.attention && ' · 확인 필요'}</strong> {opinion.note}
    {match && <small>사전 대조 · {[match.name, match.abbr, match.domain, match.description].filter(Boolean).join(' · ')}</small>}
  </div>;
}

function ReviewDialog({ batch, selection, close, done }: {
  batch: Batch; selection: Change[] | null; close: () => void; done: (message: string) => void;
}) {
  const [trace,setTrace] = useState<Point>();
  const [reviewer, setReviewer] = useState(practice ? '실습 검토자' : '');
  const [key, setKey] = useState(practice ? 'practice' : '');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const count = selection?.length ?? batch.count;
  const deletes = selection?.filter(i => i.action === 'delete').length ?? batch.deletions;
  const warnings = selection?.filter(i => i.warnings.length).length ?? batch.warnings;
  const [impact,setImpact] = useState<Impact>();
  const [blocked,setBlocked] = useState('');
  const [replacements,setReplacements] = useState<Record<number,string>>({});
  const ids = selection?.map(i => i.id);
  const target = {batch:batch.id,...(ids ? {ids} : {all_pending:count})};
  const keyOfSelection = JSON.stringify(target);
  useEffect(() => {
    let live = true;
    setImpact(undefined);setBlocked('');setReplacements({});
    getImpact(JSON.parse(keyOfSelection)).then(result => {if(live) setImpact(result);},e => {if(live) setBlocked(e.message);});
    return () => {live = false;};
  },[keyOfSelection]);
  const missing = impact?.terms.filter(row => row.group && !replacements[row.before.line]).length ?? 0;
  const disabled = busy || !key.trim() || !reviewer.trim();
  async function submit(decision: Decision['decision']) {
    setBusy(true); setError('');
    try {
      await decide(key, {...target, reviewer, decision, note, impact:impact?.version, replacements});
      done('요청 #' + batch.id + ' · ' + count.toLocaleString() + '건을 ' + (decision === 'approved' ? '승인했습니다.' : '반려했습니다.'));
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  if (trace) return <RelationExplorer start={trace} close={() => setTrace(undefined)}/>;
  return <Modal open size="lg" submitOnEnter title={selection?.length === 1 ? selection[0].name + ' · ' + actions[selection[0].action] + ' 검토' : (selection ? '선택한 ' : '묶음 전체 ') + count.toLocaleString() + '건 처리'}
    subtitle={'요청 #' + batch.id + ' · ' + kinds[batch.kind] + ' · ' + batch.author + ' 요청' + (batch.label ? ' · ' + batch.label : '')}
    onClose={() => !busy && close()} footer={<div className="std-dialog-foot">
      <span role="status" className="std-dialog-status">{busy ? '처리 중…' : missing ? '대체 규격 '+missing+'건 선택 필요' :
        disabled ? '관리자 정보를 입력하세요.' : !note.trim() ? '반려하려면 검토 의견을 입력하세요.' : '검토 의견을 이력에 남깁니다.'}</span>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button><span className="std-spacer"/>
      <button className="button-secondary" disabled={disabled || !note.trim()} onClick={() => submit('rejected')}>반려</button>
      <button className="button-primary" disabled={disabled || !impact || !!missing} onClick={() => submit('approved')}><Check size={16}/>승인하고 반영</button>
    </div>}>
    <div className="gov-form">
      {!!deletes && <p className="wide std-note is-warn"><CircleAlert size={16}/> 승인하면 사전에서 {deletes}건이 삭제됩니다. 아래에서 연결된 용어와 대체 규격을 확인하세요.</p>}
      {selection ? <div className="wide review-diffs">
        {selection.map(item => <div key={item.id}>
          {selection.length > 1 && <strong>{item.name} · {actions[item.action]}</strong>}
          {item.action === 'edit' && item.kind === 'terms' && <small className="review-source">
            {item.after?.id} {item.after?.sources?.map(sourcePathText).join(' · ')}</small>}
          {item.before && impact?.versions?.[item.kind] && <button className="rel-launch" onClick={() =>
            setTrace({kind:item.kind,line:item.before!.line,version:impact.versions?.[item.kind]})}><Network size={15}/>{item.kind === 'terms' ? '승인본 사용처·근거' : '승인본 사용 용어'}</button>}
          <Delta item={item}/>
        </div>)}
      </div> : <p className={'wide std-note' + (deletes || warnings ? ' is-warn' : '')}>
        다른 페이지를 포함해 이 요청 전체를 처리합니다. 삭제 {deletes}건 · 주의 {warnings}건</p>}
      {blocked ? <p className="std-error wide" role="alert">{blocked}</p> : !impact ? <p className="wide">연결된 용어 확인 중…</p> :
        <ImpactPreview impact={impact} explore={line => setTrace({kind:'terms',line,version:impact.versions?.terms})} selected={replacements} change={setReplacements}/>}
      {!!missing && <p className="wide std-note is-warn">대체 규격을 선택하지 않은 용어가 {missing}건 있습니다.</p>}
      <label><span>관리자 이름</span><input required placeholder="검토 이력에 남을 이름" value={reviewer} maxLength={40} onChange={e => setReviewer(e.target.value)}/></label>
      {practice ? <p>실습 사전에만 반영됩니다.</p> : <label><span>관리자 키</span><input required type="password" autoComplete="off"
        placeholder="사전 PC의 .admin-key 또는 지정한 키" value={key} onChange={e => setKey(e.target.value)}/></label>}
      <label className="wide"><span>검토 의견 · 반려 시 필수<em className="gov-required"> *</em></span><textarea placeholder="반려 시 수정할 항목과 판단 근거를 적어 주세요." rows={3} maxLength={500} value={note} onChange={e => setNote(e.target.value)}/></label>
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </div>
  </Modal>;
}

function RequestDetails({item}: {item: Change}) {
  const entry = item.after ?? item.before;
  return <div className="review-context">
    <div><strong>요청 #{item.batch} · {item.author}</strong>
      <p>{item.label || '신청 사유 없음'}</p><small>{savedAt(item.submitted)}</small>
      {item.action === 'edit' && entry?.sources?.map(source => <code key={sourcePathText(source)}>{sourcePathText(source)}</code>)}
      {item.action === 'edit' && entry?.description && item.before?.description === entry.description && <p>{entry.description}</p>}
      {item.note && <p>{item.reviewer} · {item.note}</p>}
      {item.fingerprint && <small>판 {item.fingerprint}</small>}
    </div>
    <Delta item={item}/>
  </div>;
}

export default function StandardsReview({ history = false, initialQuery = '', initialBatch, onNavigate }: {
  history?: boolean; initialQuery?: string; initialBatch?: number; onNavigate: (route: WorkspaceRoute) => void;
}) {
  const [batches, setBatches] = useState<Batch[]>([]);
  const [id, setId] = useState<number | undefined>(initialBatch);
  const [page, setPage] = useState(0);
  const [query, setQuery] = useState(initialQuery);
  const [action, setAction] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [selection, setSelection] = useState<number[]>([]);
  const [expanded, setExpanded] = useState<number>();
  const [list, setList] = useState<{total: number; items: Change[]} | null>(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [dialog, setDialog] = useState<{batch:Batch; selection: Change[] | null}>();
  const [configured,setConfigured] = useState(false);
  const ai = useQueue<Opinion>(JSON.stringify([id,page,query,action,refresh,history]));
  function review() {
    ai.run(selection,5,async ids => {
      const data = await inspect(ids);
      return Object.fromEntries(data.reviews.map(item => [item.id,item]));
    });
  }
  useEffect(() => {
    if (history) return;
    let live = true;
    modelStatus().then(data => {if (live) setConfigured(data.configured);}, () => {if (live) setConfigured(false);});
    return () => {live = false;};
  }, [history,refresh]);

  useEffect(() => {
    let live = true;
    setList(null); setSelection([]); setExpanded(undefined); setError('');
    const params = new URLSearchParams({status: history ? 'history' : 'pending', offset: String(page * PAGE), q: query, action});
    if (!history && id) params.set('batch', String(id));
    const timer = window.setTimeout(() => {
      Promise.all([getChanges(params),history ? [] : getBatches()]).then(([rows,groups]) => {
        if (!live) return;
        if (!history && id && !groups.some(b => b.id === id)) {
          setId(undefined); setPage(0);
          return;
        }
        setList(rows); setBatches(groups);
      }, e => {if (live) setError(e.message);});
    }, query ? 180 : 0);
    return () => {live = false; window.clearTimeout(timer);};
  }, [id, history, page, query, action, refresh]);

  function reload() {
    setPage(0); setRefresh(v => v+1);
  }
  const rows = list?.items ?? [];
  const selected = rows.filter(item => selection.includes(item.id));
  const byId = new Map(batches.map(batch => [batch.id,batch]));
  const group = history ? undefined : id ? byId.get(id) : batches.length === 1 ? batches[0] : undefined;
  const filtered = !!query || !!action || !!selection.length;
  const selectedBatch = byId.get(selected[0]?.batch);
  const oneBatch = rows.length > 0 && rows.every(row => row.batch === rows[0].batch);
  const total = batches.reduce((sum,b) => sum+b.count,0);
  return <div className="std-page review-page">
    {error && <p className="std-error" role="alert">{error}</p>}
    {message && <div className="gov-success" role="status">{message}
      <WorkspaceLink className="text-button" to={{page:'changes'}} onNavigate={onNavigate}>변경 이력 보기</WorkspaceLink>
      <WorkspaceLink className="text-button" to={{page:'dictionary'}} onNavigate={onNavigate}>사전 확인</WorkspaceLink>
      <button className="button-quiet" onClick={() => setMessage('')}>닫기</button></div>}
    <div className="review-filters">
      <label className="search-box"><Search size={15}/><input type="search" aria-label="변경 항목 검색" maxLength={200}
        value={query} placeholder="이름, 약어, 요청자, 사유" onChange={e => {setQuery(e.target.value); setPage(0);}}/></label>
      {!history && <select aria-label="신청 묶음" value={id ?? ''} onChange={e => {setId(Number(e.target.value) || undefined);setPage(0);}}>
        <option value="">전체 요청 · {total}건</option>
        {batches.map(b => <option key={b.id} value={b.id}>#{b.id} {b.author} · {kinds[b.kind]} {b.count}건 {b.label}</option>)}
      </select>}
      <div className="review-types" role="group" aria-label="변경 종류">
        {(['','add','edit','delete','warning'] as const).map(a => <button key={a} aria-pressed={action === a}
          onClick={() => {setAction(a); setPage(0);}}>{a === '' ? '전체' : a === 'warning' ? '주의' : actions[a]}</button>)}
      </div>
      {list && (history || action || query) && <span>{list.total.toLocaleString()}건</span>}
      <span className="std-spacer"/>
      {!history && !group && batches.length > 1 && !filtered && <small className="std-blank">요청을 고르면 그 요청을 한 번에 처리할 수 있습니다.</small>}
      {group && !filtered && group.count > 1 &&
        <button className="button-primary" disabled={!list} onClick={() => setDialog({batch:group,selection:null})}>
          요청 #{group.id} 전체 {group.count.toLocaleString()}건 처리</button>}
      <button className="button-quiet" aria-label="새로고침" data-tip="새로고침" onClick={reload}><RefreshCw size={15}/></button>
    </div>
    {selectedBatch && <div className="review-selection">
      <span>요청 #{selectedBatch.id} · {selectedBatch.author}{!oneBatch && ' · 같은 요청끼리 선택 가능'}</span>
      <button className="text-button" onClick={() => setSelection([])}>선택 해제</button>
      <span className="std-spacer"/>
      {configured && <button className="button-secondary" disabled={!!ai.progress} onClick={review}>
        <Sparkles size={15}/>선택 {selection.length}건 AI 검토</button>}
      <button className="button-primary" onClick={() => setDialog({batch:selectedBatch,selection:selected})}>선택 {selection.length}건 처리</button>
    </div>}
    {ai.progress && <div className="gov-bar"><span role="status">{ai.progress}</span><button className="text-button" onClick={ai.stop}>중지</button></div>}
    {!list && !error && <span className="std-blank" role="status">불러오는 중…</span>}
    {list && !rows.length && (!history && !total ? <div className="gov-empty"><Inbox size={24}/><h3>승인 대기 중인 요청이 없습니다</h3>
      <WorkspaceLink className="text-button" to={{page:'dictionary'}} onNavigate={onNavigate}>표준 사전 열기</WorkspaceLink></div> :
      <p className="std-none">{history && !query && !action ? '아직 처리한 요청이 없습니다.' : '조건에 맞는 항목이 없습니다.'}</p>)}
    {!!rows.length && <div className="std-table-wrap review-scroll"><table className="std-table review-table">
      <thead><tr>{!history && <th>{oneBatch ? <input type="checkbox" aria-label="현재 페이지 모두 선택"
        checked={selection.length === rows.length} onChange={e => setSelection(e.target.checked ? rows.map(i => i.id) : [])}/> : '선택'}</th>}
        <th>변경</th><th>대상</th><th>변경 내용 · 원천</th><th>확인 사항</th><th>요청자</th><th>{history ? '처리 결과' : '처리'}</th></tr></thead>
      <tbody>{rows.map(i => {
        const batch = byId.get(i.batch);
        const entry = i.after ?? i.before;
        const sources = entry?.sources ?? [];
        const checked = selection.includes(i.id);
        const open = i.id === expanded;
        const disabled = !!selectedBatch && selectedBatch.id !== i.batch;
        return <Fragment key={i.id}>
          <tr className={checked ? 'is-selected' : open ? 'is-expanded' : ''}>
            {!history && <td><input type="checkbox" aria-label={i.name + ' 선택'} checked={checked} disabled={disabled || !batch}
              onChange={e => setSelection(e.target.checked ? [...selection,i.id] : selection.filter(x => x !== i.id))}/></td>}
            <td><span className={'review-action is-' + i.action}>{actions[i.action]}</span><small>{kinds[i.kind]}</small></td>
            <td><button className="text-button gov-expand" aria-expanded={open} onClick={() => setExpanded(open ? undefined : i.id)}>
              <ChevronDown size={14}/>{i.name}{i.kind === 'domains' && ' ' + (i.before ?? i.after)?.domain}</button>
              {entry?.id && <small className="review-id">{entry.id}</small>}</td>
            <td><div className="review-summary" data-tip="대상 이름을 눌러 전체 변경 내용 보기">{summary(i)}</div>
              {!!sources.length && <code>{sourcePathText(sources[0])}{sources.length > 1 && ' 외 ' + (sources.length-1) + '건'}</code>}
              {!history && <ReviewNote opinion={ai.items[i.id]}/>}</td>
            <td>{!!i.warnings.length && <span className="review-warning">{i.warnings[0]}{i.warnings.length > 1 && ' 외 ' + (i.warnings.length - 1) + '건'}</span>}
              {i.linked_terms != null ? <span className="review-links">연결 용어 {i.linked_terms}건</span> : !i.warnings.length && <span className="std-blank">—</span>}</td>
            <td>{i.author} <small>#{i.batch} · {savedAt(i.submitted).slice(5)}</small></td>
            <td>{history ? <><b>{i.status === 'approved' ? '승인' : '반려'} · {i.reviewer}</b>
              <small>{savedAt(i.decided)}</small>{i.note && <small>{i.note}</small>}</> :
              <button className="button-secondary" aria-label={i.name + ' 검토'} disabled={!batch}
                onClick={() => batch && setDialog({batch,selection:[i]})}>검토</button>}</td>
          </tr>
          {open && <tr><td className="review-detail" colSpan={history ? 6 : 7}><RequestDetails item={i}/></td></tr>}
        </Fragment>;
      })}</tbody>
    </table></div>}
    {list && list.total > PAGE && <div className="std-more">
      <button className="button-secondary" disabled={!page} onClick={() => setPage(page-1)}>이전</button>
      {page+1} / {Math.ceil(list.total/PAGE)} 페이지
      <button className="button-secondary" disabled={(page+1)*PAGE >= list.total} onClick={() => setPage(page+1)}>다음</button>
      {!history && '페이지를 옮기면 선택이 해제됩니다.'}</div>}
    {dialog && <ReviewDialog {...dialog} close={() => setDialog(undefined)} done={msg => {setMessage(msg);setDialog(undefined);reload();}}/>}
  </div>;
}
