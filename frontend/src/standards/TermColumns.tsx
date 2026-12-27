import { Fragment } from 'react';
import type { ReactNode } from 'react';
import { BookOpen } from 'lucide-react';
import ColumnFilter from './ColumnFilter';
import type { FilterSource } from './columnFilters';
import { states } from './designs';
import type { Similar } from './register';
import './designs.css';

export const fields = ['name','definition','abbr','domain','system','table'] as const;
export const extraColumns = ['words','basis','datatype','schema','korean'] as const;
export const mappingLabels = {
  english:'영문명', column:'원천 컬럼', state:'상태', name:'용어', definition:'용어 설명', abbr:'영문 컬럼명 / 약어',
  domain:'도메인', system:'원천 시스템', table:'원천 테이블', words:'단어 조합', basis:'추천 근거',
  datatype:'자료형', schema:'스키마', korean:'기존 한글명',
};

export type MappingColumn = typeof fields[number] | typeof extraColumns[number] | 'english';
/** 원천 마스터의 열 구성. 숨기는 열만 적는다. 행·원천 컬럼·상태는 늘 보인다. */
export const mappingViews: Record<string, {label:string; hide:MappingColumn[]}> = {
  all: {label:'모든 열', hide:[]},
  mapping: {label:'매핑 점검', hide:['system','table','datatype','schema','english']},
  spec: {label:'규격 비교', hide:['definition','words','basis','english']},
};

/** changed: 승인 관리에서 용어 바로 뒤에 두는 '변경 내용' 머리글. */
export function MappingHeaders({filters, review, changed, hide=[]}: {filters?:FilterSource; review?:ReactNode; changed?:ReactNode; hide?:MappingColumn[]}) {
  return <>
    <th>행</th>
    <th>원천 컬럼<ColumnFilter column="column" label="원천 컬럼" source={filters}/></th>
    <th>상태{review ?? <ColumnFilter column="state" label="상태" source={filters} text={false} show={value=>states[value as keyof typeof states] ?? value}/>}</th>
    {[...fields,...extraColumns].filter(key=>!hide.includes(key)).map(key=><Fragment key={key}><th data-col={key}>{key==='name' && !review ?
      <span data-tip="용어 등록 신청에서 정한 확정 용어가 여기에 저장됩니다. 승인 후에는 승인된 이름이 표시됩니다.">확정 용어</span> : mappingLabels[key]}
      {!(review && key==='basis') && <ColumnFilter column={review && key==='definition'?'description':key} label={mappingLabels[key]} source={filters}/>}
    </th>{key==='name' && changed}</Fragment>)}
    {!review && !hide.includes('english') && <th>영문명<ColumnFilter column="english" label="영문명" source={filters}/></th>}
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

export function CompareCell({items}: {items?: Similar[]}) {
  if (!items?.length) return <span className="std-blank">겹치는 승인 용어 없음</span>;
  return <ul className="term-compare">{items.map(item => <li key={item.relation + item.line}>
    <span className="std-code is-warn">{item.relation}</span> <b>{item.name}</b> <code>{item.abbr || '—'}</code>
    <small>{[item.domain, item.id, '원천 ' + item.sources + '개'].filter(Boolean).join(' · ')}</small></li>)}</ul>;
}

export function Description({text}: {text?: string}) {
  return text ? <span className="std-clamp" title={text}>{text}</span> : <span className="std-blank">—</span>;
}
