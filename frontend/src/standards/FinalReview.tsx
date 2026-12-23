import { useEffect, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import type { ModelChoice } from './ai';
import { canSubmit } from './designs';
import { editRegistrationCell, finalizeRow } from './register';
import { Shimmer } from './AgentTurn';
import { settled, think } from './stream';
import type { Thought } from './stream';
import { Thinking } from './Thinking';
import type { WorkRow } from './register';
import TermReview from './TermReview';
import type { EditableField } from './TermReview';

const labels: Record<EditableField, string> = {english:'영문명', abbr:'영문 약어', domain:'도메인', definition:'용어 설명'};
const limits: Record<EditableField, number> = {english:200, abbr:128, domain:200, definition:4000};
const ABBR = /^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/;
const PARALLEL = 2;
type Status = {waiting?: boolean; failed?: string; notice?: string; domains?: string[]; step?: string; text?: string; thought?: Thought};

function Field({row, field, domains = [], busy, save}: {
  row: WorkRow; field: EditableField; domains?: string[]; busy: boolean; save: (value: string) => void;
}) {
  const saved = row[field] ?? '';
  const [text, setText] = useState(saved);
  useEffect(() => { setText(saved); }, [saved]);
  const props = {'aria-label': row.line + '행 ' + labels[field], disabled: busy, value: text, maxLength: limits[field],
    onBlur: () => save(text.trim())};
  if (field === 'definition') return <textarea {...props} rows={3} onChange={e => setText(e.target.value)}/>;
  if (field === 'domain' && domains.length > 1) return <select className="ui-select" aria-label={props['aria-label']} disabled={busy} value={saved}
    onChange={e => save(e.target.value)}><option value="">규격 선택</option>
    {[...new Set([saved, ...domains].filter(Boolean))].map(name => <option key={name}>{name}</option>)}</select>;
  return <input {...props} className={field === 'abbr' ? 'is-code' : undefined} placeholder={field === 'english' ? '영문명' : undefined}
    onChange={e => setText(field === 'abbr' ? e.target.value.toUpperCase() : e.target.value)}/>;
}

/** 용어 신청 최종 검토: 열 때 확정 용어마다 영문명·영문 약어·용어 설명을 만들고, 고친 값까지 저장한 행만 신청한다. */
export default function FinalReview({work: id, context, choice, rows, replace, confirm, error, busy, ...review}: {
  work: number; context?: string; choice: ModelChoice; rows: WorkRow[]; replace: (row: WorkRow) => void;
  confirm: (rows: WorkRow[]) => void; error: string; busy: boolean; checks?: React.ReactNode;
  selectionChanged?: (rows: WorkRow[]) => void; by: string; setBy: (value: string) => void; note: string; setNote: (value: string) => void; close: () => void;
}) {
  const [status, setStatus] = useState<Record<number, Status>>(() => Object.fromEntries(rows.map(row => [row.line, {waiting:true}])));
  const [settling, setSettling] = useState(false);
  const latest = useRef(new Map(rows.map(row => [row.line, row])));
  const queue = useRef(Promise.resolve());
  const broken = useRef(new Set<string>());
  const started = useRef(false), live = useRef(true);
  const store = useRef(replace);
  store.current = replace;
  const nameOf = (line: number) => latest.current.get(line)?.name ?? '';
  function patch(line: number, change: Status | ((now: Status) => Status)) {
    setStatus(prev => ({...prev, [line]: {...prev[line], ...(typeof change === 'function' ? change(prev[line] ?? {}) : change)}}));
  }
  function keep(row: WorkRow) { latest.current.set(row.line, row); store.current(row); }
  /** 같은 확정 용어는 앞 행의 설명을 이어 쓰므로 한 묶음으로 차례로 만든다. */
  async function fill(lines: number[]) {
    const groups = new Map<string, number[]>();
    for (const line of lines) groups.set(nameOf(line), [...groups.get(nameOf(line)) ?? [], line]);
    const work = [...groups.values()];
    let next = 0;
    async function worker() {
      while (next < work.length) for (const line of work[next++]) {
        if (!live.current) return;
        patch(line, {waiting:true, failed:undefined, step:'', text:'', thought:undefined});
        try {
          const {domains, notice, ...row} = await finalizeRow(id, latest.current.get(line)!, {choice, signal:new AbortController().signal,
            stage:step => patch(line, {step}), delta:value => patch(line, now => ({text:(now.text ?? '') + value})),
            thinking:part => patch(line, now => ({thought:think(now.thought, part)})),
            spent:value => patch(line, now => ({thought:settled(now.thought, value)}))}, context);
          keep(row);
          patch(line, {waiting:false, domains, notice});
        } catch (e) { patch(line, {waiting:false, failed:(e as Error).message}); }
      }
    }
    await Promise.all(Array.from({length:PARALLEL}, worker));
  }
  useEffect(() => {
    live.current = true;
    if (!started.current) { started.current = true; void fill(rows.map(row => row.line)); }
    return () => { live.current = false; };
  }, []);
  const stuck = (line: number) => [...broken.current].some(key => key.startsWith(line + ':'));
  /** 저장은 차례로 한다. 같은 행의 판이 앞 저장에서 바뀐다. */
  function save(line: number, field: EditableField, value: string) {
    const key = line + ':' + field;
    if (value === (latest.current.get(line)?.[field] ?? '')) {
      if (broken.current.delete(key) && !stuck(line)) patch(line, {failed:undefined});
      return;
    }
    if (field === 'abbr' && value && !ABBR.test(value)) {
      broken.current.add(key); patch(line, {failed:'약어는 영문으로 시작하고 영문·숫자·밑줄로 입력하세요.'}); return;
    }
    queue.current = queue.current.then(async () => {
      try {
        keep(await editRegistrationCell(id, latest.current.get(line)!, field, value));
        broken.current.delete(key);
        patch(line, {...(stuck(line) ? {} : {failed:undefined}), ...(field === 'definition' && value ? {notice:undefined} : {})});
      } catch (e) { broken.current.add(key); patch(line, {failed:(e as Error).message}); }
    });
  }
  /** 도메인은 원천마다 다를 수 있고, 나머지 값은 한 용어로 묶이므로 같은 확정 용어의 행에 함께 적는다. */
  function edit(line: number, field: EditableField, value: string) {
    if (value === (latest.current.get(line)?.[field] ?? '')) { save(line, field, value); return; }
    for (const row of rows) if (row.line === line || field !== 'domain' && nameOf(row.line) === nameOf(line)) save(row.line, field, value);
  }
  const problem = (row: WorkRow) => {
    const now = status[row.line] ?? {};
    return now.waiting ? '영문명·약어·설명을 만드는 중' : now.failed || (!canSubmit(row) ? row.abbr ? '원천 테이블을 확인하세요.' : '영문 약어를 입력하세요.' : '');
  };
  async function submit(picked: WorkRow[]) {
    setSettling(true);
    await queue.current;
    setSettling(false);
    if (!live.current || picked.some(row => stuck(row.line))) return;
    confirm(picked.map(row => latest.current.get(row.line) ?? row));
  }
  const waiting = Object.values(status).filter(row => row.waiting).length;
  const failed = rows.filter(row => status[row.line]?.failed && !stuck(row.line));
  return <TermReview {...review} rows={rows} busy={busy || settling} blocked={!!waiting} error={error} confirm={submit} problem={problem}
    status={waiting ? <span className="term-filling" role="status"><LoaderCircle size={14} className="ui-spin" aria-hidden="true"/>
      영문명·약어·설명 만드는 중 {rows.length - waiting} / {rows.length}</span> :
      !!failed.length && <button className="text-button" disabled={busy || settling} onClick={() => { void fill(failed.map(row => row.line)); }}>실패한 {failed.length}행 다시 만들기</button>}
    cell={(row, field) => {
      const now = status[row.line] ?? {};
      if (now.waiting && field === 'definition' && now.step) return <div className="term-describing">
        {now.text ? <p>{now.text}</p> : <Shimmer>{now.step}</Shimmer>}{now.thought && <Thinking thought={now.thought}/>}</div>;
      if (now.waiting) return <i className="term-writing-cell" aria-hidden="true"/>;
      return <><Field row={row} field={field} domains={now.domains} busy={busy || settling} save={value => edit(row.line, field, value)}/>
        {field === 'definition' && now.notice && <small className="term-problem">{now.notice}</small>}
        {field === 'definition' && now.thought && <Thinking thought={now.thought}/>}</>;
    }}/>;
}
