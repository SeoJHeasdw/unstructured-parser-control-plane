import { useEffect, useState } from 'react';
import { Check, Inbox, RefreshCw, Search, Sparkles } from 'lucide-react';
import { Modal } from '../ui';
import { WorkspaceLink } from '../WorkspaceLink';
import type { WorkspaceRoute } from '../navigation';
import { savedAt } from './api';
import { labels } from './EntryEditor';
import { actions, decide, getBatches, getChanges, kinds } from './governance';
import type { Batch, Change, Decision } from './governance';
import { inspect, modelStatus, setupHint, useQueue } from './ai';
import type { Opinion } from './ai';
import './standards.css';

const PAGE = 50;

function Delta({ item }: { item: Change }) {
  return <div className="gov-delta">{(Object.keys(labels) as (keyof typeof labels)[]).map(key => {
    const a = String(item.before?.[key] ?? ''), b = String(item.after?.[key] ?? '');
    if (a === b) return null;
    return <div key={key}><small>{labels[key]}</small>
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
  const [reviewer, setReviewer] = useState('');
  const [key, setKey] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const count = selection?.length ?? batch.count;
  const deletes = selection?.filter(i => i.action === 'delete').length ?? batch.deletions;
  const warnings = selection?.filter(i => i.warnings.length).length ?? batch.warnings;
  const disabled = busy || !key.trim() || !reviewer.trim();
  async function submit(decision: Decision['decision']) {
    setBusy(true); setError('');
    try {
      await decide(key, { batch: batch.id, reviewer, decision, note,
        ...(selection ? {ids:selection.map(i => i.id)} : {all_pending: count}) });
      done('요청 #' + batch.id + ' · ' + count + '건을 ' + (decision === 'approved' ? '승인했습니다.' : '반려했습니다.'));
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  return <Modal open title={(selection ? '선택한 후보 ' : '묶음 전체 ') + count.toLocaleString() + '건 처리'}
    subtitle={'요청 #' + batch.id + ' · ' + kinds[batch.kind] + ' · ' + batch.author + ' 요청'}
    onClose={() => !busy && close()} footer={<div className="std-dialog-foot">
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button><span className="std-spacer"/>
      <button className="button-secondary" disabled={disabled || !note.trim()} onClick={() => submit('rejected')}>반려</button>
      <button className="button-primary" disabled={disabled} onClick={() => submit('approved')}><Check size={16}/>승인하고 반영</button>
    </div>}>
    <div className="gov-form">
      <p className={'wide std-note' + (deletes || warnings ? ' is-warn' : '')}>
        {selection ? '선택한 항목만 처리합니다.' : '다른 페이지를 포함한 이 요청의 모든 대기 항목을 처리합니다.'}
        {' '}삭제 {deletes}건 · 주의 {warnings}건</p>
      <label>관리자 이름<input value={reviewer} maxLength={40} onChange={e => setReviewer(e.target.value)}/></label>
      <label>관리자 키<input type="password" autoComplete="off" value={key} onChange={e => setKey(e.target.value)}/></label>
      <p className="wide">사전 PC의 runtime/standards/.admin-key 또는 별도 지정한 키를 사용하세요. 공유 HTTP에서는 사전 PC에서 처리하는 것을 권장합니다.</p>
      <label className="wide">검토 의견 · 반려 시 필수<textarea rows={3} maxLength={500} value={note} onChange={e => setNote(e.target.value)}/></label>
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </div>
  </Modal>;
}

export default function StandardsReview({ history = false, initialQuery = '', onNavigate }: {
  history?: boolean; initialQuery?: string; onNavigate: (route: WorkspaceRoute) => void;
}) {
  const [batches, setBatches] = useState<Batch[]>([]);
  const [id, setId] = useState<number>();
  const [page, setPage] = useState(0);
  const [query, setQuery] = useState(initialQuery);
  const [action, setAction] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [selection, setSelection] = useState<number[]>([]);
  const [list, setList] = useState<{total: number; items: Change[]} | null>(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [dialog, setDialog] = useState<'all' | 'selected'>();
  const [configured,setConfigured] = useState(false);
  const batch = batches.find(i => i.id === id) ?? batches[0];

  const ai = useQueue<Opinion>(JSON.stringify([batch?.id,page,query,action,refresh,history]));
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
    if (history) return;
    let live = true;
    getBatches().then(rows => {
      if (live) { setBatches(rows); setLoaded(true); }
    }, e => { if (live) setError(e.message); });
    return () => {live = false;};
  }, [history, refresh]);

  useEffect(() => {
    setList(null); setSelection([]);
    if (!history && !batch) return;
    let live = true;
    const params = new URLSearchParams({ status: history ? 'history' : 'pending', offset: String(page * PAGE), q: query, action });
    if (!history) params.set('batch', String(batch.id));
    const timer = window.setTimeout(() => getChanges(params).then(rows => {
      if (live) setList(rows);
    }, e => { if (live) setError(e.message); }), query ? 180 : 0);
    return () => {live = false; window.clearTimeout(timer);};
  }, [batch, history, page, query, action, refresh]);

  function reset() {
    setError(''); setQuery(''); setAction(''); setPage(0); setSelection([]);
  }
  function reload() { reset(); setRefresh(v => v+1); }
  const empty = !history && !batch;
  return <div className="std-page">
    {error && <p className="std-error" role="alert">{error}</p>}
    {message && <p className="gov-success" role="status">{message}
      <WorkspaceLink className="text-button" to={{page:'changes'}} onNavigate={onNavigate}>변경 이력 보기</WorkspaceLink></p>}
    <section className="panel gov-panel">
      <div className="gov-bar">
        <h2>{history ? '처리 내역' : '승인 대기'} <small>{history ? list?.total.toLocaleString() : batches.reduce((n,b) => n+b.count, 0).toLocaleString()}건</small></h2>
        <span className="std-spacer"/>
        <button className="button-secondary" onClick={reload}><RefreshCw size={14}/>새로고침</button>
      </div>
      {empty ? loaded && <div className="gov-empty"><Inbox size={28}/><h3>검토할 후보가 없습니다</h3>
        <p>표준 사전에서 한 건씩 요청하거나 Excel로 후보를 모아 보낼 수 있습니다.</p>
        <WorkspaceLink className="text-button" to={{page:'dictionary'}} onNavigate={onNavigate}>표준 사전 열기</WorkspaceLink></div> :
        <div className={history ? '' : 'gov-layout'}>
          {!history && <aside className="gov-index" aria-label="요청 목록">{batches.map(b =>
            <button key={b.id} aria-pressed={batch.id === b.id} onClick={() => {reset(); setId(b.id);}}>
              <strong>{b.label || kinds[b.kind] + ' 변경'}<b>{b.count.toLocaleString()}</b></strong>
              <span>#{b.id} · {kinds[b.kind]} · {b.author}</span><small>{savedAt(b.submitted)}</small>
            </button>)}</aside>}
          <div className="gov-main">
            {!history && <div className="gov-bar"><h3>#{batch.id} {batch.label || kinds[batch.kind]}</h3>
              <span>추가 {batch.additions} · 수정 {batch.edits} · 삭제 {batch.deletions}</span>
              <span className="std-spacer"/>
              <button className="button-secondary" disabled={!list || !!action || !!query || !!selection.length}
                onClick={() => setDialog('all')}>묶음 전체 처리</button>
              <button className="button-primary" disabled={!selection.length} onClick={() => setDialog('selected')}>선택 {selection.length}건 처리</button>
            </div>}
            <div className="gov-bar">
              <label className="search-box"><Search size={15}/><input type="search" aria-label="변경 항목 검색" maxLength={200}
                value={query} placeholder="이름, 약어, 요청자 검색" onChange={e => {setQuery(e.target.value); setPage(0);}}/></label>
              {(['','add','edit','delete','warning'] as const).map(a => <button key={a} aria-pressed={action === a}
                className={'std-chip' + (action === a ? ' is-on' : '')} onClick={() => {setAction(a); setPage(0);}}>
                {a === '' ? '전체' : a === 'warning' ? '주의' : actions[a]}</button>)}
            </div>
            {!history && <div className="gov-ai">
              <div className="gov-bar">
                <button className="button-secondary" disabled={!configured || !selection.length || !!ai.progress} onClick={review}>
                  <Sparkles size={15}/>선택 {selection.length}건 AI 검토</button>
                {ai.progress && <><span role="status">{ai.progress}</span><button className="text-button" onClick={ai.stop}>중지</button></>}
                {!ai.progress && <span>유사어 · 중복 · 정의 충돌 · 도메인 불일치</span>}
              </div>
              <small>{configured ? '선택한 후보를 최대 5개씩 사전 항목과 대조합니다. 의견은 변경 내용 아래에 표시됩니다.' : setupHint}</small>
            </div>}
            {list && (list.items.length ? <div className="std-table-wrap gov-scroll"><table className="std-table">
              <thead><tr>{!history && <th><input type="checkbox" aria-label="현재 페이지 모두 선택" checked={selection.length === list.items.length}
                onChange={e => setSelection(e.target.checked ? list.items.map(i => i.id) : [])}/></th>}
                <th>항목</th><th>변경 전 → 변경 후</th>{history && <><th>요청</th><th>처리 결과</th></>}</tr></thead>
              <tbody>{list.items.map(i => <tr key={i.id} className={selection.includes(i.id) ? 'gov-selected' : ''}>
                {!history && <td><input type="checkbox" aria-label={i.name + ' 선택'} checked={selection.includes(i.id)}
                  onChange={e => setSelection(e.target.checked ? [...selection,i.id] : selection.filter(x => x !== i.id))}/></td>}
                <td><b>{i.name}</b><small>{kinds[i.kind]} · {actions[i.action]}</small></td>
                <td><Delta item={i}/>{!history && <ReviewNote opinion={ai.items[i.id]}/>}</td>
                {history && <><td>#{i.batch} · {i.author}<small>{savedAt(i.submitted)}</small><small>{i.label}</small></td>
                  <td><span className={'std-code ' + (i.status === 'approved' ? 'is-ok' : 'is-person')}>{i.status === 'approved' ? '승인' : '반려'}</span> {i.reviewer}
                    <small>{savedAt(i.decided)}</small>{i.note && <small>{i.note}</small>}{i.fingerprint && <small>판 {i.fingerprint}</small>}</td></>}
              </tr>)}</tbody>
            </table></div> : <p className="std-none">{history && !query && !action ? '아직 승인하거나 반려한 후보가 없습니다.' : '조건에 맞는 항목이 없습니다.'}</p>)}
            {list && list.total > PAGE && <div className="std-more">
              <button className="button-secondary" disabled={!page} onClick={() => setPage(page - 1)}>이전</button>
              {page + 1} / {Math.ceil(list.total / PAGE)} 페이지
              <button className="button-secondary" disabled={(page + 1) * PAGE >= list.total} onClick={() => setPage(page + 1)}>다음</button>
              {!history && '페이지를 옮기면 선택이 해제됩니다.'}</div>}
          </div>
        </div>}
    </section>
    {dialog && batch && list && <ReviewDialog batch={batch} selection={dialog === 'all' ? null : list.items.filter(i => selection.includes(i.id))}
      close={() => setDialog(undefined)} done={msg => {setMessage(msg); setDialog(undefined); reload();}}/>}
  </div>;
}
