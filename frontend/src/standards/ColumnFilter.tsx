import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent, RefObject } from 'react';
import { createPortal } from 'react-dom';
import { Funnel, X } from 'lucide-react';
import { withRule } from './columnFilters';
import type { Choices, ColumnRules, FilterSource } from './columnFilters';
import './columnFilter.css';

type Props = {column:string; label:string; source?:FilterSource; text?:boolean; choices?:boolean; show?:(value:string)=>string};
const BLANK = '(빈 값)';
const WIDTH = 288;

/** 표 머리글 옆 엑셀식 필터 단추. 글자 포함 또는 값 선택 중 하나로 그 열만 거른다. */
export default function ColumnFilter({source, ...rest}:Props) {
  return source ? <Anchored {...rest} source={source}/> : null;
}

function Anchored({column, label, source, text = true, choices = true, show}:Props & {source:FilterSource}) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const rule = source.rules[column];
  return <>
    <button ref={button} type="button" className={'col-filter' + (rule ? ' is-active' : '')} aria-label={label + ' 필터' + (rule ? ' 적용 중' : '')}
      aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}><Funnel size={12} aria-hidden="true"/></button>
    {open && <Panel column={column} label={label} source={source} text={text} choices={choices} show={show ?? (value => value)} anchor={button}
      close={() => {setOpen(false); button.current?.focus({preventScroll:true});}}/>}
  </>;
}

function Panel({column, label, source, text, choices, show, anchor, close}:{
  column:string; label:string; source:FilterSource; text:boolean; choices:boolean; show:(value:string)=>string;
  anchor:RefObject<HTMLButtonElement | null>; close:()=>void;
}) {
  const rule = source.rules[column];
  const [kind, setKind] = useState<'contains' | 'values'>(rule?.mode ?? (text ? 'contains' : 'values'));
  const [needle, setNeedle] = useState(rule?.mode === 'contains' ? rule.text : '');
  const [picked, setPicked] = useState<string[]>(rule?.mode === 'values' ? rule.values : []);
  const [query, setQuery] = useState('');
  const [found, setFound] = useState<Choices>();
  const [error, setError] = useState('');
  const [place, setPlace] = useState<{top:number; left:number}>();
  const panel = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const box = anchor.current?.getBoundingClientRect();
    if (box) setPlace({top:Math.min(box.bottom + 4, Math.max(8, window.innerHeight - 380)), left:Math.max(8, Math.min(box.left, window.innerWidth - WIDTH - 8))});
  }, [anchor]);
  useEffect(() => {
    if (!choices) return;
    let live = true;
    const timer = window.setTimeout(() => {
      source.choices(column, query).then(result => {if (live) {setFound(result); setError('');}}, e => {if (live) setError((e as Error).message);});
    }, query ? 150 : 0);
    return () => {live = false; window.clearTimeout(timer);};
    // 선택지는 열고 검색어를 바꿀 때만 읽는다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [column, query]);
  useEffect(() => {
    const away = (event:Event) => {
      const target = event.target as Node;
      if (!panel.current?.contains(target) && !anchor.current?.contains(target)) close();
    };
    const move = (event:Event) => {if (!panel.current?.contains(event.target as Node)) close();};
    document.addEventListener('pointerdown', away, true);
    window.addEventListener('scroll', move, true);
    window.addEventListener('resize', close);
    return () => {
      document.removeEventListener('pointerdown', away, true);
      window.removeEventListener('scroll', move, true);
      window.removeEventListener('resize', close);
    };
    // 바깥을 누르거나 표를 움직이면 닫는다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const lower = query.trim().toLowerCase();
  const listed = found?.values ?? [];
  const extra = picked.filter(value => !listed.includes(value) && (!lower || show(value).toLowerCase().includes(lower)));
  const shown = [...extra, ...listed];
  function choose(values:string[]) {
    if (values.length > 50) {setError('한 열에 최대 50개까지 선택할 수 있습니다.'); return;}
    setError('');
    setPicked(values);
    setKind('values');
    setNeedle('');
    source.change(withRule(source.rules, column, values.length ? {mode:'values', values} : undefined));
  }
  function apply() {
    const typed = needle.trim();
    if (kind === 'contains') source.change(withRule(source.rules, column, typed ? {mode:'contains', text:typed} : undefined));
    close();
  }
  function key(event:KeyboardEvent) {
    event.stopPropagation();
    if (event.key === 'Escape') {event.preventDefault(); close();}
    if (event.key === 'Enter' && !event.nativeEvent.isComposing && (event.target as HTMLElement).tagName === 'INPUT'
      && (event.target as HTMLInputElement).type !== 'checkbox') {event.preventDefault(); apply();}
  }
  return createPortal(<div ref={panel} className="col-filter-panel" role="dialog" aria-label={label + ' 필터'} style={{...place, width:WIDTH}}
    onKeyDown={key} onBlur={event => {
      const next = event.relatedTarget as Node | null;
      if (next && !panel.current?.contains(next) && !anchor.current?.contains(next)) close();
    }}>
    <strong>{label}</strong>{choices && <small>체크 즉시 반영 · {picked.length}개 선택</small>}
    {text && <label className={kind === 'contains' ? 'is-chosen' : ''}><span>포함하는 글자</span>
      <input autoFocus type="search" maxLength={200} value={needle} aria-label={label + ' 포함 글자'} placeholder="예: 고객"
        onChange={event => {setNeedle(event.target.value); setKind('contains');}}/></label>}
    {choices && <div className={'col-filter-values' + (kind === 'values' ? ' is-chosen' : '')}>
      <input autoFocus={!text} type="search" maxLength={200} value={query} aria-label={label + ' 값 검색'} placeholder="값 목록에서 찾기"
        onChange={event => setQuery(event.target.value)}/>
      <div className="col-filter-tools">
        <button type="button" className="text-button" disabled={!found || found.partial || !listed.length}
          onClick={() => {choose(Array.from(new Set([...picked, ...listed])));}}>목록 전체 선택</button>
        <button type="button" className="text-button" disabled={!picked.length} onClick={() => {choose([]);}}>선택 해제</button>
      </div>
      <ul aria-label={label + ' 값 목록'}>
        {shown.map(value => <li key={value}><label><input type="checkbox" checked={picked.includes(value)}
          onChange={event => {choose(event.target.checked ? [...picked, value] : picked.filter(item => item !== value));}}/>
          <span className={value ? '' : 'std-blank'}>{show(value) || BLANK}</span></label></li>)}
        {found && !shown.length && <li className="std-blank">{query ? '일치하는 값이 없습니다.' : '값이 없습니다.'}</li>}
        {!found && !error && <li className="std-blank" role="status">불러오는 중…</li>}
      </ul>
      {found?.partial && <small>값이 많거나 길어서 일부만 보입니다. 검색하거나 글자 포함 조건을 쓰세요.</small>}
    </div>}
    {error && <p className="std-error" role="alert">{error}</p>}
    <div className="col-filter-foot">
      <button type="button" className="text-button" disabled={!rule} onClick={() => {source.change(withRule(source.rules, column)); close();}}>이 열 필터 해제</button>
      <span className="std-spacer"/>
      <button type="button" className="button-primary" onClick={apply}>{kind === 'contains' && (needle.trim() || rule?.mode === 'contains') ? '글자 적용' : '닫기'}</button>
    </div>
  </div>, document.body);
}

/** 적용 중인 열 필터를 표 위에 보여 주고 하나씩 또는 모두 해제한다. */
export function FilterSummary({rules, labels, show, change}:{
  rules:ColumnRules; labels:Record<string, string>; show?:(column:string, value:string)=>string; change:(rules:ColumnRules)=>void;
}) {
  const active = Object.entries(rules);
  if (!active.length) return null;
  const name = (column:string, value:string) => (show?.(column, value) ?? value) || BLANK;
  return <div className="col-filter-summary" role="group" aria-label="적용 중인 열 필터">
    {active.map(([column, rule]) => <span key={column}><b>{labels[column] ?? column}</b>
      {rule.mode === 'contains' ? ' “' + rule.text + '” 포함' : ' ' + name(column, rule.values[0]) + (rule.values.length > 1 ? ' 외 ' + (rule.values.length - 1) + '개' : '')}
      <button type="button" aria-label={(labels[column] ?? column) + ' 필터 해제'} onClick={() => change(withRule(rules, column))}><X size={12}/></button></span>)}
    <button type="button" className="text-button" onClick={() => change({})}>열 필터 모두 해제</button>
  </div>;
}
