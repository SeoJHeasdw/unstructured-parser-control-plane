import { Fragment, useEffect, useMemo, useState } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { ArrowRight, ChevronRight, ChevronsDownUp, ChevronsUpDown, Link2, LoaderCircle, Search, X } from 'lucide-react';
import { getEdgeCases } from './api/live';
import type { EdgeCase, EdgeCaseCatalog, EdgeCaseKind } from './api/live';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import './edgeCases.css';

const KIND_ORDER: EdgeCaseKind[] = ['rule', 'setting', 'person'];
const KIND_TONE: Record<EdgeCaseKind, string> = { rule: 'is-ok', setting: 'is-accent', person: 'is-warn' };
const KIND_NOTE: Record<EdgeCaseKind, string> = {
  rule: '답이 하나라 콘솔이 늘 같은 방식으로 처리한다',
  setting: '문서·고객마다 답이 갈려 파싱 설정에서 고른다(기본값은 추천안)',
  person: '자동으로 확정할 수 없어 사람이 원본과 대조하게 보낸다',
};
const COLUMNS = 5;

/** 선택지 문구의 앞부분(예: '빼기 — 화면에 보이는 칸만' → '빼기'). */
const short = (label: string) => label.split(' — ')[0];

function pattern(words: string[]) {
  return words.length ? new RegExp(`(${words.map(word => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi') : null;
}

function Marked({ text, find }: { text: string; find: RegExp | null }) {
  if (!find) return <>{text}</>;
  return <>{text.split(find).map((part, index) => index % 2 ? <mark key={index}>{part}</mark> : <Fragment key={index}>{part}</Fragment>)}</>;
}

function haystack(item: EdgeCase) {
  return [item.id, item.title, item.trap, item.failure, item.handling, item.check, item.policy?.label ?? '', ...item.tests, ...item.samples].join(' ').toLowerCase();
}

function PolicyNow({ item }: { item: EdgeCase }) {
  const policy = item.policy;
  if (!policy) return null;
  const current = policy.choices.find(choice => choice.value === policy.value);
  const off = policy.value !== undefined && policy.value !== policy.default;
  return <span className={'ec-now' + (off ? ' is-off' : '')} data-tip={off ? '추천 기본값과 다른 값으로 파싱합니다' : undefined}>
    지금 <b>{current ? short(current.label) : policy.value ?? '—'}</b>{off && <small>추천과 다름</small>}</span>;
}

function Detail({ item, onNavigate }: { item: EdgeCase; onNavigate: (route: WorkspaceRoute) => void }) {
  const policy = item.policy;
  return <div className="ec-detail-body">
    <section>
      <h4>자동 대조</h4>
      {item.check ? <p>{item.check}</p> : <p className="ec-none">이 함정만 따로 잡는 대조 규칙은 없습니다.</p>}
      <p className="ec-id">ID <code>{item.id}</code>
        <WorkspaceLink to={{ page: 'edgecases', edge: item.id }} onNavigate={onNavigate} data-tip="이 항목을 펼친 채 여는 주소"><Link2 size={13} aria-hidden="true" />이 항목 주소</WorkspaceLink></p>
    </section>
    <section>
      <h4>근거 시험 <span className="ui-num">{item.tests.length}</span></h4>
      <ul className="ec-paths">{item.tests.map(test => <li key={test}><code>tests/{test}</code></li>)}</ul>
      {item.samples.length > 0 && <><h4>합성 표본 <span className="ui-num">{item.samples.length}</span></h4>
        <ul className="ec-paths">{item.samples.map(sample => <li key={sample}><code>{sample}</code></li>)}</ul></>}
    </section>
    {policy ? <section>
      <h4>파싱 설정 · {policy.label}</h4>
      <ul className="ec-choices">{policy.choices.map(choice => <li key={choice.value} className={choice.value === policy.value ? 'is-on' : ''}>
        <span>{choice.label}</span>
        {choice.value === policy.value && <em className="ui-pill is-accent">지금</em>}
        {choice.value === policy.default && <em className="ui-pill">추천</em>}
      </li>)}</ul>
      <WorkspaceLink className="ec-go" to={{ page: 'parsing', policy: policy.key }} onNavigate={onNavigate}>파싱 설정에서 바꾸기<ArrowRight size={13} aria-hidden="true" /></WorkspaceLink>
    </section> : <section>
      <h4>처리 방식</h4>
      <p>{KIND_NOTE[item.kind]}.</p>
    </section>}
  </div>;
}

function Row({ item, open, find, kinds, onToggle, onNavigate }: {
  item: EdgeCase; open: boolean; find: RegExp | null; kinds: EdgeCaseCatalog['kinds']; onToggle: () => void; onNavigate: (route: WorkspaceRoute) => void;
}) {
  function toggleFromRow(event: MouseEvent<HTMLTableRowElement>) {
    if ((event.target as HTMLElement).closest('a,button') || window.getSelection()?.toString()) return;
    onToggle();
  }
  const detail = `ec-detail-${item.id}`;
  return <>
    <tr id={`ec-row-${item.id}`} className={'ec-row' + (open ? ' is-open' : '')} onClick={toggleFromRow}>
      <th scope="row">
        <button type="button" className="ec-title" aria-expanded={open} aria-controls={open ? detail : undefined} onClick={onToggle}>
          <ChevronRight size={15} aria-hidden="true" /><Marked text={item.title} find={find} /></button>
        <p className="ec-trap"><Marked text={item.trap} find={find} /></p>
      </th>
      <td className="ec-failure"><Marked text={item.failure} find={find} /></td>
      <td className="ec-handling"><Marked text={item.handling} find={find} /></td>
      <td className="ec-kind-cell"><span className={'ec-kind-tag ' + KIND_TONE[item.kind]} data-tip={KIND_NOTE[item.kind]}>{kinds[item.kind]}</span><PolicyNow item={item} /></td>
      <td className="ec-proof ui-num">시험 {item.tests.length}{item.samples.length > 0 && <><br />표본 {item.samples.length}</>}</td>
    </tr>
    {open && <tr id={detail} className="ec-detail"><td colSpan={COLUMNS}><Detail item={item} onNavigate={onNavigate} /></td></tr>}
  </>;
}

/** 엣지 케이스: 파서가 흔히 틀리는 문서 함정과 이 콘솔의 처리. 항목은 서버 목록(app/edge_cases.py) 그대로. */
export default function EdgeCases({ active = true, focus, onNavigate }: { active?: boolean; focus?: string; onNavigate: (route: WorkspaceRoute) => void }) {
  const [catalog, setCatalog] = useState<EdgeCaseCatalog>();
  const [error, setError] = useState<string>();
  const [group, setGroup] = useState<string>();
  const [kind, setKind] = useState<EdgeCaseKind>();
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState<Set<string>>(() => new Set(focus ? [focus] : []));
  useEffect(() => {  // 다시 열 때마다 읽는다: 파싱 설정 화면에서 바꾼 지금 값을 보인다
    if (!active) return;
    const controller = new AbortController();
    getEdgeCases(controller.signal).then(next => { setCatalog(next); setError(undefined); }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '엣지 케이스 목록을 읽지 못했습니다.');
    });
    return () => controller.abort();
  }, [active]);
  useEffect(() => {
    if (!focus || !catalog?.cases.some(item => item.id === focus)) return;
    setGroup(undefined); setKind(undefined); setQuery('');
    setOpen(prev => prev.has(focus) ? prev : new Set([...prev, focus]));
    const frame = requestAnimationFrame(() => document.getElementById(`ec-row-${focus}`)?.scrollIntoView?.({ block: 'center' }));
    return () => cancelAnimationFrame(frame);
  }, [focus, catalog]);
  const words = useMemo(() => query.trim().toLowerCase().split(/\s+/).filter(Boolean), [query]);
  const find = useMemo(() => pattern(words), [words]);
  const cases = catalog?.cases ?? [];
  const matches = useMemo(() => new Set(cases.filter(item => words.every(word => haystack(item).includes(word))).map(item => item.id)), [cases, words]);
  const shown = cases.filter(item => matches.has(item.id) && (!group || item.group === group) && (!kind || item.kind === kind));
  if (error) return <p className="ec-message is-error" role="alert">{error}</p>;
  if (!catalog) return <p className="ec-message" role="status"><LoaderCircle size={14} className="ui-spin" aria-hidden="true" />엣지 케이스 목록을 불러오는 중입니다.</p>;
  const kindCount = (value: EdgeCaseKind) => cases.filter(item => item.kind === value && matches.has(item.id) && (!group || item.group === group)).length;
  const groupCount = (name: string) => cases.filter(item => item.group === name && matches.has(item.id) && (!kind || item.kind === kind)).length;
  const allOpen = shown.length > 0 && shown.every(item => open.has(item.id));
  const toggle = (id: string) => setOpen(prev => { const next = new Set(prev); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  const filtered = !!group || !!kind || words.length > 0;
  const groups = catalog.groups.filter(name => shown.some(item => item.group === name));
  let body: ReactNode;
  if (!shown.length) body = <p className="ec-message">조건에 맞는 엣지 케이스가 없습니다.</p>;
  else body = <table className="ec-table">
    <colgroup><col className="ec-col-trap" /><col /><col /><col className="ec-col-kind" /><col className="ec-col-proof" /></colgroup>
    <thead><tr><th scope="col">문서의 함정</th><th scope="col">흔한 파서 결과</th><th scope="col">콘솔의 처리</th><th scope="col">처리 방식</th><th scope="col">근거</th></tr></thead>
    {groups.map(name => {
      const items = shown.filter(item => item.group === name);
      return <tbody key={name} aria-label={name}>
        <tr className="ec-group-row"><th colSpan={COLUMNS} scope="rowgroup">{name} <span className="ui-num">{items.length}</span></th></tr>
        {items.map(item => <Row key={item.id} item={item} open={open.has(item.id)} find={find} kinds={catalog.kinds} onToggle={() => toggle(item.id)} onNavigate={onNavigate} />)}
      </tbody>;
    })}
  </table>;
  return <div className="ec-root">
    <p className="ec-lead">파서가 흔히 틀리는 문서 함정 <b className="ui-num">{cases.length}</b>가지와 이 콘솔의 처리입니다. 행을 누르면 자동 대조, 근거 시험, 합성 표본, 파싱 설정 값이 펼쳐집니다.</p>
    <div className="ec-toolbar">
      <div className="ec-seg" role="group" aria-label="처리 방식">
        <button type="button" aria-pressed={!kind} onClick={() => setKind(undefined)}>전체 <span className="ui-num">{KIND_ORDER.reduce((sum, value) => sum + kindCount(value), 0)}</span></button>
        {KIND_ORDER.map(value => <button key={value} type="button" aria-pressed={kind === value} className={KIND_TONE[value]} data-tip={KIND_NOTE[value]}
          onClick={() => setKind(kind === value ? undefined : value)}><i aria-hidden="true" />{catalog.kinds[value]} <span className="ui-num">{kindCount(value)}</span></button>)}
      </div>
      <label className="ec-search"><Search size={14} aria-hidden="true" />
        <input type="search" aria-label="엣지 케이스 찾기" value={query} placeholder="찾기: 낱말, 시험 이름, 표본 경로, ID" onChange={event => setQuery(event.target.value)} /></label>
      <button type="button" className="ec-tool" disabled={!shown.length} onClick={() => setOpen(allOpen ? new Set() : new Set(shown.map(item => item.id)))}>
        {allOpen ? <ChevronsDownUp size={15} aria-hidden="true" /> : <ChevronsUpDown size={15} aria-hidden="true" />}{allOpen ? '모두 접기' : '모두 펼치기'}</button>
    </div>
    <div className="ec-groups" role="group" aria-label="형식">
      <button type="button" aria-pressed={!group} onClick={() => setGroup(undefined)}>모든 형식</button>
      {catalog.groups.map(name => <button key={name} type="button" aria-pressed={group === name} disabled={!groupCount(name) && group !== name}
        onClick={() => setGroup(group === name ? undefined : name)}>{name} <span className="ui-num">{groupCount(name)}</span></button>)}
    </div>
    <p className="ec-count" role="status">{filtered ? <>{cases.length}가지 중 <b className="ui-num">{shown.length}</b>가지
      <button type="button" className="ec-clear" onClick={() => { setGroup(undefined); setKind(undefined); setQuery(''); }}><X size={12} aria-hidden="true" />조건 지우기</button></>
      : <>{cases.length}가지 모두</>}</p>
    {body}
  </div>;
}
