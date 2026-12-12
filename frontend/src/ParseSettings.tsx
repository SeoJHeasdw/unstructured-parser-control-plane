import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import {
  ArrowUpRight, Check, ChevronDown, ChevronsDownUp, ChevronsUpDown, FileCode2, FileSpreadsheet,
  FileText, Files, Image, Info, LayoutGrid, LoaderCircle, Mail, Presentation, RefreshCw, RotateCcw, Search, SearchX, Type, X,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { getParseSettings, saveParseSettings } from './api/live';
import type { ParsePolicy, PolicyKey } from './api/live';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import './parseSettings.css';

const ORIGIN: Record<ParsePolicy['origin'], string> = { saved: '이 화면에서 저장', env: '.env 값', default: '추천 기본값' };
const GROUP_ICON: Record<string, LucideIcon> = {
  Excel: FileSpreadsheet, PowerPoint: Presentation, PDF: FileText, Word: FileText,
  HTML: FileCode2, 메일: Mail, 그림: Image, 글자: Type,
};

function split(label: string): [string, string] {
  const at = label.indexOf(' — ');
  return at < 0 ? [label, ''] : [label.slice(0, at), label.slice(at + 3)];
}

function GroupIcon({ group }: { group: string }) {
  const Icon = GROUP_ICON[group] ?? Files;
  return <Icon size={17} data-group={group} aria-hidden="true" />;
}

function matches(policy: ParsePolicy, terms: string[]) {
  const text = [policy.label, policy.group, ...policy.formats, policy.reason,
    ...policy.choices.map(choice => choice.label), ...(policy.edge_cases ?? []).map(item => item.title)].join(' ').toLowerCase();
  return terms.every(term => text.includes(term));
}

function searchTerms(query: string) {
  return query.trim().toLowerCase().split(/\s+/).filter(Boolean);
}

function PolicyRow({ policy, busy, saving, saved, target, expanded, onToggle, onChange, onNavigate }: {
  policy: ParsePolicy; busy: boolean; saving: boolean; saved: boolean; target: boolean; expanded: boolean; onToggle: () => void;
  onChange: (value: string | null) => void; onNavigate: (route: WorkspaceRoute) => void;
}) {
  const name = useId();
  const off = policy.value !== policy.default;
  const choices = policy.choices.map(choice => {
    const [head, tail] = split(choice.label);
    return { ...choice, head, tail };
  });
  if (choices.length === 2 && choices[0].value === 'include' && choices[1].value === 'exclude') choices.reverse();
  const current = choices.find(choice => choice.value === policy.value);
  const recommended = choices.find(choice => choice.value === policy.default);
  return <section id={`ps-${policy.key}`} className={'ps-row' + (off ? ' is-off' : '') + (target ? ' is-target' : '')} aria-labelledby={`${name}-label`}>
    <div className="ps-line">
      <div className="ps-content">
        <div className="ps-name">
          <h3 id={`${name}-label`}><button type="button" aria-controls={name} aria-expanded={expanded} onClick={onToggle}
            data-tip={expanded ? '상세 설명 접기' : '선택지 설명과 추천 이유 보기'}>
            <ChevronDown size={15} aria-hidden="true" />{policy.label}
          </button></h3>
          {off && <span className="ps-off">추천과 다름</span>}
        </div>
        {current?.tail && <p className="ps-effect">{current.tail}</p>}
        {!policy.checked_by_source && <p className="ps-note">자동 대조의 원본 글자는 이 값을 따르지 않습니다.</p>}
        {(policy.origin !== 'default' || saving || saved) && <div className="ps-state">
          {saving ? <span role="status"><LoaderCircle size={13} className="ui-spin" aria-hidden="true" />저장 중</span>
            : saved && <span className="ps-saved" role="status"><Check size={13} aria-hidden="true" />저장함 · 새 파싱부터</span>}
          {policy.origin !== 'default' && <span>{ORIGIN[policy.origin]}</span>}
          {policy.origin === 'saved' && <button type="button" disabled={busy} onClick={() => onChange(null)}
            data-tip="저장값을 지우면 .env 값이나 추천 기본값으로 돌아갑니다"><RotateCcw size={12} aria-hidden="true" />저장값 지우기</button>}
        </div>}
      </div>
      <div className="ps-choices" role="radiogroup" aria-labelledby={`${name}-label`} aria-busy={saving || undefined}>
        {choices.map(choice => {
          const on = policy.value === choice.value;
          return <label key={choice.value} className={'ps-choice' + (on ? ' is-on' : '')} data-tip={on || expanded || !choice.tail ? undefined : choice.tail}>
            <input type="radio" name={name} value={choice.value} checked={on} aria-disabled={busy || undefined}
              aria-describedby={choice.tail ? `${name}-${choice.value}` : undefined} onChange={() => { if (!busy) onChange(choice.value); }} />
            {on && <Check size={14} strokeWidth={2.5} aria-hidden="true" />}
            <b>{choice.head}</b>
            {choice.value === policy.default && <em>추천</em>}
          </label>;
        })}
      </div>
    </div>
    <div className="ps-details" id={name} hidden={!expanded}>
      <div className="ps-explanation">
        <p><strong>추천 이유 · {recommended?.head}</strong>{policy.reason}</p>
        <dl>{choices.map(choice => choice.tail && <div key={choice.value}><dt>{choice.head}</dt>
          <dd id={`${name}-${choice.value}`}>{choice.tail}</dd></div>)}</dl>
      </div>
      <div className="ps-meta">
        {policy.origin === 'default' && <span>{ORIGIN.default}</span>}
        <span>{policy.formats.join(' · ')}</span>
        {policy.edge_cases?.map(item =>
          <WorkspaceLink key={item.id} to={{ page: 'edgecases', edge: item.id }} onNavigate={onNavigate}>
            엣지 케이스 · {item.title}<ArrowUpRight size={13} aria-hidden="true" /></WorkspaceLink>)}
      </div>
    </div>
  </section>;
}

export default function ParseSettings({ active = true, focus, onNavigate }: { active?: boolean; focus?: string; onNavigate: (route: WorkspaceRoute) => void }) {
  const [policies, setPolicies] = useState<ParsePolicy[]>();
  const [loadError, setLoadError] = useState<string>();
  const [reload, setReload] = useState(0);
  const [failure, setFailure] = useState<{ key: PolicyKey; message: string }>();
  const [saving, setSaving] = useState<PolicyKey>();
  const [saved, setSaved] = useState<PolicyKey>();
  const [onlyOff, setOnlyOff] = useState(false);
  const [group, setGroup] = useState('');
  const [query, setQuery] = useState('');
  const [opened, setOpened] = useState<Set<PolicyKey>>(new Set());
  const [searchOpened, setSearchOpened] = useState<Set<PolicyKey>>(new Set());
  const searchRef = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const target = policies?.find(policy => policy.key === focus)?.key;

  useEffect(() => {
    if (!active) { setSaved(undefined); return; }
    const controller = new AbortController();
    setLoadError(undefined); setFailure(undefined);
    getParseSettings(controller.signal).then(next => {
      if (!controller.signal.aborted) setPolicies(next);
    }).catch(reason => {
      if (!controller.signal.aborted) setLoadError(reason instanceof Error ? reason.message : '파싱 설정을 읽지 못했습니다.');
    });
    return () => controller.abort();
  }, [active, reload]);

  useLayoutEffect(() => {
    if (!active || !target) return;
    setOnlyOff(false); setQuery(''); setGroup('');
    setOpened(prev => new Set(prev).add(target));
    const frame = requestAnimationFrame(() => document.getElementById(`ps-${target}`)?.scrollIntoView?.({ block: 'center' }));
    return () => cancelAnimationFrame(frame);
  }, [active, target]);

  async function change(policy: ParsePolicy, value: string | null) {
    setSaving(policy.key); setSaved(undefined); setFailure(undefined);
    try {
      setPolicies(await saveParseSettings({ [policy.key]: value }));
      setSaved(policy.key);
    } catch (reason) {
      setFailure({ key: policy.key, message: reason instanceof Error ? reason.message : '저장하지 못했습니다.' });
    } finally {
      setSaving(undefined);
    }
  }

  const all = policies ?? [];
  const groups = [...new Set(all.map(policy => policy.group))];
  const off = all.filter(policy => policy.value !== policy.default).length;
  const count = (origin: ParsePolicy['origin']) => all.filter(policy => policy.origin === origin).length;
  const terms = searchTerms(query);
  const expanded = terms.length ? searchOpened : opened;
  const setExpanded = terms.length ? setSearchOpened : setOpened;
  const filtered = all.filter(policy => (!onlyOff || policy.value !== policy.default || policy.key === saved) && matches(policy, terms));
  const shown = filtered.filter(policy => !group || policy.group === group);
  const allExpanded = shown.length > 0 && shown.every(policy => expanded.has(policy.key));
  function search(text: string) {
    setQuery(text);
    const words = searchTerms(text);
    const next = new Set(opened);
    for (const policy of all) {
      const visible = [policy.label, policy.group, ...(policy.formats.length <= 4 ? policy.formats : [])].join(' ').toLowerCase();
      if (matches(policy, words) && words.some(word => !visible.includes(word))) next.add(policy.key);
    }
    setSearchOpened(next);
    startList();
  }
  function toggle(keys: PolicyKey[], open: boolean) {
    setExpanded(previous => {
      const next = new Set(previous);
      for (const key of keys) open ? next.add(key) : next.delete(key);
      return next;
    });
  }
  function startList() {
    if (root.current && root.current.getBoundingClientRect().top < 0) root.current.scrollIntoView?.({ block: 'start' });
  }
  function clearFilters() {
    setOnlyOff(false); setQuery(''); setGroup(''); setSaved(undefined);
    searchRef.current?.focus({ preventScroll: true }); startList();
  }

  if (loadError) return <div className="ps-message is-error" role="alert">{loadError}
    <button className="button-secondary" onClick={() => setReload(n => n + 1)}>다시 시도</button></div>;
  if (!policies) return <p className="ps-message" role="status"><LoaderCircle size={14} className="ui-spin" aria-hidden="true" />파싱 설정을 불러오는 중입니다.</p>;
  return <div className="ps-root" ref={root}>
    <aside className="ps-sidebar">
      <nav aria-label="파싱 설정 그룹">
        {['', ...groups].map(item => <button type="button" key={item} aria-pressed={group === item}
          onClick={() => { setGroup(item); startList(); }}>
          {item ? <GroupIcon group={item} /> : <LayoutGrid size={17} aria-hidden="true" />}
          {item || '전체 항목'}<span className="ui-num">{item ? filtered.filter(policy => policy.group === item).length : filtered.length}</span>
        </button>)}
      </nav>
      <div className="ps-counts">
        <span>이 화면에서 저장 <b className="ui-num">{count('saved')}</b></span>
        {count('env') > 0 && <span>.env 값 <b className="ui-num">{count('env')}</b></span>}
      </div>
      <div className="ps-help" role="note" aria-label="파싱 설정 적용 안내">
        <p><Info size={16} aria-hidden="true"/><span>한 문서만 다르게 처리하려면 문서 상세의 <strong>‘파싱 옵션’</strong>을 사용하세요.</span></p>
        <p><RefreshCw size={15} aria-hidden="true"/><span>기존 결과는 <strong>다시 파싱</strong>해야 바뀝니다.</span></p>
      </div>
    </aside>
    <div className="ps-main">
      <div className="ps-summary">
        <div className="ps-search"><Search size={16} aria-hidden="true" />
          <input type="search" ref={searchRef} value={query} aria-label="파싱 설정 검색" placeholder="설정 이름, 확장자, 설명 검색"
            onChange={event => search(event.target.value)} />
          {query && <button className="plain-icon" aria-label="검색어 지우기" data-tip="검색어 지우기" onClick={() => {
            setQuery(''); searchRef.current?.focus(); startList();
          }}><X size={15} /></button>}
        </div>
        <label className="ps-filter">
          <input type="checkbox" aria-label="추천과 다른 항목만" checked={onlyOff} disabled={!off && !onlyOff} onChange={event => {
            setOnlyOff(event.target.checked); setSaved(undefined); startList();
          }}/>
          <span>추천과 다름 <b className="ui-num">{off}</b></span>
        </label>
        <button className="ps-expand" disabled={!shown.length} onClick={() => toggle(shown.map(p => p.key), !allExpanded)}>
          {allExpanded ? <ChevronsDownUp size={16} aria-hidden="true"/> : <ChevronsUpDown size={16} aria-hidden="true"/>}
          {allExpanded ? '설명 접기' : '설명 펼치기'}
        </button>
        {failure && <div className="ps-message is-error" role="alert">{all.find(policy => policy.key === failure.key)?.label} · {failure.message}
          <button className="plain-icon" aria-label="오류 안내 닫기" data-tip="닫기" onClick={() => setFailure(undefined)}><X size={16} /></button></div>}
      </div>
      {!shown.length && <div className="ps-empty" role="status"><SearchX size={28} aria-hidden="true" />
        {onlyOff && !off ? '추천과 다른 항목이 없습니다.' : '조건에 맞는 설정이 없습니다.'}
        <button className="button-secondary" onClick={clearFilters}>필터 초기화</button></div>}
      {groups.map(item => {
        const rows = shown.filter(policy => policy.group === item);
        if (!rows.length) return null;
        const formats = [...new Set(rows.flatMap(row => row.formats))];
        return <section key={item} className="ps-group" aria-label={item}>
          <header><GroupIcon group={item} /><h2>{item}</h2>
            {formats.length > 4 ? <span data-tip={formats.join(' · ')} tabIndex={0}>{formats.length}개 형식</span>
              : formats.join('') !== item && <span>{formats.join(' · ')}</span>}
          </header>
          {rows.map(policy => <PolicyRow key={policy.key} policy={policy} busy={saving !== undefined}
            saving={saving === policy.key} saved={saved === policy.key} target={target === policy.key}
            expanded={expanded.has(policy.key)} onToggle={() => toggle([policy.key], !expanded.has(policy.key))}
            onChange={value => change(policy, value)} onNavigate={onNavigate} />)}
        </section>;
      })}
    </div>
  </div>;
}
