import { sourcePathText } from './api';
import type { Origin } from './api';
import type { Similar } from './register';
import './designs.css';

/** 용어 등록 신청과 승인 관리(용어 탭)가 같은 순서로 보이는 열. 두 화면을 띄워 놓고 대화할 수 있게 맞춘다. */
export const SHARED_TERM_COLUMNS = ['영문명', '영문 약어', '용어 설명', '도메인', '비교'] as const;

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
