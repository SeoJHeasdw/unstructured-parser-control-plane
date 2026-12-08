import { useEffect, useMemo, useState } from 'react';
import { ArrowRight, FileCheck2, LoaderCircle, Search } from 'lucide-react';
import { getEdgeCases } from './api/live';
import type { EdgeCase, EdgeCaseCatalog, EdgeCaseKind } from './api/live';
import './edgeCases.css';

const KIND_ORDER: EdgeCaseKind[] = ['rule', 'setting', 'person'];
const KIND_TONE: Record<EdgeCaseKind, string> = { rule: 'is-ok', setting: 'is-accent', person: 'is-warn' };
const KIND_NOTE: Record<EdgeCaseKind, string> = {
  rule: '답이 하나라 콘솔이 늘 같은 방식으로 처리합니다.',
  setting: '문서·고객마다 답이 갈려 파싱 설정에서 고릅니다. 기본값은 추천안입니다.',
  person: '자동으로 확정할 수 없어 사람이 원본과 대조하도록 보냅니다.',
};

/** 선택지 문구의 앞부분(예: '빼기 — 화면에 보이는 칸만' → '빼기'). */
const short = (label: string) => label.split(' — ')[0];

function CaseCard({ item, kinds, onOpenSettings }: { item: EdgeCase; kinds: EdgeCaseCatalog['kinds']; onOpenSettings: () => void }) {
  const policy = item.policy;
  const current = policy && policy.choices.find(choice => choice.value === policy.value);
  const recommended = policy && policy.choices.find(choice => choice.value === policy.default);
  return <article className="ec-card" aria-labelledby={`ec-${item.id}`}>
    <header>
      <span className="ec-group">{item.group}</span>
      <h3 id={`ec-${item.id}`}>{item.title}</h3>
      <em className={'ui-pill ' + KIND_TONE[item.kind]}>{kinds[item.kind]}</em>
    </header>
    <dl className="ec-flow">
      <div><dt>문서에</dt><dd>{item.trap}</dd></div>
      <div className="is-risk"><dt>흔한 파서 결과</dt><dd>{item.failure}</dd></div>
      <div className="is-done"><dt>콘솔의 처리</dt><dd>{item.handling}</dd></div>
    </dl>
    {item.check && <p className="ec-check"><b>자동 대조</b>{item.check}</p>}
    {policy && <div className="ec-policy">
      <span>파싱 설정 <b>{policy.label}</b> · 지금 <b>{current ? short(current.label) : policy.value}</b>
        {recommended && policy.value !== policy.default && <> (추천 {short(recommended.label)})</>}</span>
      <button type="button" className="button-secondary" onClick={onOpenSettings}>설정에서 바꾸기<ArrowRight size={13} aria-hidden="true"/></button>
    </div>}
    <details className="ec-proof">
      <summary><FileCheck2 size={13} aria-hidden="true"/>근거 시험 {item.tests.length}개{item.samples.length > 0 && ` · 합성 표본 ${item.samples.length}개`}</summary>
      <ul>{item.tests.map(test => <li key={test}><code>{test}</code></li>)}
        {item.samples.map(sample => <li key={sample}><code>{sample}</code></li>)}</ul>
    </details>
  </article>;
}

/** 엣지 케이스: 파서가 흔히 틀리는 문서 함정과 이 콘솔의 처리. 항목은 서버 목록(app/edge_cases.py) 그대로. */
export default function EdgeCases({ active = true, onOpenSettings }: { active?: boolean; onOpenSettings: () => void }) {
  const [catalog, setCatalog] = useState<EdgeCaseCatalog>();
  const [error, setError] = useState<string>();
  const [group, setGroup] = useState<string>();
  const [kind, setKind] = useState<EdgeCaseKind>();
  const [query, setQuery] = useState('');
  useEffect(() => {  // 다시 열 때마다 읽는다: 파싱 설정 화면에서 바꾼 지금 값을 보인다
    if (!active) return;
    const controller = new AbortController();
    getEdgeCases(controller.signal).then(next => { setCatalog(next); setError(undefined); }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '엣지 케이스 목록을 읽지 못했습니다.');
    });
    return () => controller.abort();
  }, [active]);
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const shown = useMemo(() => (catalog?.cases ?? []).filter(item => (!group || item.group === group) && (!kind || item.kind === kind)
    && words.every(word => [item.title, item.trap, item.failure, item.handling, item.check, item.policy?.label ?? ''].join(' ').toLowerCase().includes(word))),
  [catalog, group, kind, words.join(' ')]);
  if (error) return <p className="ec-message is-error" role="alert">{error}</p>;
  if (!catalog) return <p className="ec-message" role="status"><LoaderCircle size={14} className="ui-spin" aria-hidden="true"/>엣지 케이스 목록을 불러오는 중입니다.</p>;
  const count = (predicate: (item: EdgeCase) => boolean) => catalog.cases.filter(predicate).length;
  return <div className="ec-root">
    <p className="ec-lead">파서가 흔히 틀리는 문서 함정 <b>{catalog.cases.length}가지</b>와 이 콘솔의 처리입니다. 항목마다 그 처리를 고정한 시험이 있고,
      합성 표본이 있는 항목은 저장소의 표본 파일로 다시 확인할 수 있습니다.</p>
    <div className="ec-kinds" role="group" aria-label="처리 방식">
      {KIND_ORDER.map(value => <button key={value} type="button" aria-pressed={kind === value} className={'ec-kind ' + KIND_TONE[value]}
        onClick={() => setKind(kind === value ? undefined : value)}>
        <strong>{count(item => item.kind === value)}</strong><span>{catalog.kinds[value]}</span><small>{KIND_NOTE[value]}</small>
      </button>)}
    </div>
    <div className="ec-filters">
      <div className="ec-groups" role="group" aria-label="형식">
        <button type="button" aria-pressed={!group} onClick={() => setGroup(undefined)}>전체 {catalog.cases.length}</button>
        {catalog.groups.map(name => <button key={name} type="button" aria-pressed={group === name} onClick={() => setGroup(group === name ? undefined : name)}>
          {name} {count(item => item.group === name)}</button>)}
      </div>
      <label className="ec-search"><Search size={14} aria-hidden="true"/>
        <input type="search" aria-label="엣지 케이스 찾기" value={query} placeholder="찾기 (예: 숨김, 체크박스, 변경 추적)" onChange={event => setQuery(event.target.value)}/></label>
    </div>
    <p className="ec-count" role="status">{shown.length === catalog.cases.length ? `${shown.length}가지 모두` : `${shown.length}가지`}</p>
    {shown.length === 0 ? <p className="ec-message">조건에 맞는 엣지 케이스가 없습니다.</p>
      : <div className="ec-grid">{shown.map(item => <CaseCard key={item.id} item={item} kinds={catalog.kinds} onOpenSettings={onOpenSettings}/>)}</div>}
  </div>;
}
