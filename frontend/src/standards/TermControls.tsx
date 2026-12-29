import { useEffect, useId, useState } from 'react';
import { Plus, X } from 'lucide-react';
import { send, sourcePathText } from './api';
import type { Entry, Origin } from './api';

type Composition = {name:string; words:string; abbr:string; english:string; unknown:string[]; classifier:boolean; domains:string[]};
type Values = Record<string,string>;

export function CompositionFields({values, change}: {values: Values; change:(next:Values)=>void}) {
  const [result,setResult] = useState<Composition>();
  const [error,setError] = useState('');
  const id = useId();
  const { name, words } = values;
  useEffect(() => {
    let live = true;
    setResult(undefined); setError('');
    if (!name.trim() && !words.trim()) return;
    const timer = setTimeout(() => {
      send<Composition>('/api/standards/dictionary/compose?' + new URLSearchParams({name,words})).then(next => {
        if (live) setResult(next);
      }, e => {if (live) setError(e.message);});
    }, 220);
    return () => {live = false; clearTimeout(timer);};
  }, [name,words]);
  return <div className="wide gov-composition">
    <label>단어 조합<input value={values.words} placeholder="고객 + 번호" maxLength={600}
      onChange={e => change({...values,words:e.target.value})}/></label>
    <label>도메인<input value={values.domain} list={id} placeholder="예) 번호 V10 · 분류어와 규격" onChange={e => change({...values,domain:e.target.value})}/></label>
    <datalist id={id}>{result?.domains?.map(d => <option key={d} value={d}/>)}</datalist>
    <div className="wide gov-derive">
      {error && <p role="alert" className="std-error">{error}</p>}
      {result?.words ? <>
        <div className="gov-bar"><b>{result.words.split('+').join(' + ')}</b>
          <code>{result.abbr || '약어 미완성'}</code><span>{result.english}</span>
          <button type="button" className="text-button" onClick={() => change({...values,words:result.words,
            name:result.name,abbr:result.abbr || values.abbr,english:result.english || values.english})}>조합 결과 넣기</button>
        </div>
        {!!result.unknown.length && <p>미등록 단어 · {result.unknown.join(', ')}</p>}
        {!result.classifier && <p>마지막 단어가 분류어로 등록됐는지 확인하세요.</p>}
        {!!result.domains.length && <div className="gov-bar"><span>사용 가능한 규격</span>{result.domains.map(d =>
          <button type="button" className={'std-chip' + (values.domain === d ? ' is-on' : '')} key={d}
            aria-pressed={values.domain === d} onClick={() => change({...values,domain:d})}>{d}</button>)}</div>}
      </> : !error && <p>용어명을 입력하거나 단어를 +로 이어 쓰면 승인된 사전에서 약어와 규격을 찾습니다.</p>}
    </div>
  </div>;
}

const ORIGIN_FIELDS = [
  {key:'system',label:'시스템',example:'SHOP',required:false}, {key:'schema',label:'스키마',example:'(없으면 비움)',required:false},
  {key:'table',label:'테이블',example:'ORDERS',required:true}, {key:'column',label:'컬럼',example:'CUSTOMER_NO',required:true}] as const;

/** 스키마는 비면 칸을 없앤다. 스키마 없이 승인한 원천과 같은 모양이어야 바뀐 것으로 보이지 않는다. */
function withOrigin(row:Origin, key:keyof Origin, value:string): Origin {
  const {schema, ...rest} = {...row,[key]:value};
  return schema ? {...rest,schema} : rest;
}

export function OriginFields({rows, change}: {rows:Origin[];change:(items:Origin[])=>void}) {
  return <section className="wide gov-origins">
    <div className="gov-bar"><strong>원천 매핑</strong><span>한 용어에는 원천 컬럼을 하나만 연결할 수 있습니다. 같은 이름의 테이블이 여러 스키마에 있으면 스키마도 적습니다.</span>
      {!rows.length && <button className="text-button" onClick={() => change([...rows,{system:'',table:'',column:''}])}><Plus size={14}/>원천 추가</button>}</div>
    {rows.map((row,i) => <div className="gov-origin" key={i}>
      {ORIGIN_FIELDS.map(({key,label,example,required}) => {
        const needed = required && !!sourcePathText(row).trim(), value = row[key] ?? '';
        return <label key={key}><span>{label}{needed && <em className="gov-required"> *</em>}</span>
          <input required={needed} aria-invalid={needed && !value.trim()} aria-label={label + ' ' + (i+1)} value={value} placeholder={example}
            onChange={e => change(rows.map((item,n) => i === n ? withOrigin(item,key,e.target.value) : item))}/></label>;})}
      <button type="button" className="button-quiet" aria-label={'원천 ' + (i+1) + ' 제거'} onClick={() => change(rows.filter((_,n) => i !== n))}><X size={15}/></button>
    </div>)}
    {rows.some(row => !row.system && row.table && row.column) && <span className="std-code is-warn">시스템이 비어 있어 확인 대상으로 표시됩니다</span>}
  </section>;
}

export function TermDetails({entry}: {entry:Entry}) {
  return <div className="gov-term-detail">
    <section>
      <h3>원천 매핑 <small>{entry.sources?.length || 0}건</small></h3>
      {entry.sources?.length ? <table className="std-table"><thead><tr><th>시스템</th>{entry.sources.some(row => row.schema) && <th>스키마</th>}<th>테이블</th><th>컬럼</th></tr></thead>
        <tbody>{entry.sources.map(row => <tr key={sourcePathText(row)}>
          <td>{row.system || <span className="std-code is-warn">확인 필요</span>}</td>
          {entry.sources!.some(item => item.schema) && <td>{row.schema ? <code>{row.schema}</code> : <span className="std-blank">—</span>}</td>}<td><code>{row.table}</code></td><td><code>{row.column}</code></td>
        </tr>)}</tbody></table> : <p>연결된 원천이 없습니다.</p>}
      <h3>용어 설명</h3><p>{entry.description || '설명 없음'}</p>
    </section>
    <section>
      <h3>단어 조합</h3>
      {entry.parts?.length ? entry.parts.map((part,i) => <div className="gov-part" key={i}>
        <b>{part.name}</b><code>{part.abbr || '—'}</code>
        {part.id && <small data-tip="승인된 단어 ID입니다.">{part.id}</small>}
        {part.classifier === 'Y' && <span className="std-code is-info">분류어</span>}
        <span>{part.description || part.english || (part.line ? '' : '단어 확인 필요')}</span>
      </div>) : <p>{entry.words || '조합 미지정'}</p>}
      <h3>도메인</h3><p>{entry.standard ? '분류어 ' + entry.standard.name + ' · 표준도메인 ' + entry.standard.domain : entry.domain || '미지정'}</p>
      {entry.checks?.map(text => <span className="std-code is-warn" key={text}>{text}</span>)}
    </section>
  </div>;
}
