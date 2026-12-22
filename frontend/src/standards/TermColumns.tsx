import type { ReactNode } from 'react';
import { BookOpen } from 'lucide-react';
import ColumnFilter from './ColumnFilter';
import type { FilterSource } from './columnFilters';
import { states } from './designs';
import { sourcePathText } from './api';
import type { Origin } from './api';
import type { Similar } from './register';
import './designs.css';

export const TERM_COLUMNS = ['영문명', '영문 약어', '용어 설명', '도메인', '비교'] as const;
export const fields = ['name','definition','abbr','domain','system','table'] as const;
export const extraColumns = ['words','basis','datatype','schema','korean'] as const;
export const mappingLabels = {
  english:'영문명', column:'원천 컬럼', state:'상태', name:'용어', definition:'용어 설명', abbr:'영문 컬럼명 / 약어',
  domain:'도메인', system:'원천 시스템', table:'원천 테이블', words:'단어 조합', basis:'추천 근거',
  datatype:'자료형', schema:'스키마', korean:'기존 한글명',
};

export function MappingHeaders({filters, review}: {filters?:FilterSource; review?:ReactNode}) {
  return <>
    <th>행</th>
    <th>원천 컬럼<ColumnFilter column="column" label="원천 컬럼" source={filters}/></th>
    <th>상태{review ?? <ColumnFilter column="state" label="상태" source={filters} text={false} show={value=>states[value as keyof typeof states] ?? value}/>}</th>
    {[...fields,...extraColumns].map(key=><th key={key}>{key==='name' && !review ?
      <span data-tip="용어 등록 신청에서 고른 용어가 여기에 저장됩니다. 승인 후에는 승인된 이름이 표시됩니다.">신청 용어</span> : mappingLabels[key]}
      {!(review && key==='basis') && <ColumnFilter column={review && key==='definition'?'description':key} label={mappingLabels[key]} source={filters}/>}
    </th>)}
    {!review && <th>영문명<ColumnFilter column="english" label="영문명" source={filters}/></th>}
  </>;
}

export function MappingOrigin({column, system, table, more=0, disabled, expanded, onClick}: {
  column:string; system?:string; table?:string; more?:number; disabled?:boolean; expanded?:boolean; onClick:()=>void;
}) {
  const path = [system,table].filter(Boolean).join('.');
  return <button className="design-origin" onClick={onClick} disabled={disabled} aria-expanded={expanded}
    aria-label={[(column || '원천 미연결'), path, more > 0 && '외 '+more+'개', expanded === undefined ? '업무 근거' : '신청 상세'].filter(Boolean).join(' ')}
    data-tip={[path,column].filter(Boolean).join('.') || '원천 미연결'}>
    <BookOpen size={14}/><span><b>{column || '미연결'}</b><small>{path || '테이블 미지정'}</small></span>
    {more > 0 && <strong>+{more.toLocaleString()}</strong>}
  </button>;
}

export function OriginCell({sources, korean}: {sources: Origin[]; korean?: string}) {
  return <div className="term-origin">
    {sources.slice(0, 2).map(row => <code key={sourcePathText(row)}>{sourcePathText(row)}</code>)}
    {sources.length > 2 && <small>외 {(sources.length - 2).toLocaleString()}개</small>}
    {korean && <small>기존 한글명 · {korean}</small>}
  </div>;
}

export function CompareCell({items}: {items?: Similar[]}) {
  if (!items?.length) return <span className="std-blank">겹치는 승인 용어 없음</span>;
  return <ul className="term-compare">{items.map(item => <li key={item.relation + item.line}>
    <span className="std-code is-warn">{item.relation}</span> <b>{item.name}</b> <code>{item.abbr || '—'}</code>
    <small>{[item.domain, item.id, '원천 ' + item.sources + '개'].filter(Boolean).join(' · ')}</small></li>)}</ul>;
}

export function Description({text}: {text?: string}) {
  return text ? <span className="std-clamp" title={text}>{text}</span> : <span className="std-blank">—</span>;
}
