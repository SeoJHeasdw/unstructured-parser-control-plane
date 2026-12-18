import { useEffect, useMemo, useState } from 'react';
import { Search, X } from 'lucide-react';
import { getRules } from './api';
import type { Rule, RulesCatalog } from './api';
import { stateHelp, states } from './designs';
import './standards.css';
import './designs.css';
import './rules.css';

const LISTS = '도메인';

function text(rule: Rule, catalog: RulesCatalog) {
  return [rule.title, rule.meaning, rule.how, ...rule.examples, ...rule.issues, ...rule.issues.map(code => catalog.issues[code] ?? ''),
    ...rule.states.map(code => states[code as keyof typeof states] ?? '')].join(' ').toLowerCase();
}

function Lists({ catalog }: { catalog: RulesCatalog }) {
  return <section className="rules-lists" aria-label="합의한 목록">
    <article className="panel">
      <h3>형식 글자</h3>
      <table className="std-table">
        <thead><tr><th>형식</th><th>뜻</th><th>기본 TYPE</th><th>같은 뜻으로 보는 DBMS 표기</th></tr></thead>
        <tbody>{catalog.formats.map(item => <tr key={item.code}><td><code>{item.code}</code></td><td>{item.name}</td><td><code>{item.type}</code></td>
          <td className="rules-names">{item.names.filter(name => name !== item.type).join(' · ')}</td></tr>)}</tbody>
      </table>
    </article>
    <article className="panel">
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
  return <article id={'rule-' + rule.id} className={'panel rule-card' + (focused ? ' is-focus' : '')} aria-labelledby={'rule-title-' + rule.id}>
    <header>
      <h4 id={'rule-title-' + rule.id}>{rule.states.length ? rule.states.map(code => <span key={code} className={'design-state is-' + code}
        data-tip={stateHelp[code as keyof typeof stateHelp]}>{states[code as keyof typeof states]}</span>) : rule.title}</h4>
      <span className={'rule-keep is-' + rule.keep}>{catalog.keeps[rule.keep]}</span>
    </header>
    <p className="rule-meaning">{rule.meaning}</p>
    {rule.examples.length > 0 && <ul className="rule-examples" aria-label="예">{rule.examples.map(example => <li key={example}>{example}</li>)}</ul>}
    <p className="rule-how"><b>이 도구가 지키는 방법</b>{rule.how}</p>
    {rule.issues.length > 0 && <ul className="rule-issues" aria-label="사전 점검에서 보이는 말">{rule.issues.map(code =>
      <li key={code}><code>{code}</code>{catalog.issues[code]}</li>)}</ul>}
    {rule.tests.length > 0 && <details className="rule-tests"><summary>근거 시험 {rule.tests.length}</summary>
      <ul>{rule.tests.map(test => <li key={test}><code>{test}</code></li>)}</ul></details>}
  </article>;
}

/** 거버넌스팀과 모델링팀이 합의한 규칙과 목록. 서버의 표준 규칙(rules.py)을 그대로 그린다. */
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
    setQuery(''); setGroup('');
    requestAnimationFrame(() => document.getElementById('rule-' + focus)?.scrollIntoView?.({ block: 'start' }));
  }, [active, focus, catalog]);
  const words = useMemo(() => query.trim().toLowerCase().split(/\s+/).filter(Boolean), [query]);
  const matches = useMemo(() => catalog ? catalog.rules.filter(rule => {
    const haystack = text(rule, catalog);
    return words.every(word => haystack.includes(word));
  }) : [], [catalog, words]);
  if (error) return <p className="std-error" role="alert">{error}</p>;
  if (!catalog) return <p role="status">표준 규칙을 읽는 중…</p>;
  const shown = matches.filter(rule => !group || rule.group === group);
  return <div className="std-page rules-page">
    <div className="rules-toolbar">
      <label className="search-box"><Search size={16}/><input type="search" aria-label="규칙 찾기" value={query} maxLength={100}
        placeholder="동의어, 유의어, 형식, 입력 필요, similar_one_way …" onChange={e => setQuery(e.target.value)}/></label>
      <div role="group" aria-label="규칙 묶음" className="rules-filter">
        <button type="button" aria-pressed={!group} onClick={() => setGroup('')}>전체 <span>{matches.length}</span></button>
        {catalog.groups.map(name => {
          const count = matches.filter(rule => rule.group === name).length;
          return <button type="button" key={name} aria-pressed={group === name} disabled={!count && group !== name}
            onClick={() => setGroup(group === name ? '' : name)}>{name} <span>{count}</span></button>;
        })}
      </div>
      {(query || group) && <button type="button" className="text-button" onClick={() => { setQuery(''); setGroup(''); }}><X size={13}/>조건 지우기</button>}
    </div>
    <p className="std-note">거버넌스팀과 모델링팀이 합의한 뜻과, 이 도구가 그것을 어떻게 지키는지입니다. 바꿀 규칙이 있으면 구축팀에 알려 주세요.</p>
    {!words.length && (!group || group === LISTS) && <Lists catalog={catalog}/>}
    {catalog.groups.map(name => {
      const items = shown.filter(rule => rule.group === name);
      return items.length > 0 && <section key={name} className="rules-group" aria-label={name}>
        <h3>{name} <span>{items.length}</span></h3>
        <div className="rules-grid">{items.map(rule => <RuleCard key={rule.id} rule={rule} catalog={catalog} focused={rule.id === focus}/>)}</div>
      </section>;
    })}
    {!shown.length && <p className="std-none">맞는 규칙이 없습니다.</p>}
  </div>;
}
