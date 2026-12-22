import { Network } from 'lucide-react';
import { useState } from 'react';
import { sourcePathText } from './api';
import type { Impact } from './governance';

type Replacements = Record<number,string>;

export default function ImpactPreview({impact, selected, change, explore}: {
  explore:(line:number)=>void;
  impact:Impact; selected:Replacements; change:(next:Replacements)=>void;
}) {
  const [shown,setShown] = useState(20);
  const {terms,domains,choices} = impact;
  if (!terms.length && !domains.length) return null;
  return <section className="wide gov-impact">
    <h3>함께 변경되는 항목 · 용어 {terms.length}건 · 도메인 {domains.length}건</h3>
    {domains.map(({before,after}) => <div key={before.line}>{before.name} {before.domain} → {after.name} {after.domain}</div>)}
    {Object.entries(choices).map(([group,options]) => <div key={group}>
      {options.length ? <label>{group} 대체 규격 일괄 지정
        <select className="ui-select" value="" onChange={e => {
          const next = {...selected};
          terms.forEach(t => {if (t.group === group) next[t.before.line] = e.target.value;});
          change(next);
        }}><option value="">규격 선택 · 용어별 변경 가능</option>{options.map(v => <option key={v}>{v}</option>)}</select></label> :
        <p className="std-error">{group}을 대체할 규격이 없습니다. 같은 분류어의 도메인을 먼저 등록하세요.</p>}
    </div>)}
    <div className="gov-impact-list">
      {terms.slice(0,shown).map(({before,after,group}) => <div key={before.line}>
        <strong>{before.name}{before.name !== after.name && ' → ' + after.name}</strong>
        {impact.versions?.terms && <button className="rel-launch" onClick={() => explore(before.line)}><Network size={15}/>원천·근거 확인</button>}
        <small>{before.id} {before.sources?.map(sourcePathText).join(' · ')}</small>
        {(['abbr','english','words','domain'] as const).map(key => before[key] !== after[key] && (key !== 'domain' || !group) &&
          <span key={key}>{before[key] || '미지정'} → {after[key] || '비우기'}</span>)}
        {group && <label><span>{group} 대체 규격</span>
          <select className="ui-select" required value={selected[before.line] || ''} onChange={e => change({...selected,[before.line]:e.target.value})}>
            <option value="">규격 선택</option>{choices[group].map(v => <option key={v}>{v}</option>)}
          </select></label>}
      </div>)}
      {shown < terms.length && <button type="button" className="text-button" onClick={() => setShown(n => n+50)}>다음 항목 보기</button>}
    </div>
  </section>;
}
