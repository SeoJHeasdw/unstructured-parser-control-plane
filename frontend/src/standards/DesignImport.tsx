import { useEffect, useRef, useState } from 'react';
import { ChevronRight, Download } from 'lucide-react';
import { Segmented } from '../ui';
import { PasteBox, previewRows } from './shared';
import type { ShapeChoice } from './shared';
import type { Shape } from './api';
import { rememberedName, rememberName, toTsv } from './api';
import type { Source } from './governance';
import { addRows, removeListed, shape, template } from './designs';
import type { Added, Listed, RowsInput } from './designs';
import { Transfer } from './Transfer';

const TEMPLATE = {add:['원천 시스템','원천 테이블','원천 컬럼','자료형','기존 한글명','기존 설명'], remove:['원천 시스템','원천 테이블','원천 컬럼']};

/** 원천 마스터에 원천 컬럼 행을 더하거나(add), Excel로 받은 목록의 행을 지운다(remove, DEL_YN=Y). 행은 시스템·테이블·컬럼으로 알아본다. */
export default function DesignImport({design,mode='add',sources,domains,done,cancel}:{
  design:number; mode?:'add'|'remove'; sources:Source[]; domains:string[];
  done:(message:string,samples?:Record<number,string>)=>void; cancel?:()=>void;
}) {
  const [input,setInput]=useState<'columns'|'samples'>('columns');
  const [system,setSystem]=useState(''), [table,setTable]=useState('');
  const [text,setText]=useState('');
  const [domain,setDomain]=useState<string>();
  const [layout,setLayout]=useState<Shape>();
  const [choice,setChoice]=useState<ShapeChoice>();
  const [count,setCount]=useState<{added?:Added; listed?:Listed}>();
  const [by,setBy]=useState(rememberedName);
  const [busy,setBusy]=useState(false), [error,setError]=useState('');
  const ticket=useRef(0);
  const [previewRevision, setPreviewRevision]=useState(0);
  const removing = mode==='remove';
  const samples = input==='samples' && !removing;
  const example=samples
    ? [['ORDER_ID','CUST_NO','ORD_AMT','ORD_DT'],['A001','C013','24000','2026-01-15'],['A002','C028','35000','2026-01-16'],['A003','C032','18000','2026-01-16']]
    : removing ? [TEMPLATE.remove,['SHOP','ORDERS','CUST_NO'],['SHOP','ORDERS','OLD_FLAG']]
    : [TEMPLATE.add,['SHOP','ORDERS','CUST_NO','VARCHAR(12)','고객 번호','주문한 고객'],['SHOP','ORDERS','ORD_AMT','DECIMAL(12,2)','주문 금액',''],['SHOP','ORDERS','ORD_DT','DATE','주문 일자','']];
  const area = domain ?? (domains.length===1 ? domains[0] : '');
  const request: RowsInput = {text,area,samples,system,table,...(!samples && choice)};
  useEffect(()=>{
    if (!text.trim() || samples) return;
    let live=true;
    const timer=window.setTimeout(()=>{
      shape({text:toTsv(previewRows(text,12)),...choice}).then(data=>{if(live) setLayout(data);},e=>{if(live)setError(e.message);});
    },180);
    return ()=>{live=false;window.clearTimeout(timer);};
  },[text,choice,samples]);
  useEffect(()=>{
    setCount(undefined);
    if (!text.trim()) return;
    const mine=++ticket.current;
    const timer=window.setTimeout(()=>{
      (removing ? removeListed(design,request,false,'').then(listed=>({listed})) : addRows(design,request,false).then(added=>({added})))
        .then(result=>{if(mine===ticket.current){setCount(result);setError('');}},e=>{if(mine===ticket.current)setError((e as Error).message);});
    },300);
    return ()=>{ticket.current++;window.clearTimeout(timer);};
  },[design,removing,text,choice,samples,system,table,area,previewRevision]);
  async function start() {
    setBusy(true);setError('');
    try {
      if (removing) {
        const result=await removeListed(design,request,true,by.trim(),count?.listed?.preview);
        rememberName(by);
        done(result.found.toLocaleString()+'행을 삭제(DEL_YN=Y)했습니다. 관리자가 복원할 수 있습니다.');
      } else {
        const result=await addRows(design,request,true);
        done(result.added.toLocaleString()+'행을 더했습니다'+(result.filled ? ' · 용어 사전에서 온 '+result.filled.toLocaleString()+'행의 빈 칸을 채움' : '')+(result.same ? ' · 이미 있는 '+result.same.toLocaleString()+'행은 그대로 둠' : '')+'.',result.samples);
      }
    } catch(e) {
      setError((e as Error).message);
      if (removing) setCount(undefined);
    }
    finally { setBusy(false); }
  }
  const ready = removing ? !!count?.listed?.found && !!by.trim() : !!count?.added && count.added.added+(count.added.filled ?? 0)>0;
  return <div className="design-import">
    <div className="gov-bar design-import-bar">
      <a className="button-secondary" href={template(mode)} download><Download size={15}/>{removing ? '삭제' : '추가'} 양식 내려받기</a>
      <span className="design-columns">고정 열 · {TEMPLATE[mode].join(' · ')}</span><span className="std-spacer"/>
      {!removing && <Segmented value={input} label="입력 형식" options={[{id:'columns',label:'컬럼 목록'},{id:'samples',label:'조회 결과 행'}]}
        onChange={v=>{if(!busy)setInput(v);}}/>}</div>
    <div className="design-setup">
      {!removing && <label>업무 영역<select className="ui-select" value={area} disabled={busy} onChange={e=>setDomain(e.target.value)}>
        <option value="">지정 안 함</option>{domains.map(d=><option key={d}>{d}</option>)}</select></label>}
      <label>원천 시스템<input disabled={busy} maxLength={200} placeholder="빈 시스템 칸에 적용" value={system} onChange={e=>setSystem(e.target.value)}/></label>
      <label>테이블명<input disabled={busy} maxLength={200} placeholder="빈 테이블 칸에 적용" value={table} onChange={e=>setTable(e.target.value)}/></label>
      {removing && <label>요청자<input disabled={busy} maxLength={40} value={by} onChange={e=>setBy(e.target.value)}/></label>}
    </div>
    <p className="gov-intro">{removing ? '지울 원천의 시스템·테이블·컬럼이 담긴 Excel을 올리세요. 같은 원천을 찾아 DEL_YN=Y로 남기고, 관리자가 복원할 수 있습니다. 몇 행이면 목록에서 체크해 ‘선택 행 삭제’로 바로 지웁니다. 신청이나 승인은 필요 없습니다.' :
      samples ? '첫 행을 컬럼명으로 읽고 처음 100행에서 컬럼별 표본을 최대 5개 추립니다.' :
      '양식에 채워 올리거나 붙여 넣으세요. 내려받은 원천 마스터 Excel을 고쳐 올려도 됩니다. 시스템·테이블·컬럼이 같은 행은 이미 있는 원천으로 보고 더하지 않습니다. 동기화로 용어 사전에서 온 행은 빈 자료형·기존 한글명·기존 설명만 채웁니다. 용어·약어·도메인은 사전으로 채웁니다.'}</p>
    <PasteBox label={removing ? '삭제할 원천 목록' : '원천 목록'} value={text} onChange={value=>{setText(value);setChoice(undefined);setLayout(undefined);setError('');}}
      placeholder={example.map(row=>row.join('\t')).join('\n')}
      example={<figure className="design-format">
        <figcaption>{samples?'조회 결과 행':'컬럼 목록'} · 입력 형식 예시</figcaption>
        <table><thead><tr>{example[0].map(key=><th key={key}>{key}</th>)}</tr></thead>
          <tbody>{example.slice(1).map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody></table>
      </figure>}
      materials={sources.filter(s=>(!area || s.domain===area) && ['xlsx','xlsm','csv','tsv'].includes(s.format))} start="file"
      shape={samples ? undefined : layout} onShape={v=>{setChoice(v);setError('');}} disabled={busy}/>
    {count?.added && <p className="std-note design-count" role="status">새 원천 <b>{count.added.added.toLocaleString()}</b>행 · 이미 있음 {count.added.same.toLocaleString()}행
      {!!count.added.filled && <> · 용어 사전에서 온 행의 빈 칸 채움 {count.added.filled.toLocaleString()}행</>}
      {!!count.added.deleted && <> · 삭제된 원천 {count.added.deleted.toLocaleString()}행(관리자 복원 대상, 더하지 않음)</>}
      {!!count.added.invalid_count && <> · 테이블·컬럼이 빈 {count.added.invalid_count.toLocaleString()}행 제외</>}</p>}
    {count?.listed && <p className="std-note design-count" role="status">찾은 원천 <b>{count.listed.found.toLocaleString()}</b>행
      {!!count.listed.pending && <> · 승인 대기 {count.listed.pending.toLocaleString()}행(지우지 않음)</>}
      {!!count.listed.missing && <> · 목록에 없음 {count.listed.missing.toLocaleString()}행</>}</p>}
    <Transfer title={removing ? '원천 행 삭제 중' : '원천 행 더하는 중'} value={busy ? {stage:removing ? 'DEL_YN 표시 중' : '사전 대조 및 저장 중'} : undefined}/>
    {error && <p role="alert" className="std-error">{error}
      {removing && !!text.trim() && <button className="text-button" disabled={busy}
        onClick={()=>{setError('');setPreviewRevision(n=>n+1);}}>미리보기 다시 확인</button>}</p>}
    <div className="gov-bar design-create">
      <span>{removing ? '삭제한 행은 목록에서 빠지고 ‘삭제’ 상태로 따로 볼 수 있습니다.' : '원본 파일과 표본 값은 저장하지 않습니다.'}</span><span className="std-spacer"/>
      {cancel && <button className="button-quiet" disabled={busy} onClick={cancel}>취소</button>}
      <button className={'button-primary'+(removing ? ' gov-danger' : '')} disabled={!ready || busy} onClick={start}>
        {removing ? (count?.listed?.found ?? 0).toLocaleString()+'행 삭제' : ((count?.added?.added ?? 0)+(count?.added?.filled ?? 0)).toLocaleString()+'행 '+(count?.added?.filled ? '반영' : '더하기')}<ChevronRight size={15}/></button>
    </div>
  </div>;
}
