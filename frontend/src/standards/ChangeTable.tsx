import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { savedAt, sourcePathText } from './api';
import type { Entry, Kind } from './api';
import type { Opinion } from './ai';
import { labels } from './EntryEditor';
import { kinds } from './governance';
import type { Change } from './governance';
import './review.css';

type Field = keyof typeof labels;

/** 사전마다 검토하는 순서. 앞의 core는 새로 더하는 항목에서 비어 있어도 보인다. */
const ORDER: Record<Kind, {core: Field[]; rest: Field[]}> = {
  terms: {core:['name','words','english','abbr','domain','description'], rest:['note','id','deleted']},
  words: {core:['name','classifier','english','abbr','description'], rest:['synonyms','similar','forbidden','domain','note','id','deleted']},
  domains: {core:['name','domain','type','length'], rest:['format','description','note','id','deleted']},
};

const RENAMED: Partial<Record<Kind, Partial<Record<Field, string>>>> = {
  terms: {name:'용어명', description:'용어 설명'}, words: {name:'단어명', description:'단어 정의'}, domains: {name:'도메인 그룹', domain:'표준 도메인'},
};
export const fieldLabel = (kind: Kind, key: Field) => RENAMED[kind]?.[key] ?? labels[key];

export function fieldValue(entry: Change['before'] | undefined, key: Field) {
  if (key === 'sources') return entry?.sources?.map(sourcePathText).join(', ') || '';
  const value = entry?.[key];
  return Array.isArray(value) ? value.join(', ') : String(value ?? '');
}

/** 목록 한 줄에 보일 변경 요약 */
export function summary(item: Change) {
  const entry = item.after || item.before;
  if (item.action === 'edit') {
    const fields = (Object.keys(labels) as Field[]).filter(k => fieldValue(item.before,k) !== fieldValue(item.after,k));
    const key = fields[0];
    if (key === 'sources') return <>원천 {item.before?.sources?.length ?? 0}개 → {item.after?.sources?.length ?? 0}개</>;
    if (key) return <>
      {fieldLabel(item.kind, key)}{' '}
      <del>{fieldValue(item.before,key) || '미지정'}</del> → <ins>{fieldValue(item.after,key) || '비우기'}</ins>
      {fields.length > 1 && ' 외 ' + (fields.length-1) + '건'}
    </>;
  }
  if (item.kind === 'domains') return item.action === 'delete' && item.linked_terms ? '사용 중인 규격 · 대체 선택 필요' : entry?.domain;
  return [entry?.abbr, item.kind === 'terms' ? entry?.domain : entry?.english, entry?.classifier === 'Y' && '분류어'].filter(Boolean).join(' · ') || entry?.description || '세부 내용 확인';
}

function OriginList({rows, label}: {rows: NonNullable<Entry['sources']>; label: string}) {
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  if (!rows.length) return null;
  const shown = rows.filter(r => sourcePathText(r).toLowerCase().includes(query.toLowerCase()));
  return <section className="change-origins">
    <header><strong>{label} {rows.length.toLocaleString()}개</strong>
      {rows.length > 5 && <input type="search" aria-label="원천 검색" placeholder="시스템, 테이블, 컬럼" value={query}
        onChange={e => {setQuery(e.target.value);setPage(0);}}/>}</header>
    <ul>{shown.slice(page*50,page*50+50).map(row => <li key={sourcePathText(row)}>{sourcePathText(row)}</li>)}</ul>
    {!shown.length && <p>일치하는 원천이 없습니다.</p>}
    {shown.length > 50 && <div><button className="text-button" disabled={!page} onClick={() => setPage(page-1)}>이전</button>
      {page+1} / {Math.ceil(shown.length/50)}
      <button className="text-button" disabled={page*50+50 >= shown.length} onClick={() => setPage(page+1)}>다음</button></div>}
  </section>;
}

function Origins({item}: {item: Change}) {
  const before = item.before?.sources ?? [], after = item.after?.sources ?? [];
  if (!item.before || !item.after) return <OriginList label="원천" rows={item.after ? after : before}/>;
  const old = new Set(before.map(sourcePathText)), next = new Set(after.map(sourcePathText));
  const added = after.filter(r => !old.has(sourcePathText(r))), removed = before.filter(r => !next.has(sourcePathText(r)));
  return <>
    <OriginList label="더하는 원천" rows={added}/><OriginList label="빼는 원천" rows={removed}/>
    <OriginList label={added.length || removed.length ? '그대로인 원천' : '원천'} rows={after.filter(r => old.has(sourcePathText(r)))}/>
  </>;
}

const toneOf = (text: string) => text.includes('“') ? 'is-quoted' : text.startsWith('AI ') ? 'is-guess' : 'is-warn';

/** 항목마다 지금 값, 신청값, 승인할 값을 나란히 놓는다. 바뀐 항목이 먼저다. */
export function ChangeTable({item, corrected, result = '신청값'}: {item: Change; corrected?: {after: Entry; warnings: string[]}; result?: string}) {
  const [open, setOpen] = useState(false);
  const columns = [
    {label:item.status && item.status !== 'pending' ? '변경 전' : '지금 사전', entry:item.before},
    {label:'신청 원안', entry:item.submitted_entry ?? (corrected ? item.after : undefined)},
    {label:corrected ? '승인 예정' : item.submitted_entry ? '관리자 수정 후 승인' : result, entry:corrected?.after ?? item.after},
  ].filter((column): column is {label: string; entry: Entry} => !!column.entry);
  const {core, rest} = ORDER[item.kind] ?? ORDER.terms;
  const rows = [...core, ...rest].map(key => {
    const values = columns.map(column => fieldValue(column.entry, key));
    return {key, values, changed:columns.length > 1 && values.some(value => value !== values[0])};
  }).filter(row => row.changed || row.values.some(Boolean) || columns.length === 1 && item.action === 'add' && core.includes(row.key));
  const main = columns.length > 1 ? rows.filter(row => row.changed) : rows;
  const same = columns.length > 1 ? rows.filter(row => !row.changed) : [];
  const notes = [...new Set([...item.submitted_warnings ?? [], ...corrected?.warnings ?? item.warnings])];
  return <div className="change-table">
    {!!notes.length && <ul className="change-notes" aria-label="확인 사항">{notes.map(text => <li key={text} className={toneOf(text)}>{text}</li>)}</ul>}
    <table>
      <thead><tr><th>항목</th>{columns.map(column => <th key={column.label}>{column.label}</th>)}</tr></thead>
      <tbody>{[...main, ...open ? same : []].map(row => <tr key={row.key} className={row.changed ? 'is-changed' : ''}>
        <th scope="row">{fieldLabel(item.kind, row.key)}</th>
        {row.values.map((value, at) => <td key={at} className={row.changed && at > 0 && value !== row.values[at-1] ? 'is-new' : row.changed && at === 0 ? 'is-old' : ''}>
          {value || <span className="std-blank">{row.changed && at ? '비움' : '비어 있음'}</span>}</td>)}</tr>)}</tbody>
    </table>
    {!main.length && columns.length > 1 && <p className="std-blank">사전 항목은 그대로이고 원천만 바뀝니다.</p>}
    {!!same.length && <button type="button" className="text-button change-more" aria-expanded={open} onClick={() => setOpen(!open)}>
      <ChevronDown size={14}/>그대로인 항목 {same.length}개</button>}
    <Origins item={item}/>
  </div>;
}

/** 누가 왜 신청했고 어떻게 처리했는지 */
export function RequestMeta({item}: {item: Change}) {
  return <dl className="request-meta">
    <div><dt>신청</dt><dd>#{item.batch} {kinds[item.kind]}</dd></div>
    <div><dt>요청자</dt><dd>{item.author}{item.submitted && <small>{savedAt(item.submitted)}</small>}</dd></div>
    <div><dt>사유</dt><dd>{item.label || <span className="std-blank">적지 않음</span>}</dd></div>
    {item.reviewer && <div><dt>처리</dt><dd>{item.reviewer}{item.decided && <small>{savedAt(item.decided)}</small>}</dd></div>}
    {item.note && <div><dt>검토 의견</dt><dd>{item.note}</dd></div>}
    {item.fingerprint && <div><dt>사전 판</dt><dd><code>{item.fingerprint}</code></dd></div>}
  </dl>;
}

export function ReviewNote({opinion}: {opinion?: Opinion | string}) {
  if (!opinion) return null;
  if (typeof opinion === 'string') return <p className="std-error">{opinion}</p>;
  const match = opinion.comparison;
  return <div className={'gov-ai-note' + (opinion.attention ? ' is-warning' : '')}>
    <strong>AI 검토{opinion.attention && ' · 확인 필요'}</strong> {opinion.note}
    {match && <small>사전 대조 · {[match.name, match.abbr, match.domain, match.description].filter(Boolean).join(' · ')}</small>}
  </div>;
}
