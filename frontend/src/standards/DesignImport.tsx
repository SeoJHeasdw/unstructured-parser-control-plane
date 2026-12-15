import { useEffect, useState } from 'react';
import { ChevronRight, FileSpreadsheet } from 'lucide-react';
import { Segmented } from '../ui';
import { PasteBox, previewRows } from './shared';
import type { ShapeChoice } from './shared';
import type { Shape } from './api';
import { toTsv } from './api';
import type { Source } from './governance';
import { create, shape } from './designs';
import type { Page } from './designs';
import { Transfer } from './Transfer';

export default function DesignImport({sources,domains,done,cancel}:{
  sources:Source[]; domains:string[]; done:(page:Page,samples:Record<number,string>)=>void; cancel?:()=>void;
}) {
  const [input,setInput]=useState<'columns'|'samples'>('columns');
  const [system,setSystem]=useState(''), [table,setTable]=useState('');
  const [text,setText]=useState(''), [label,setLabel]=useState('');
  const [domain,setDomain]=useState<string>();
  const [source,setSource]=useState<number>();
  const [layout,setLayout]=useState<Shape>();
  const [choice,setChoice]=useState<ShapeChoice>();
  const [busy,setBusy]=useState(false), [error,setError]=useState('');
  const samples = input==='samples';
  const example=samples
    ? [['ORDER_ID','CUST_NO','ORD_AMT','ORD_DT'],['A001','C013','24000','2026-01-15'],['A002','C028','35000','2026-01-16'],['A003','C032','18000','2026-01-16']]
    : [['시스템','테이블','컬럼명','자료형','설명'],['SHOP','ORDERS','CUST_NO','VARCHAR(12)','고객 번호'],['SHOP','ORDERS','ORD_AMT','DECIMAL','주문 금액'],['SHOP','ORDERS','ORD_DT','DATE','주문 일자']];
  const area = domain ?? (domains.length===1 ? domains[0] : '');
  useEffect(()=>{
    if (!text.trim() || samples) return;
    let live=true;
    const timer=window.setTimeout(()=>{
      shape({text:toTsv(previewRows(text,12)),...choice}).then(data=>{if(live) setLayout(data);},e=>{if(live)setError(e.message);});
    },180);
    return ()=>{live=false;window.clearTimeout(timer);};
  },[text,choice,samples]);
  async function start() {
    setBusy(true);setError('');
    try {
      const data=await create({text,area,samples,system,table,source,label:label.trim() || table || '붙여넣은 원천', ...(!samples && choice)});
      done(data,data.samples);
    } catch(e) {setError((e as Error).message);}
    finally { setBusy(false); }
  }
  return <section className="panel gov-panel design-import">
    <div className="gov-bar"><FileSpreadsheet size={19}/><h2>원천 컬럼 불러오기</h2><span className="std-spacer"/>
      <Segmented value={input} label="입력 형식" options={[{id:'columns',label:'컬럼 목록'},{id:'samples',label:'조회 결과 행'}]}
        onChange={v=>{if(!busy)setInput(v);}}/></div>
    <div className="design-setup">
      <label>업무 영역<select value={area} disabled={busy} onChange={e=>{setDomain(e.target.value);setSource(undefined);}}>
        <option value="">사전만 사용</option>{domains.map(d=><option key={d}>{d}</option>)}</select></label>
      <label>원천 시스템<input disabled={busy} maxLength={200} placeholder="빈 시스템 칸에 적용" value={system} onChange={e=>setSystem(e.target.value)}/></label>
      <label>테이블명<input disabled={busy} maxLength={200} placeholder="빈 테이블 칸에 적용" value={table} onChange={e=>setTable(e.target.value)}/></label>
    </div>
    <p className="gov-intro">{samples ? '첫 행을 컬럼명으로 읽고 처음 100행에서 컬럼별 표본을 최대 5개 추립니다.' :
      '컬럼명 한 열부터 시작할 수 있습니다. 시스템, 테이블, 설명이 있으면 함께 넣어 주세요.'}</p>
    <PasteBox label="원천 목록" value={text} onChange={value=>{setText(value);setChoice(undefined);setLayout(undefined);setError('');}}
      onOrigin={(title,id)=>{setLabel(title.slice(0,300));setSource(id);}}
      placeholder={example.map(row=>row.join('\t')).join('\n')}
      example={<figure className="design-format">
        <figcaption>{samples?'조회 결과 행':'컬럼 목록'} · 입력 형식 예시</figcaption>
        <table><thead><tr>{example[0].map(key=><th key={key}>{key}</th>)}</tr></thead>
          <tbody>{example.slice(1).map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody></table>
      </figure>}
      materials={sources.filter(s=>s.domain===area && ['xlsx','xlsm','csv','tsv'].includes(s.format))} start="file"
      shape={samples ? undefined : layout} onShape={v=>{setChoice(v);setError('');}} disabled={busy}/>
    {text && <div className="design-setup">
      <label>공유 작업표 이름<input placeholder="파일명 또는 업무명" value={label} disabled={busy} maxLength={300} onChange={e=>setLabel(e.target.value)}/></label>
      {area && <label>근거로 쓸 자료<select disabled={busy} value={source ?? ''} onChange={e=>setSource(Number(e.target.value)||undefined)}>
        <option value="">영역 전체에서 검색</option>
        {sources.filter(s=>s.domain===area).map(s=><option key={s.id} value={s.id}>{s.title} · 연결 {s.links}개</option>)}</select></label>}
    </div>}
    {busy && <Transfer value={{stage:'사전 대조 및 작업표 저장 중'}}/>}
    {error && <p role="alert" className="std-error">{error}</p>}
    <div className="gov-bar design-create">
      <span>이름을 찾으면 팀에 작업표가 공유됩니다. 원본 파일과 표본 값은 작업표에 저장하지 않습니다.</span><span className="std-spacer"/>
      {cancel && <button className="button-quiet" disabled={busy} onClick={cancel}>취소</button>}
      <button className="button-primary" disabled={!text.trim() || busy} onClick={start}>사전으로 이름 찾기<ChevronRight size={15}/></button>
    </div>
  </section>;
}
