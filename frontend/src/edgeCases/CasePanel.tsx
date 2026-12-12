import { Component, Fragment, lazy, Suspense, useState, type ReactNode } from 'react';
import { ArrowRight, Check, ChevronDown, CircleAlert, CircleCheck, Columns2, FileText, FlaskConical, Link2, Paperclip, ScanLine } from 'lucide-react';
import { WorkspaceLink } from '../WorkspaceLink';
import type { EdgeCase } from '../api/live';
import { exampleOf, exampleText } from './examples';
import { GROUP_ICONS, KINDS, Marked, PolicyNow, type Navigate } from './shared';

const SampleView = lazy(() => import('./SampleView'));
const Evidence = lazy(() => import('./Evidence'));

class Supplement extends Component<{ children: ReactNode; name: string }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (this.state.failed) return <div role="alert" className="ec-loading">
      {this.props.name} 자료를 열지 못했습니다. 화면을 새로고침해 주세요.
    </div>;
    return <Suspense fallback={<div role="status" className="ec-loading">{this.props.name} 자료를 여는 중입니다.</div>}>
      {this.props.children}
    </Suspense>;
  }
}

function Kind({ item }: { item: EdgeCase }) {
  const { icon: Icon, label, note } = KINDS[item.kind];
  return <span className={'ec-kind is-' + item.kind} data-tip={note}><Icon size={13} aria-hidden="true"/>{label}</span>;
}

function Settings({ item, onNavigate }: { item: EdgeCase; onNavigate: Navigate }) {
  const policy = item.policy;
  if (!policy) return null;
  return <section className="ec-policy">
    <header><strong>{policy.label}</strong><PolicyNow item={item}/>
      <WorkspaceLink to={{ page: 'parsing', policy: policy.key }} onNavigate={onNavigate}>파싱 설정에서 바꾸기 <ArrowRight size={14}/></WorkspaceLink>
    </header>
    <ul>{policy.choices.map(choice => <li key={choice.value} className={policy.value === choice.value ? 'is-current' : ''}>
      {policy.value === choice.value && <Check size={14}/>}{choice.label}{choice.value === policy.default && <small>추천</small>}
    </li>)}</ul>
  </section>;
}

function searchExcerpt(item: EdgeCase, words: string[]) {
  const summary = [item.title, item.group].join(' ').toLowerCase();
  const word = words.find(term => !summary.includes(term));
  if (!word) return;
  return [item.handling, item.trap, item.failure, item.check, item.policy?.label, item.id, ...item.tests, ...item.samples, ...exampleText(item)]
    .find(text => text?.toLowerCase().includes(word));
}

function RowTitle({ title, find }: { title: string; find: RegExp | null }) {
  const split = title.indexOf('(');
  if (split < 1 || find) return <strong><Marked text={title} find={find}/></strong>;
  return <strong>{title.slice(0, split)}<span>{title.slice(split)}</span></strong>;
}

type PanelProps = {
  item: EdgeCase; spotlight: boolean; descriptions: boolean; cases: EdgeCase[]; open: boolean; onToggle: () => void; onNavigate: Navigate;
  onReveal: (id: string) => void; pinned: boolean; full: boolean; onPin: () => void; words: string[]; find: RegExp | null;
};

export function CasePanel({ item, spotlight, descriptions, cases, open, onToggle, onNavigate, onReveal, pinned, full, onPin, words, find }: PanelProps) {
  const [proofState, setProof] = useState<{ query: string; open: boolean }>();
  const query = words.join(' ');
  const evidenceHit = words.some(word => [...item.tests, ...item.samples].some(text => text.toLowerCase().includes(word))
    && ![item.title, item.group, item.handling, item.trap, item.failure, item.check].join(' ').toLowerCase().includes(word));
  const proof = proofState?.query === query ? proofState.open : evidenceHit;
  const Icon = GROUP_ICONS[item.group] ?? FileText;
  const example = exampleOf(item);
  const match = !open && words.length ? searchExcerpt(item, words) : undefined;
  const summary = match ?? (!open && descriptions ? item.handling : undefined);
  const title = spotlight && example ? example.title : item.title;
  const showCatalogText = example && (proof || words.some(word =>
    [item.trap, item.failure, item.check].some(text => text.toLowerCase().includes(word)) &&
    ![item.title, example.detail, example.failure, example.check ?? item.check, item.handling].join(' ').toLowerCase().includes(word)));
  const related = open ? cases.filter(other => other.id !== item.id &&
    (item.samples.some(path => other.samples.includes(path)) || item.tests.some(test => other.tests.includes(test)))) : [];
  const marked = (text: string) => <Marked text={text} find={find}/>;
  const panelId = 'ec-detail-' + item.id;
  const specimen = open && example && <Supplement name="표본">
    <SampleView id={item.id}/>
  </Supplement>;
  const pinLabel = pinned ? '비교에서 빼기' : full ? '비교 중인 사례를 하나 빼고 선택하세요' : '비교에 추가';
  return <article id={'ec-row-' + item.id} className={'ec-case' + (open ? ' is-open' : '') + (spotlight ? ' is-spotlight' : '')} data-format={item.group}>
    {spotlight && specimen}
    <header className="ec-case-head">
      <button className="ec-trigger" type="button" onClick={onToggle} aria-label={title} aria-expanded={open}
        aria-controls={open ? panelId : undefined} aria-describedby={spotlight ? undefined : panelId + '-meta' + (summary ? ' ' + panelId + '-summary' : '')}>
        {spotlight ? <span className="ec-title-wrap">
          <span className="ec-case-label"><span><Icon size={15} aria-hidden="true"/>{item.group}</span><Kind item={item}/></span>
          <strong>{marked(title)}</strong>
        </span> : <>
          <ChevronDown size={15} className="ec-disclosure" aria-hidden="true"/>
          <span className="ec-row-copy">
            <RowTitle title={title} find={find}/>
            {summary && <span id={panelId + '-summary'} className="ec-short">{marked(summary)}</span>}
          </span>
          <span className="ec-row-meta" id={panelId + '-meta'}><PolicyNow item={item}/><Kind item={item}/></span>
        </>}
      </button>
      <div className="ec-actions">
        <button className="ec-pin" type="button" onClick={onPin} disabled={full && !pinned} aria-pressed={pinned}
          aria-label={title + ' ' + pinLabel} data-tip={pinLabel}>
          {pinned ? <Check size={16}/> : <Columns2 size={16}/>}{spotlight && <span>{pinned ? '선택됨' : '비교'}</span>}
        </button>
        {spotlight && <button className="ec-fold" type="button" onClick={onToggle} aria-label={open ? '사례 접기' : '사례 펼치기'} tabIndex={-1} data-tip={open ? '사례 접기' : '사례 펼치기'}>
          <ChevronDown size={18}/>
        </button>}
      </div>
    </header>
    {open && <div className="ec-detail" id={panelId}>
      <div className={'ec-body' + (example ? ' has-sample' : '')}>
        <div className="ec-story">
          <p className="ec-trap">{marked(example?.detail ?? item.trap)}</p>
          <section className="ec-risk"><h3><CircleAlert size={16}/>흔한 오류</h3><p>{marked(example?.failure ?? item.failure)}</p></section>
          <section className="ec-fix"><h3><CircleCheck size={16}/>콘솔의 처리</h3><p>{marked(item.handling)}</p></section>
          <section className="ec-check"><h3><ScanLine size={16}/>자동 대조</h3><p>{marked(example?.check ?? (item.check || '이 항목에만 적용되는 대조 규칙은 없습니다.'))}</p></section>
        </div>
        {!spotlight && specimen}
      </div>
      {showCatalogText && <p className="ec-extra"><strong>목록의 예시</strong> {marked(item.title)} · {marked(item.trap)} · {marked(item.failure)} · {marked(item.check)}</p>}
      <Settings item={item} onNavigate={onNavigate}/>
      <div className="ec-foot">
        <button type="button" aria-label={`시험 ${item.tests.length}` + (item.samples.length ? ` 표본 ${item.samples.length}` : '')} aria-expanded={proof} onClick={() => setProof({query, open: !proof})}>
          <FlaskConical size={15}/>시험 {item.tests.length}
          {!!item.samples.length && <><i/><Paperclip size={14}/>표본 {item.samples.length}</>}
          <ChevronDown size={14}/>
        </button>
        <WorkspaceLink to={{page:'edgecases',edge:item.id}} onNavigate={onNavigate} aria-label="이 항목 주소" data-tip="이 케이스의 고유 주소"><Link2 size={15}/><code>{marked(item.id)}</code></WorkspaceLink>
      </div>
      {proof && <div className="ec-proof">
        <Supplement name="검증 근거"><Evidence item={item} find={find}/></Supplement>
        {related.length > 0 && <section className="ec-related"><h3>시험이나 표본을 공유하는 사례</h3>
          {related.map(other => <button type="button" key={other.id} onClick={() => onReveal(other.id)}>{other.title}<ArrowRight size={14}/></button>)}
        </section>}
      </div>}
    </div>}
  </article>;
}

export function Pair({ items }: { items: EdgeCase[] }) {
  const fields = [['trap','문서 조건'],['failure','흔한 오류'],['handling','콘솔의 처리'],['check','자동 대조']] as const;
  function fieldValue(item: EdgeCase, key: typeof fields[number][0]) {
    const example = exampleOf(item);
    if (key === 'trap' && example) return example.detail;
    if (key === 'failure' && example) return example.failure;
    if (key === 'check' && example?.check) return example.check;
    return item[key] || '별도 규칙 없음';
  }
  return <div className="ec-pair">
    <div className="ec-pair-titles">{items.map(item => <div key={item.id} data-format={item.group}>
      <span>{item.group}</span> <Kind item={item}/><h3>{exampleOf(item)?.title ?? item.title}</h3><PolicyNow item={item}/>
    </div>)}</div>
    {fields.map(([key, label]) => <Fragment key={key}><h4>{label}</h4>
      <div className="ec-pair-values">{items.map(item => <p key={item.id}>{fieldValue(item, key)}</p>)}</div>
    </Fragment>)}
  </div>;
}
