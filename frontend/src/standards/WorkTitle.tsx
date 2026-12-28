import { useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Check, Pencil, X } from 'lucide-react';
import { renameWork, workName } from './works';
import type { WorkKind } from './works';

type Name = {kind: WorkKind; id: number; name?: string; fallback: string; renamed: (name: string) => void};

/** 작업 이름을 그 자리에서 고친다. 비우거나 그대로 두면 원천 테이블 이름을 쓴다. */
export function WorkNameForm({kind, id, name, fallback, renamed, close}: Name & {close: () => void}) {
  const [value, setValue] = useState(name || fallback);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function save() {
    const next = value.trim() === fallback ? '' : value;
    if (busy) return;
    if (next === (name ?? '')) return close();
    setBusy(true); setError('');
    try { renamed((await renameWork(kind, id, next)).name); close(); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  }
  return <form className="work-name-form" onSubmit={e => {e.preventDefault(); void save();}}
    onKeyDown={e => {if (!busy && (e.key === 'Escape' || e.code === 'Escape')) {e.preventDefault(); e.stopPropagation(); close();}}}>
    <input autoFocus aria-label={workName(kind, id)+' 이름'} value={value} maxLength={60} placeholder={fallback} disabled={busy}
      onFocus={e => e.target.select()} onChange={e => setValue(e.target.value)}/>
    <button className="button-secondary" disabled={busy}><Check size={15}/>저장</button>
    <button type="button" className="button-quiet work-action is-icon" aria-label="이름 바꾸기 취소" disabled={busy} onClick={close}><X size={15}/></button>
    {error && <small role="alert">{error}</small>}
  </form>;
}

/** 작업 제목과 이름 바꾸기 단추. tag는 제목 옆 작업 번호나 상태다. */
export function WorkTitle({tag, ...work}: Name & {tag?: ReactNode}) {
  const [editing, setEditing] = useState(false);
  const pencil = useRef<HTMLButtonElement>(null);
  if (editing) return <WorkNameForm {...work} close={() => {setEditing(false); requestAnimationFrame(() => pencil.current?.focus());}}/>;
  return <div className="work-name"><h2>{work.name || work.fallback}</h2>{tag}
    <button ref={pencil} type="button" className="button-quiet work-action is-icon" aria-label={workName(work.kind, work.id)+' 이름 바꾸기'} data-tip="이름 바꾸기" onClick={() => setEditing(true)}><Pencil size={14}/></button></div>;
}
