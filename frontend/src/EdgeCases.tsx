import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDownWideNarrow, Check, ChevronDown, ChevronsDownUp, ChevronsUpDown, Columns2, FileText, ListFilter, LoaderCircle, TextAlignStart, Search, SearchX, X } from 'lucide-react';
import { getEdgeCases, type EdgeCase, type EdgeCaseCatalog } from './api/live';
import { Modal, PageHeader } from './ui';
import { exampleOf, examples, exampleText } from './edgeCases/examples';
import { CasePanel, Pair } from './edgeCases/CasePanel';
import { GROUP_ICONS, KIND_ORDER, KINDS, haystack, pattern, type Navigate } from './edgeCases/shared';
import './edgeCases.css';

function ExamplePicker({ items, current, pick }: { items: EdgeCase[]; current?: string; pick: (item: EdgeCase) => void }) {
  return <div role="group" aria-label="합성 표본 선택" className="ec-picker">
    {items.map(item => <button key={item.id} type="button" data-format={item.group} data-sample={item.id}
      aria-label={item.group + ' ' + examples[item.id].label} aria-pressed={current === item.id} onClick={() => pick(item)}>
      <span aria-hidden="true" className="ec-thumb"><span/></span>
      <span><small>{item.group}</small>{examples[item.id].label}</span>
    </button>)}
  </div>;
}

function Filters({ catalog, group, kind, query, setGroup, setKind, setQuery, matches }: {
  catalog: EdgeCaseCatalog; group: string; kind: string; query: string; matches: EdgeCase[];
  setGroup: (next: string) => void; setKind: (next: string) => void; setQuery: (next: string) => void;
}) {
  const inGroup = matches.filter(item => !group || item.group === group);
  const inKind = matches.filter(item => !kind || item.kind === kind);
  return <>
    <PageHeader title={<>엣지 케이스 <small aria-hidden="true">{catalog.cases.length}</small></>} actions={
      <div className="ec-query">
        <label className="ec-search"><Search size={17} aria-hidden="true"/>
          <input type="search" aria-label="엣지 케이스 찾기" value={query} onChange={event => setQuery(event.target.value)}
            placeholder="사례, 시험 이름, 표본 경로 검색"/>
        </label>
        <label className={'ec-select' + (kind ? ' is-set' : '')}><ListFilter size={16} aria-hidden="true"/>
          <span>{KIND_ORDER.find(value => value === kind) ? KINDS[kind as keyof typeof KINDS].label : '처리 방식'}</span>
          <ChevronDown size={14} aria-hidden="true"/>
          <select className="ui-select" aria-label="처리 방식" value={kind} onChange={event => setKind(event.target.value)}>
            <option value="">모든 방식 ({inGroup.length})</option>
            {KIND_ORDER.map(value => <option key={value} value={value}>{KINDS[value].label} ({inGroup.filter(item => item.kind === value).length})</option>)}
          </select>
        </label>
      </div>
    }/>
    <select className="ui-select ec-format-select" aria-label="문서 형식" value={group} onChange={event => setGroup(event.target.value)}>
      <option value="">전체 형식 ({inKind.length})</option>
      {catalog.groups.map(name => {
        const total = inKind.filter(item => item.group === name).length;
        return <option key={name} value={name} disabled={!total && group !== name}>{name} ({total})</option>;
      })}
    </select>
    <div className="ec-formats" role="group" aria-label="형식">
      <button type="button" aria-pressed={!group} onClick={() => setGroup('')}>전체 <span>{inKind.length}</span></button>
      {catalog.groups.map(name => {
        const total = inKind.filter(item => item.group === name).length;
        const Icon = GROUP_ICONS[name] ?? FileText;
        return <button type="button" key={name} disabled={!total && group !== name} data-format={name}
          aria-pressed={group === name} onClick={() => setGroup(group === name ? '' : name)}>
          <Icon size={16} aria-hidden="true"/>{name} <span>{total}</span>
        </button>;
      })}
    </div>
  </>;
}

function Cases({ catalog, focus, active, onNavigate }: {
  catalog: EdgeCaseCatalog; focus?: string; active: boolean; onNavigate: Navigate;
}) {
  const strip = useRef<HTMLDivElement>(null);
  const [group, setGroup] = useState('');
  const [kind, setKind] = useState('');
  const [query, setQuery] = useState('');
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set([focus ?? 'pdf-hidden-layer']));
  const picker = useRef<HTMLDivElement>(null);
  const [inlineSamples, setInlineSamples] = useState(false);
  const [descriptions, setDescriptions] = useState(false);
  const [sortByKind, setSortByKind] = useState(false);
  const [folded, setFolded] = useState<Set<string>>(() => new Set());
  const [pinned, setPinned] = useState<string[]>([]);
  const [comparing, setComparing] = useState(false);
  const words = useMemo(() => query.trim().toLowerCase().split(/\s+/).filter(Boolean), [query]);
  const find = useMemo(() => pattern(words), [words]);
  const matches = useMemo(() => catalog.cases.filter(item => {
    const text = haystack(item) + ' ' + exampleText(item).join(' ').toLowerCase();
    return words.every(word => text.includes(word));
  }), [catalog, words]);
  const shown = matches.filter(item => (!group || item.group === group) && (!kind || item.kind === kind));
  const samples = Object.keys(examples).flatMap(id => shown.filter(item => item.id === id && exampleOf(item)));
  const selected = pinned.flatMap(id => catalog.cases.filter(item => item.id === id));
  const filtered = !!(group || kind || words.length);
  useEffect(() => {
    const root = strip.current?.parentElement;
    if (root && root.getBoundingClientRect().top < 0) {
      root.scrollIntoView?.({block:'start'});
    }
  }, [query, kind, group]);
  const allOpen = shown.length > 0 && shown.every(item => expanded.has(item.id));

  const useDeck = !filtered && !inlineSamples && samples.length > 0;
  const recent = useDeck && [...expanded].reverse().find(id => examples[id]);
  const current = samples.find(item => item.id === recent);
  const grouped = catalog.groups.map(name => {
    const items = shown.filter(item => item.group === name && !(useDeck && exampleOf(item)));
    if (sortByKind) items.sort((a,b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind));
    return { name, Icon: GROUP_ICONS[name] ?? FileText, items };
  }).filter(group => group.items.length);

  function toggleGroup(name: string) {
    setFolded(previous => {
      const next = new Set(previous);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }

  function chooseSample(item: EdgeCase) {
    setExpanded(previous => {
      const next = new Set(previous);
      for (const sample of samples) next.delete(sample.id);
      next.add(item.id);
      return next;
    });
    requestAnimationFrame(() => {
      const node = document.getElementById('ec-row-' + item.id);
      if (node && node.getBoundingClientRect().top < (strip.current?.getBoundingClientRect().bottom ?? 0)) {
        node.scrollIntoView?.({block:'start'});
      }
    });
  }

  function reset() {
    setInlineSamples(false);
    setGroup('');
    setKind('');
    setQuery('');
  }
  function reveal(id: string) {
    const target = catalog.cases.find(item => item.id === id);
    if (target && folded.has(target.group)) {
      setFolded(previous => {
        const next = new Set(previous);
        next.delete(target.group);
        return next;
      });
    }
    if (!shown.some(item => item.id === id)) reset();
    setExpanded(previous => {
      const next = new Set(previous);
      next.delete(id);
      return next.add(id);
    });
    requestAnimationFrame(() => {
      const node = document.getElementById('ec-row-' + id);
      node?.scrollIntoView?.({ block: 'start' });
      node?.querySelector<HTMLButtonElement>('.ec-trigger')?.focus({ preventScroll: true });
    });
  }
  useEffect(() => {
    if (!active) { setComparing(false); return; }
    if (!focus || !catalog.cases.some(item => item.id === focus)) return;
    reset();
    reveal(focus);
  }, [active, focus]);
  function changeOpen(items: EdgeCase[], open: boolean) {
    setExpanded(previous => {
      const next = new Set(previous);
      for (const item of items) {
        if (open) next.add(item.id);
        else next.delete(item.id);
      }
      return next;
    });
  }
  function pin(id: string) {
    if (pinned.includes(id)) setPinned(pinned.filter(key => key !== id));
    else if (pinned.length < 2) setPinned([...pinned, id]);
  }
  function panel(item: EdgeCase, spotlight = false) {
    return <CasePanel key={item.id} item={item} cases={catalog.cases} open={expanded.has(item.id)} spotlight={spotlight} descriptions={descriptions}
      onToggle={() => {
        changeOpen(spotlight ? samples : [item], !expanded.has(item.id));
        if (spotlight) requestAnimationFrame(() => picker.current?.querySelector<HTMLButtonElement>('[data-sample="' + item.id + '"]')?.focus());
      }} onNavigate={onNavigate} onReveal={reveal}
      pinned={pinned.includes(item.id)} full={pinned.length === 2} onPin={() => pin(item.id)} words={words} find={find}/>;
  }
  return <>
    <div className="ec-filter-strip" ref={strip}>
      <Filters {...{catalog, group, kind, query, setGroup, setKind, setQuery, matches}}/>
    </div>
    {useDeck && <div className="ec-showcase" ref={picker}>
      {current && panel(current, true)}
      <ExamplePicker items={samples} current={current?.id} pick={chooseSample}/>
    </div>}
    <div className="ec-tools">
      <p role="status">{filtered ? '검색 결과' : useDeck ? '다른 사례' : '전체 사례'} <b>{useDeck ? shown.length - samples.length : shown.length}</b></p>
      {filtered && <button type="button" className="ec-clear" onClick={reset}><X size={13}/>조건 지우기</button>}
      {shown.length > 0 && <div className="ec-list-controls" role="group" aria-label="목록 표시">
        <button type="button" aria-pressed={descriptions} onClick={() => setDescriptions(value => !value)}>
          <TextAlignStart size={15} aria-hidden="true"/>설명 보기
        </button>
        {!kind && <button type="button" aria-pressed={sortByKind} onClick={() => setSortByKind(value => !value)}
          data-tip="형식 안에서 같은 처리 방식끼리 모아 보기">
          <ArrowDownWideNarrow size={15} aria-hidden="true"/>처리 방식순
        </button>}
        <button type="button" onClick={() => {
          if (!filtered) {
            setInlineSamples(!allOpen);
            setFolded(new Set());
          }
          changeOpen(shown, !allOpen);
        }}>
          {allOpen ? <ChevronsDownUp size={15}/> : <ChevronsUpDown size={15}/>}{allOpen ? '모두 접기' : '모두 펼치기'}
        </button>
      </div>}
    </div>
    {!shown.length && <div className="ec-empty"><SearchX size={28}/><p>{filtered ? '조건에 맞는 엣지 케이스가 없습니다.' : '등록된 엣지 케이스가 없습니다.'}</p></div>}
    <div className="ec-cases">
      {grouped.map(({name, items, Icon}) => {
        const collapsed = !filtered && folded.has(name);
        const split = Math.ceil(items.length / 2);
        const sectionId = 'ec-group-' + name.replaceAll(' ', '-');
        const canSplit = items.length > 1 && !descriptions && !words.length && !allOpen;
        const heading = <><Icon size={16} aria-hidden="true"/>{name} <span>{items.length}</span></>;
        return <section className="ec-group" data-format={name} key={name} aria-label={name}>
          {!group && <h2>{filtered ? heading : <button type="button" onClick={() => toggleGroup(name)}
            aria-expanded={!collapsed} aria-controls={sectionId}>
            {heading}<ChevronDown size={14} aria-hidden="true"/>
          </button>}</h2>}
          <div hidden={collapsed} id={sectionId}
            className={'ec-stacks' + (canSplit ? ' can-split' : '')}>
            {!collapsed && [items.slice(0, split), items.slice(split)].map((part, index) => part.length > 0 &&
              <div className="ec-stack" key={index}>{part.map(item => panel(item))}</div>)}
          </div>
        </section>;
      })}
    </div>
    {selected.length > 0 && <div className="ec-selection" aria-label="비교할 사례" role="group">
      <Columns2 size={17} aria-hidden="true"/>
      {selected.map(item => <button className="ec-remove" type="button" key={item.id}
        aria-label={(exampleOf(item)?.title ?? item.title) + ' 비교에서 빼기'} onClick={() => pin(item.id)}>
        <span>{exampleOf(item)?.title ?? item.title}</span><X size={14}/>
      </button>)}
      {selected.length === 2 ? <button type="button" className="ec-compare" onClick={() => setComparing(true)}>
        <Check size={15}/>나란히 비교</button> : <span>한 건 더 선택하세요</span>}
    </div>}
    <Modal open={active && comparing && selected.length === 2} title="두 사례 비교" size="lg" onClose={() => setComparing(false)}>
      <Pair items={selected}/>
    </Modal>
  </>;
}

export default function EdgeCases({ active = true, focus, onNavigate }: { active?: boolean; focus?: string; onNavigate: Navigate }) {
  const [catalog, setCatalog] = useState<EdgeCaseCatalog>();
  const [error, setError] = useState<string>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setError(undefined);
    getEdgeCases(controller.signal).then(next => {
      if (!controller.signal.aborted) setCatalog(next);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '목록을 읽지 못했습니다.');
    });
    return () => controller.abort();
  }, [active, attempt]);
  return <div className="ec-root">
    {!catalog && <PageHeader title="엣지 케이스"/>}
    {error && <div role="alert" className="ec-load">{error}<button type="button" onClick={() => setAttempt(attempt + 1)}>다시 시도</button></div>}
    {!catalog && !error && <p role="status" className="ec-load"><LoaderCircle className="ui-spin" size={16}/>목록을 불러오는 중입니다.</p>}
    {catalog && <Cases {...{catalog, active, focus, onNavigate}}/>}
  </div>;
}
