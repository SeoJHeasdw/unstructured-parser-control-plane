import { useEffect, useMemo, useState } from 'react';
import { Send } from 'lucide-react';
import { LoadBar, Modal } from '../ui';
import { load, pageSize } from './designs';
import type { Filter, Row } from './designs';

type ReviewRow = Pick<Row,'line'|'system'|'schema'|'table'|'column'|'name'|'english'|'abbr'|'domain'|'definition'|'basis'|'citation'>;
const none: readonly number[] = [];
export type EditableField = 'english'|'abbr'|'domain'|'definition';
type Props<T extends ReviewRow> = {
  /** 칸을 고칠 수 있게 그린다. 없으면 값만 보인다. */
  cell?: (row:T, field:EditableField) => React.ReactNode;
  /** 비어 있지 않으면 그 행은 신청하지 않고 까닭을 보인다. */
  problem?: (row:T) => string; status?: React.ReactNode;
  checks?: React.ReactNode; notice?: React.ReactNode; selectionChanged?: (rows:T[]) => void;
  rows: T[]; filtered?: {id: number; revision: number; filter: Filter; count: number};
  by: string; setBy: (value: string) => void; note: string; setNote: (value: string) => void;
  /** 충돌로 이번 신청에서 빼는 행 수. */
  held?: readonly number[];
  busy: boolean; blocked?: boolean; error: string; close: () => void; confirm: (rows: T[]) => void;
};

export default function TermReview<T extends ReviewRow>({cell, problem, status, checks, notice, selectionChanged, held = none, rows, filtered, by, setBy, note, setNote, busy, blocked, error, close, confirm}: Props<T>) {
  const [page, setPage] = useState(0);
  const [preview, setPreview] = useState<Row[]>();
  const [failure, setFailure] = useState('');
  const [excluded, setExcluded] = useState<Set<number>>(() => new Set());
  const {id, revision, filter, count} = filtered ?? {};
  useEffect(() => {
    if (!id || !filter) return;
    let live = true;
    load(id, filter, page, true).then(result => {
      if (!live) return;
      if (result.design.revision !== revision || result.matched !== count || !result.rows.length) {
        setFailure('목록이 변경됐습니다. 닫고 최신 값을 확인하세요.');
      } else setPreview(result.rows);
    }, e => { if (live) setFailure((e as Error).message); });
    return () => { live = false; };
  }, [id, revision, filter, count, page]);
  const shown = filtered ? preview : rows;
  const selected = rows.filter(row => !excluded.has(row.line) && !problem?.(row));
  const included = rows.length - excluded.size;
  const total = count ?? selected.length;
  const holding = useMemo(() => new Set(held), [held]);
  const sending = total - held.length;
  const pages = Math.ceil(total / pageSize);
  function change(next:Set<number>) {
    setExcluded(next);
    selectionChanged?.(rows.filter(row=>!next.has(row.line)));
  }
  function move(next: number) { setPreview(undefined); setPage(next); }
  return <Modal open size="lg" title="용어 신청 최종 검토" onClose={() => { if (!busy) close(); }}
    subtitle={(filtered ? '검색 결과 전체' : '선택한 원천') + '에서 신청 가능한 행만 표시합니다. 같은 용어·약어·도메인의 원천은 한 건으로 묶어 승인 관리로 보냅니다.'}
    footer={<div className="std-dialog-foot"><strong>신청 대상 {sending.toLocaleString()}행{!!held.length && ' · 보류 ' + held.length.toLocaleString() + '행'}</strong>{status}<span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>돌아가기</button>
      <button className="button-primary" disabled={busy || blocked || !shown?.length || !!failure || sending <= 0 || !by.trim()} onClick={() => confirm(selected)}>
        <Send size={15}/>{sending.toLocaleString()}행 신청하기</button></div>}>
    {notice}
    {!filtered && rows.length>1 && <div className="review-selection">
      <strong aria-live="polite">{rows.length.toLocaleString()}행 중 {included.toLocaleString()}행 선택</strong>
      <button className="text-button" disabled={busy || included===rows.length} onClick={()=>change(new Set())}>전체 선택</button>
      <button className="text-button" disabled={busy || !included} onClick={()=>change(new Set(rows.map(r=>r.line)))}>전체 해제</button>
    </div>}
    {shown ? <div key={page} className={'std-table-wrap term-review'+(cell ? ' is-editable' : '')}><table className="std-table" aria-label="신청 가능 용어">
      <thead><tr>{!filtered && <th><input type="checkbox" aria-label="검토 목록 전체 선택" disabled={busy || !rows.length}
        checked={!!included && included===rows.length} ref={el=>{if(el)el.indeterminate=included>0 && included<rows.length;}}
        onChange={e=>change(new Set(e.target.checked?[]:rows.map(r=>r.line)))}/></th>}<th>원천 행 · 컬럼</th><th>용어 · 영문명</th><th>영문 약어</th><th>도메인</th><th>용어 설명 · 근거</th></tr></thead>
      <tbody>{shown.map(row => <tr key={row.line} className={excluded.has(row.line) || holding.has(row.line) ? 'is-excluded' : ''}>
        {!filtered && <td><input type="checkbox" aria-label={row.line + '행 신청 포함'} checked={!excluded.has(row.line)} disabled={busy}
          onChange={e => {
            const next=new Set(excluded);
            if(e.target.checked)next.delete(row.line);else next.add(row.line);
            change(next);
          }}/></td>}
        <td>{row.line}행 <code>{row.column}</code>{holding.has(row.line) && <b className="term-held">보류</b>}<small>{[row.system,row.schema,row.table].filter(Boolean).join('.')}</small></td>
        <td><b>{row.name}</b>{cell ? cell(row as T,'english') : <small>{row.english}</small>}{problem?.(row as T) && <small className="term-problem" role="status">{problem(row as T)}</small>}</td>
        <td>{cell ? cell(row as T,'abbr') : <code>{row.abbr}</code>}</td><td>{cell ? cell(row as T,'domain') : row.domain || '—'}</td>
        <td>{cell ? cell(row as T,'definition') : row.definition || '—'}<small>{row.basis}{row.citation && ' · ' + row.citation}</small></td>
      </tr>)}</tbody>
    </table></div> : !failure && <LoadBar label="신청할 행을 읽는 중…"/>}
    {filtered && pages > 1 && <div className="design-footer">
      <button className="button-secondary" disabled={busy || !preview || !page} onClick={() => move(page-1)}>이전</button>
      {page+1} / {pages}쪽
      <button className="button-secondary" disabled={busy || !preview || page+1 >= pages} onClick={() => move(page+1)}>다음</button>
      <span>일부만 신청하려면 돌아가서 행을 선택하세요.</span></div>}
    {checks}
    <div className="gov-form term-review-fields">
      <label>요청자<input disabled={busy} maxLength={40} value={by} onChange={e => setBy(e.target.value)}/></label>
      <label>신청 사유<input disabled={busy} maxLength={120} value={note} onChange={e => setNote(e.target.value)}/></label>
      {(failure || error) && <p className="std-error wide" role="alert">{failure || error}</p>}
    </div>
  </Modal>;
}
