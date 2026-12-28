import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, Search, X } from 'lucide-react';
import { getRules } from './api';
import type { Rule, RulesCatalog } from './api';
import { stateHelp, states } from './designs';
import './standards.css';
import './designs.css';
import './rules.css';
import { LoadBar } from '../ui';

const LISTS = '도메인';

function text(rule: Rule, catalog: RulesCatalog) {
  return [rule.group, rule.title, rule.meaning, catalog.keeps[rule.keep], rule.how, ...(rule.steps ?? []), ...rule.examples,
    ...rule.issues, ...rule.issues.map(code => catalog.issues[code] ?? ''),
    ...(rule.checks ?? []).flatMap(item=>[item.scope, item.code, item.label]),
    ...rule.states.map(code => states[code as keyof typeof states] ?? '')]
    .map(value=>value.replace(/\s+/g,'')).join(' ').toLowerCase();
}

function Lists({ catalog }: { catalog: RulesCatalog }) {
  return <section className="rules-lists" aria-label="합의한 목록">
    <article>
      <h3>형식 글자</h3>
      <table className="std-table">
        <thead><tr><th>형식</th><th>뜻</th><th>기본 TYPE</th><th>같은 뜻으로 보는 DBMS 표기</th></tr></thead>
        <tbody>{catalog.formats.map(item => <tr key={item.code}><td><code>{item.code}</code></td><td>{item.name}</td><td><code>{item.type}</code></td>
          <td className="rules-names">{item.names.filter(name => name !== item.type).join(' · ')}</td></tr>)}</tbody>
      </table>
    </article>
    <article>
      <h3>분류어 <small>지금 승인된 단어 사전</small></h3>
      {catalog.classifiers.length ? <ul className="rules-chips">{catalog.classifiers.map(name => <li key={name}>{name}</li>)}</ul>
        : <p className="std-blank">분류어 여부가 Y인 단어가 없습니다.</p>}
      <h3>도메인 그룹 <small>지금 승인된 도메인 사전</small></h3>
      {catalog.domain_groups.length ? <dl className="rules-groups-list">{catalog.domain_groups.map(group => <div key={group.name}>
        <dt>{group.name}</dt><dd>{group.domains.map(domain => <code key={domain}>{domain}</code>)}</dd></div>)}</dl>
        : <p className="std-blank">승인된 도메인이 없습니다.</p>}
    </article>
  </section>;
}

function RuleCard({ rule, catalog, focused }: { rule: Rule; catalog: RulesCatalog; focused: boolean }) {
  return <article id={'rule-' + rule.id} className={'rule-card' + (focused ? ' is-focus' : '')} aria-labelledby={'rule-title-' + rule.id}>
    <details open={focused || undefined}>
      <summary>
        <strong id={'rule-title-' + rule.id}>{rule.states.length ? rule.states.map(code => <span key={code} className={'design-state is-' + code}
          data-tip={stateHelp[code as keyof typeof stateHelp]}>{states[code as keyof typeof states]}</span>) : rule.title}</strong>
        <span className="rule-meaning">{rule.meaning}</span>
        <ChevronDown size={17} aria-hidden="true"/>
      </summary>
      <div className="rule-detail">
        {!!rule.steps?.length && <ol className="rule-steps" aria-label="판단 순서">
          {rule.steps.map(step=><li key={step}>{step}</li>)}
        </ol>}
        {rule.examples.length > 0 && <ul className="rule-examples" aria-label="예">{rule.examples.map(example => <li key={example}>{example}</li>)}</ul>}
        <span className={'rule-keep is-' + rule.keep}>{catalog.keeps[rule.keep]}</span>
        <p className="rule-how">{rule.how}</p>
        {rule.issues.length > 0 && <ul className="rule-issues" aria-label="사전 점검에서 보이는 말">{rule.issues.map(code =>
          <li key={code}><code>{code}</code>{catalog.issues[code]}</li>)}</ul>}
        {!!rule.checks?.length && <ul className="rule-issues" aria-label="화면별 점검 문구">
          {rule.checks.map(check=><li key={check.scope+check.code}><small>{check.scope}</small><code>{check.code}</code>{check.label}</li>)}
        </ul>}
        {rule.tests.length > 0 && <details className="rule-tests"><summary>근거 시험 {rule.tests.length}</summary>
          <ul>{rule.tests.map(test => <li key={test}><code>{test}</code></li>)}</ul></details>}
      </div>
    </details>
  </article>;
}

export default function StandardsRules({ active, focus }: { active: boolean; focus?: string }) {
  const [catalog, setCatalog] = useState<RulesCatalog>();
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState('');
  useEffect(() => {
    if (!active) return;
    let live = true;
    getRules().then(data => { if (live) { setCatalog(data); setError(''); } }, e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [active]);
  useEffect(() => {
    if (!active || !focus || !catalog) return;
    setQuery(''); setGroup(catalog.rules.find(rule => rule.id === focus)?.group ?? '');
    const frame = requestAnimationFrame(() => {
      const detail = document.getElementById('rule-' + focus)?.querySelector('details');
      if (detail) { detail.open = true; detail.scrollIntoView?.({block: 'center'}); }
    });
    return () => cancelAnimationFrame(frame);
  }, [active, focus, catalog]);
  const words = useMemo(() => query.trim().toLowerCase().split(/\s+/).filter(Boolean), [query]);
  const matches = useMemo(() => catalog ? catalog.rules.filter(rule => {
    const haystack = text(rule, catalog);
    return words.every(word => haystack.includes(word));
  }) : [], [catalog, words]);
  if (error) return <p className="std-error" role="alert">{error}</p>;
  if (!catalog) return <LoadBar label="표준 규칙을 읽는 중…"/>;
  const shown = matches.filter(rule => !group || rule.group === group);
  return <div className="std-page rules-page">
    <aside className="panel rules-toolbar">
      <label className="search-box"><Search size={16}/><input type="search" aria-label="규칙 찾기" value={query} maxLength={100}
        placeholder="규칙·점검 문구 찾기" onChange={e => setQuery(e.target.value)}/></label>
      <div role="group" aria-label="규칙 묶음" className="rules-filter">
        <button type="button" aria-pressed={!group} onClick={() => setGroup('')}>전체 <span>{matches.length}</span></button>
        {catalog.groups.map(name => {
          const count = matches.filter(rule => rule.group === name).length;
          return <button type="button" key={name} aria-pressed={group === name} disabled={!count && group !== name}
            onClick={() => setGroup(group === name ? '' : name)}>{name} <span>{count}</span></button>;
        })}
      </div>
      {(query || group) && <button type="button" className="text-button" onClick={() => { setQuery(''); setGroup(''); }}><X size={13}/>조건 지우기</button>}
    </aside>
    <div className="rules-results">
      {!words.length && (!group || group === LISTS) && <details className="panel rules-reference">
        <summary>형식 글자 · 승인된 분류어와 도메인 그룹<ChevronDown size={17}/></summary>
        <Lists catalog={catalog}/>
      </details>}
      {catalog.groups.map(name => {
        const items = shown.filter(rule => rule.group === name);
        return items.length > 0 && <section key={name} className="rules-group" aria-label={name}>
          <h3>{name} <span>{items.length}</span></h3>
          <div className="panel rules-grid">{items.map(rule => <RuleCard key={rule.id} rule={rule} catalog={catalog} focused={rule.id === focus || !!words.length}/>)}</div>
        </section>;
      })}
      {!shown.length && <p className="std-none">맞는 규칙이 없습니다.</p>}
    </div>
  </div>;
}
