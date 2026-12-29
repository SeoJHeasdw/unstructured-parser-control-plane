import { Fragment, useEffect, useMemo, useState } from 'react';
import { ArrowLeft, ArrowRight, Ban, Bell, BookOpen, Calculator, ChevronRight, Handshake, Search, Table2, UserRound, X } from 'lucide-react';
import { ListBox, LoadBar } from '../ui';
import { getRules } from './api';
import type { Rule, RulesCatalog } from './api';
import { stateHelp, states } from './designs';
import './standards.css';
import './designs.css';
import './rules.css';

type State = keyof typeof states;
type Line = { where: string; text: string; code?: string };

/** 규칙을 지키는 방식의 짧은 이름. 전체 문장은 서버가 준다. */
const KEEPS = {
  block: { label: '중단', Icon: Ban }, check: { label: '알림', Icon: Bell }, compute: { label: '자동', Icon: Calculator },
  person: { label: '사람', Icon: UserRound }, agree: { label: '합의', Icon: Handshake },
} as const;
const TABLES = { classifiers: '분류어와 규격', formats: '형식 글자' } as const;
type TableKey = keyof typeof TABLES;

const squeeze = (value: string) => value.replace(/\s+/g, '').toLowerCase();

function messages(rule: Rule, catalog: RulesCatalog): Line[] {
  return [...rule.issues.map(code => ({ where: '사전 점검', code, text: catalog.issues[code] ?? '' })),
    ...(rule.checks ?? []).map(item => ({ where: item.scope, code: item.code, text: item.label }))];
}

/** 목록에 바로 보이는 글 */
const headline = (rule: Rule) => [rule.group, rule.title, rule.meaning, ...rule.states.map(code => states[code as State] ?? '')].map(squeeze).join(' ');

function details(rule: Rule, catalog: RulesCatalog): Line[] {
  return [...messages(rule, catalog).map(line => ({ ...line, where: line.where + ' 문구' })), { where: '처리 방식', text: catalog.keeps[rule.keep] ?? '' },
    { where: '처리 방식', text: rule.how }, ...(rule.steps ?? []).map(text => ({ where: '판단 순서', text })), ...rule.examples.map(text => ({ where: '예시', text }))];
}

function find(rule: Rule, catalog: RulesCatalog, words: string[]) {
  const head = headline(rule), lines = details(rule, catalog).map(line => ({ line, text: squeeze(line.text) + ' ' + (line.code ?? '') }));
  if (!words.every(word => head.includes(word) || lines.some(item => item.text.includes(word)))) return undefined;
  const inside = words.filter(word => !head.includes(word));
  return { rule, hit: inside.length ? lines.find(item => inside.some(word => item.text.includes(word)))?.line : undefined };
}

function Title({ rule }: { rule: Rule }) {
  if (!rule.states.length) return <>{rule.title}</>;
  return <>{rule.states.map(code => <span key={code} className={'design-state is-' + code} data-tip={stateHelp[code as State]}>{states[code as State]}</span>)}</>;
}

const keepOf = (rule: Rule) => KEEPS[rule.keep as keyof typeof KEEPS] ?? KEEPS.agree;

function Keep({ rule }: { rule: Rule }) {
  const { label, Icon } = keepOf(rule);
  return <span className={'rule-keep is-' + rule.keep}><Icon size={13} aria-hidden="true"/>{label}</span>;
}

/** 작은따옴표로 적은 화면 이름과 값을 굵게 */
const Marked = ({ text }: { text: string }) => <>{text.split(/(‘[^’]+’)/).map((part, i) => i % 2 ? <b key={i}>{part}</b> : part)}</>;

const sentences = (text: string) => text.split(/(?<=[다요]\.)\s+/);

/** ‘설비+자산+번호’와 ‘V10 · V50’처럼 나열한 값은 낱칸으로, 문장은 글로 그린다. */
function Side({ text }: { text: string }) {
  const mark = /^[^\s+]+(\+[^\s+]+)+$/.test(text) ? '+' : ' · ';
  const parts = text.split(mark);
  if (parts.length < 2) return <Marked text={text}/>;
  return <span className="rule-tiles">{parts.map((part, i) => <Fragment key={i}>{!!i && <i className={mark === '+' ? undefined : 'is-gap'}>{mark}</i>}<span>{part}</span></Fragment>)}</span>;
}

function Example({ text }: { text: string }) {
  const found = text.match(/^(.+) ([→↔↛]) (.+)$/);
  if (!found) return <li className="is-single"><Side text={text}/></li>;
  const [, before, mark, after] = found;
  return <li className={mark === '→' ? 'is-result' : 'is-pair'}><div><Side text={before}/></div><i>{` ${mark} `}</i><div><Side text={after}/></div></li>;
}

function Detail({ rule, catalog, before, after, onPick }: { rule: Rule; catalog: RulesCatalog; before?: Rule; after?: Rule; onPick: (id: string) => void }) {
  const shown = messages(rule, catalog);
  const { Icon } = keepOf(rule);
  return <article key={rule.id} className="rule-detail" aria-labelledby="rule-title">
    <header>
      <span className={'rule-mark is-' + rule.keep}><Icon size={22} aria-hidden="true"/></span>
      <div><h2 id="rule-title"><Title rule={rule}/></h2><p className={'rule-keep is-' + rule.keep}>{catalog.keeps[rule.keep]}</p></div>
      <p className="rule-meaning"><Marked text={rule.meaning}/></p>
    </header>
    <div className="rule-body">
      <div className="rule-main">
        {!!rule.examples.length && <section><h3>예시</h3><ul className="rule-examples" aria-label="예시">{rule.examples.map(text => <Example key={text} text={text}/>)}</ul></section>}
        <section><h3>처리 방식</h3><ul className="rule-lines" aria-label="처리 방식">{sentences(rule.how).map(line => <li key={line}><Marked text={line}/></li>)}</ul></section>
        {!!rule.steps?.length && <section><h3>판단 순서</h3><ol className="rule-steps" aria-label="판단 순서">{rule.steps.map(step => <li key={step}><Marked text={step}/></li>)}</ol></section>}
      </div>
      {!!shown.length && <section className="rule-aside"><h3>화면에 뜨는 문구</h3><ul className="rule-messages" aria-label="화면에 뜨는 문구">{shown.map(line =>
        <li key={line.where + line.code}><span>{line.text}</span><small>{line.where} <code>{line.code}</code></small></li>)}</ul></section>}
    </div>
    {!!rule.tests.length && <details className="rule-tests"><summary><ChevronRight size={14} aria-hidden="true"/>근거 시험 {rule.tests.length}개</summary>
      <ul>{rule.tests.map(test => <li key={test}><code>{test}</code></li>)}</ul></details>}
    {(before || after) && <nav className="rule-turn" aria-label="앞뒤 규칙">
      {before && <button type="button" onClick={() => onPick(before.id)}><ArrowLeft size={16} aria-hidden="true"/><span><small>이전 규칙</small>{before.title}</span></button>}
      {after && <button type="button" className="is-next" onClick={() => onPick(after.id)}><span><small>다음 규칙</small>{after.title}</span><ArrowRight size={16} aria-hidden="true"/></button>}
    </nav>}
  </article>;
}

const order = (a: string, b: string) => a.localeCompare(b, 'ko', { numeric: true });

function Reference({ table, catalog }: { table: TableKey; catalog: RulesCatalog }) {
  const pairs = useMemo(() => {
    const rows = new Map<string, { name: string; classifier: boolean; domains: string[] }>();
    for (const name of catalog.classifiers) rows.set(squeeze(name), { name, classifier: true, domains: [] });
    for (const { name, domains } of catalog.domain_groups) {
      const row = rows.get(squeeze(name)) ?? { name, classifier: false, domains: [] };
      rows.set(squeeze(name), { ...row, domains: [...domains].sort(order) });
    }
    return [...rows.values()].sort((a, b) => order(a.name, b.name));
  }, [catalog]);
  return <section className="rules-table" aria-label={TABLES[table]}>
    <h2>{TABLES[table]}</h2>
    {table === 'formats' ? <>
      <p>표준 도메인의 앞 글자가 자료형을 정합니다. 예를 들어 V10은 VARCHAR(10)입니다.</p>
      <table className="std-table">
        <thead><tr><th>형식</th><th>뜻</th><th>기본 TYPE</th><th>같은 뜻으로 보는 DBMS 표기</th></tr></thead>
        <tbody>{catalog.formats.map(item => <tr key={item.code}><td><b>{item.code}</b></td><td>{item.name}</td><td><code>{item.type}</code></td>
          <td>{item.names.filter(name => name !== item.type).join(', ')}</td></tr>)}</tbody>
      </table></> : <>
      <p>지금 승인된 단어 사전의 분류어와 도메인 사전의 규격입니다. 분류어 이름이 곧 도메인 그룹 이름입니다.</p>
      {pairs.length ? <table className="std-table">
        <thead><tr><th>분류어</th><th>쓸 수 있는 규격</th></tr></thead>
        <tbody>{pairs.map(row => <tr key={row.name}><td><b>{row.name}</b>{!row.classifier && <small>단어 사전에 분류어로 등록되지 않음</small>}</td>
          <td>{row.domains.length ? <span className="rules-domains">{row.domains.map(domain => <code key={domain}>{domain}</code>)}</span> : <small>승인된 규격이 없음</small>}</td></tr>)}</tbody>
      </table> : <p className="std-none">승인된 분류어와 도메인이 없습니다.</p>}</>}
  </section>;
}

export default function StandardsRules({ active, focus }: { active: boolean; focus?: string }) {
  const [catalog, setCatalog] = useState<RulesCatalog>();
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState('');
  const [table, setTable] = useState<TableKey>();
  const [picked, setPicked] = useState('');
  useEffect(() => {
    if (!active) return;
    let live = true;
    getRules().then(data => { if (live) { setCatalog(data); setError(''); } }, e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [active]);
  const ready = !!catalog;
  useEffect(() => {
    if (!active || !focus || !ready) return;
    setQuery(''); setGroup(''); setTable(undefined); setPicked(focus);
  }, [active, focus, ready]);
  const words = useMemo(() => query.trim().split(/\s+/).map(squeeze).filter(Boolean), [query]);
  const matches = useMemo(() => catalog ? catalog.rules.flatMap(rule => find(rule, catalog, words) ?? []) : [], [catalog, words]);
  if (error) return <p className="std-error" role="alert">{error}</p>;
  if (!catalog) return <LoadBar label="표준 규칙을 읽는 중…"/>;
  const shown = matches.filter(item => !group || item.rule.group === group);
  const current = shown.find(item => item.rule.id === picked) ?? shown[0];
  const at = shown.findIndex(item => item === current);
  function choose(name: string) { setTable(undefined); setGroup(name); }
  function pick(id: string) { setTable(undefined); setPicked(id); }
  return <div className="std-page rules-page">
    <div className="rules-bar">
      <div role="group" aria-label="규칙 묶음">
        <button type="button" aria-pressed={!table && !group} onClick={() => choose('')}>전체 <span>{matches.length}</span></button>
        {catalog.groups.map(name => {
          const count = matches.filter(item => item.rule.group === name).length;
          return <button type="button" key={name} aria-pressed={!table && group === name} disabled={!count && group !== name} onClick={() => choose(name)}>{name} <span>{count}</span></button>;
        })}
      </div>
      <div role="group" aria-label="참고 표">
        {(Object.keys(TABLES) as TableKey[]).map(key => <button type="button" key={key} aria-pressed={table === key} onClick={() => setTable(key)}>
          <Table2 size={14} aria-hidden="true"/>{TABLES[key]}</button>)}
      </div>
    </div>
    <div className="panel rules-browser">
      <div className="rules-side">
        <label className="search-box"><Search size={16}/><input type="search" aria-label="규칙 찾기" value={query} maxLength={100}
          placeholder="규칙, 화면에서 본 문구" onChange={e => { setQuery(e.target.value); setTable(undefined); }}/></label>
        {!!shown.length && <ListBox label="규칙 목록" className="rules-list" items={shown} getKey={item => item.rule.id} value={table ? null : current.rule.id} onChange={pick}
          groupBy={item => group ? '' : item.rule.group} render={({ rule, hit }) => <>
            <strong><Title rule={rule}/></strong><Keep rule={rule}/>
            {hit && <span className="rule-line"><b>{hit.where}</b> {hit.text}</span>}</>}/>}
      </div>
      {table ? <Reference table={table} catalog={catalog}/> : current
        ? <Detail rule={current.rule} catalog={catalog} before={shown[at - 1]?.rule} after={shown[at + 1]?.rule} onPick={pick}/>
        : <div className="rules-empty"><BookOpen size={26} aria-hidden="true"/><p>맞는 규칙이 없습니다.</p>
          <button type="button" className="button-secondary" onClick={() => { setQuery(''); setGroup(''); }}><X size={14}/>조건 지우기</button></div>}
    </div>
  </div>;
}
