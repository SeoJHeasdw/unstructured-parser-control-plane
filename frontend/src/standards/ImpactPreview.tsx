import { Network } from 'lucide-react';
import { useState } from 'react';
import { sourcePathText } from './api';
import { labels } from './EntryEditor';
import type { Impact } from './governance';

type Replacements = Record<number,string>;

/** 승인하면 함께 바뀌는 용어와 도메인. 대체 규격이 필요한 용어는 여기서 고른다. */
export default function ImpactPreview({impact, selected, change, explore}: {
  explore?:(line:number)=>void;
  impact:Impact; selected:Replacements; change:(next:Replacements)=>void;
}) {
  const [shown,setShown] = useState(20);
  const {terms,domains,choices,cautions} = impact;
  if (!terms.length && !domains.length) return null;
  const grouped = terms.some(row => row.group);
  return <section className="review-impact">
    <header><h3>함께 바뀌는 항목</h3><span>용어 {terms.length.toLocaleString()}건{!!domains.length && ', 도메인 '+domains.length.toLocaleString()+'건'}</span></header>
    {!!cautions?.length && <ul className="change-notes" aria-label="함께 바뀌는 항목의 확인 사항">{cautions.map(text => <li key={text}>{text}</li>)}</ul>}
    {domains.map(({before,after}) => <p key={before.line}>{before.name} {before.domain} → {after.name} {after.domain}</p>)}
    {Object.entries(choices).map(([group,options]) => options.length ? <label className="impact-all" key={group}><span>{group} 대체 규격 일괄 지정</span>
      <select className="ui-select" value="" onChange={e => {
        const next = {...selected};
        terms.forEach(t => {if (t.group === group) next[t.before.line] = e.target.value;});
        change(next);
      }}><option value="">규격 선택 · 용어별 변경 가능</option>{options.map(v => <option key={v}>{v}</option>)}</select></label> :
      <p className="std-error" key={group}>{group}을 대체할 규격이 없습니다. 같은 분류어의 도메인을 먼저 등록하세요.</p>)}
    {!!terms.length && <table>
      <thead><tr><th>용어</th><th>지금</th><th>반영 후</th>{grouped && <th>대체 규격</th>}<th aria-label="관계"/></tr></thead>
      <tbody>{terms.slice(0,shown).map(({before,after,group}) => {
        const keys = (['name','abbr','english','words','domain'] as const).filter(key => before[key] !== after[key] && (key !== 'domain' || !group));
        const origins = before.sources?.map(sourcePathText) ?? [];
        const cell = (entry: typeof before) => keys.map(key => <span key={key}>{keys.length > 1 && <small>{labels[key]}</small>}{entry[key] || '비어 있음'}</span>);
        return <tr key={before.line}>
          <th scope="row">{before.name}<small data-tip={origins.length > 1 ? origins.join('\n') : undefined}>{before.id} {origins[0]}{origins.length > 1 && ' 외 '+(origins.length-1)+'개'}</small></th>
          <td className="is-old">{cell(before)}</td><td className="is-new">{cell(after)}</td>
          {grouped && <td>{group && <select className="ui-select" required aria-label={before.name+' '+group+' 대체 규격'} value={selected[before.line] || ''}
            onChange={e => change({...selected,[before.line]:e.target.value})}>
            <option value="">규격 선택</option>{choices[group].map(v => <option key={v}>{v}</option>)}</select>}</td>}
          <td>{explore && impact.versions?.terms && <button className="button-quiet" aria-label={before.name+' 원천·근거 확인'} data-tip="원천·근거 확인" onClick={() => explore(before.line)}><Network size={15}/></button>}</td>
        </tr>;
      })}</tbody>
    </table>}
    {shown < terms.length && <button type="button" className="text-button" onClick={() => setShown(n => n+50)}>용어 {Math.min(50, terms.length-shown)}건 더 보기</button>}
  </section>;
}
