import { useEffect, useState } from 'react';
import { CircleAlert, Undo2 } from 'lucide-react';
import { LoadBar, Modal, Segmented } from '../ui';
import { practice, rememberedName, rememberName, RequestError } from './api';
import { ChangeTable, fieldLabel, summary } from './ChangeTable';
import type { labels } from './EntryEditor';
import { actions, applyUndo, kinds, previewUndo } from './governance';
import type { Change, Undo, UndoItem, Undone } from './governance';
import ImpactPreview from './ImpactPreview';
import './review.css';

/** 되돌린 결과를 한 줄로. */
export function undoResult({batch, count, held, terms}: Undone) {
  return count.toLocaleString() + '건을 되돌렸습니다(요청 #' + batch + ').' + (terms ? ' 연결된 용어 ' + terms.toLocaleString() + '건도 함께 바뀌었습니다.' : '')
    + (held ? ' ' + held.toLocaleString() + '건은 그대로 두었습니다.' : '');
}

const asChange = (kind: Change['kind'], item: UndoItem) => ({kind, action:item.action, name:item.name, before:item.before, after:item.after, warnings:item.notes}) as Change;

function Item({kind, item}: {kind: Change['kind']; item: UndoItem}) {
  return <section>
    <header><h3>{item.name}</h3><span className={'review-action is-' + item.action}>{actions[item.action]}{item.action === 'delete' && ' (DEL_YN=Y)'}</span></header>
    {!!item.kept.length && <p className="std-note">그 뒤에 다시 바뀌어 그대로 두는 칸 · {item.kept.map(key => fieldLabel(kind, key as keyof typeof labels)).join(', ')}</p>}
    <ChangeTable result="되돌린 뒤" item={asChange(kind, item)}/>
  </section>;
}

/** 승인된 변경을 되돌리기 전에 바뀌는 값과 영향을 보이고, 관리자 키로 바로 반영한다. */
export default function UndoDialog({item, close, done}: {item: Change; close: () => void; done: (result: Undone) => void}) {
  const [whole, setWhole] = useState(false);
  const [loaded, setLoaded] = useState<{whole: boolean; plan?: Undo; error?: string}>();
  const [attempt, setAttempt] = useState(0);
  const [replacements, setReplacements] = useState<Record<number,string>>({});
  const [reviewer, setReviewer] = useState(practice ? '실습 관리자' : rememberedName);
  const [key, setKey] = useState(practice ? 'practice' : '');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    setReplacements({});
    previewUndo(item.id, whole).then(plan => { if (live) setLoaded({whole, plan}); }, e => { if (live) setLoaded({whole, error:(e as Error).message}); });
    return () => { live = false; };
  }, [item.id, whole, attempt]);
  const {plan, error: failed} = loaded?.whole === whole ? loaded : {plan:undefined, error:undefined};
  const missing = plan?.impact.terms.filter(row => row.group && !replacements[row.before.line]).length ?? 0;
  const ready = plan?.ready ?? 0, total = loaded?.plan?.whole ?? 1;
  async function submit() {
    if (!plan) return;
    setBusy(true); setError('');
    try {
      const result = await applyUndo(key, {change:item.id, whole, version:plan.version, replacements, reviewer:reviewer.trim(), note});
      if (!practice) rememberName(reviewer);
      done(result);
    } catch (e) { setError((e as Error).message); setBusy(false); if (e instanceof RequestError && e.status === 409) setAttempt(n => n+1); }
  }
  return <Modal open size="lg" title={item.name + ' · 변경 되돌리기'} onClose={() => { if (!busy) close(); }}
    subtitle={'요청 #' + item.batch + ' · ' + kinds[item.kind] + ' ' + actions[item.action] + ' · 기존 이력은 지우지 않고 되돌린 기록을 새로 남깁니다.'}
    footer={<div className="std-dialog-foot">
      <span role="status" className="std-dialog-status">{busy ? '되돌리는 중…' : plan && !ready ? '되돌릴 수 있는 항목이 없습니다.' : missing ? '대체 규격 ' + missing + '건을 선택하세요.' :
        ready && (!reviewer.trim() || !key.trim()) ? '관리자 이름과 키를 입력하면 되돌릴 수 있습니다.' : ''}</span>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy || !ready || !!missing || !reviewer.trim() || !key.trim()} onClick={submit}>
        <Undo2 size={16}/>{!!ready && ready.toLocaleString() + '건 '}되돌리기</button></div>}>
    <div className="review-dialog">
      <div className="review-main">
        {total > 1 && <Segmented className="undo-scope" label="되돌릴 범위" value={whole ? 'whole' : 'one'} onChange={value => { if (!busy) { setError(''); setWhole(value === 'whole'); } }}
          options={[{id:'one', label:'이 항목만'}, {id:'whole', label:'요청 #' + item.batch + ' 전체 ' + total.toLocaleString() + '건'}]}/>}
        {(error || failed || plan?.error) && <p className="std-error" role="alert">{error || failed || plan?.error}</p>}
        {!plan && !failed && <LoadBar label="지금 사전과 대조하는 중…"/>}
        {!!plan?.held && <section className="undo-held">
          <header><h3>되돌리지 않는 항목</h3><span>{plan.held.toLocaleString()}건</span></header>
          <ul>{plan.blocked.slice(0,20).map(row => <li key={row.id}><CircleAlert size={14}/><b>{row.name}</b> {row.blocked}</li>)}</ul>
          {plan.held > 20 && <p className="std-blank">외 {(plan.held-20).toLocaleString()}건</p>}
        </section>}
        {plan && !plan.error && (plan.items.length > 5 ? <section className="undo-list">
          <header><h3>되돌리는 항목</h3><span>{ready.toLocaleString()}건</span></header>
          <ul>{plan.items.slice(0,50).map(row => <li key={row.id}><span className={'review-action is-' + row.action}>{actions[row.action]}</span><b>{row.name}</b><span className="review-summary">{summary(asChange(plan.kind, row))}</span>
            {!!row.kept.length && <small>그대로 두는 칸 · {row.kept.map(key => fieldLabel(plan.kind, key as keyof typeof labels)).join(', ')}</small>}
            {row.notes.map(text => <small key={text}>{text}</small>)}</li>)}</ul>
          {ready > 50 && <p className="std-blank">외 {(ready-50).toLocaleString()}건</p>}
        </section> : plan.items.map(row => <Item key={row.id} kind={plan.kind} item={row}/>))}
        {plan && <ImpactPreview impact={plan.impact} selected={replacements} change={setReplacements}/>}
      </div>
      <div className="gov-form review-decide">
        <p>{practice ? '' : '관리자 키로 '}바로 반영합니다. 원천 마스터는 다음 동기화 때 맞춰집니다.</p>
        <label><span>관리자 이름</span><input required maxLength={40} value={reviewer} onChange={e => setReviewer(e.target.value)}/></label>
        {practice ? <p>실습 사전에만 반영됩니다.</p> : <label><span>관리자 키</span><input required type="password" autoComplete="off"
          placeholder="사전 PC의 .admin-key 또는 지정한 키" value={key} onChange={e => setKey(e.target.value)}/></label>}
        <label><span>되돌리는 사유</span><textarea rows={3} maxLength={500} value={note} onChange={e => setNote(e.target.value)}/></label>
      </div>
    </div>
  </Modal>;
}
