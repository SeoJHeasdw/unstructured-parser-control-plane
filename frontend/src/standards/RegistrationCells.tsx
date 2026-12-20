import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { Check, Quote, X } from 'lucide-react';
import { originLabels } from './designs';
import type { SourceTarget } from './governance';
import type { Candidate, RegistrationField, WorkRow } from './register';
import { Description } from './TermColumns';

const labels = {standard:'AI 추천 용어',nonstandard:'비표준 용어',english:'영문명',abbr:'영문 약어',definition:'용어 설명'};
const limits = {standard:80,nonstandard:80,english:200,abbr:128,definition:4000};
const names = ['standard','nonstandard'] as const;
const details = ['english','abbr','definition'] as const;

type Controls = {
  row:WorkRow; blocked:boolean; editing:(active:boolean)=>void;
  save:(field:RegistrationField,value:string)=>Promise<void>;
};

function Cell({row,blocked,editing,save,field,value,style,source,hint,children}:Controls & {
  field:RegistrationField;value:string;style:string;source?:string;hint?:string;
  children:(begin:(initial:string)=>void)=>ReactNode;
}) {
  const td=useRef<HTMLTableCellElement>(null);
  const [input,setInput]=useState<{initial:string;value:string}>();
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState('');
  const label=row.line+'행 '+labels[field];
  const multiline=field==='definition';
  function begin(initial:string) {
    if(blocked || input)return;
    setError('');editing(true);setInput({initial,value:initial});
  }
  function close(direction=0) {
    const node=td.current!;
    const cells=Array.from(node.closest('table')!.querySelectorAll<HTMLElement>('td.term-editable'));
    const target=cells[cells.indexOf(node)+direction] ?? node;
    setInput(undefined);editing(false);
    requestAnimationFrame(()=>{if(!document.querySelector('[role=dialog]'))target.focus();});
  }
  async function commit(direction=0) {
    if(!input || saving)return;
    if(input.value.trim()===input.initial.trim()){close(direction);return;}
    if(field==='abbr' && input.value.trim() && !/^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/.test(input.value.trim().toUpperCase())) {
      setError('약어는 영문으로 시작하고 영문·숫자·밑줄로 입력하세요.');return;
    }
    setSaving(true);setError('');
    try {
      await save(field,input.value.trim());
      if(td.current)close(direction);
    } catch(e) {
      setError((e as Error).message);
      td.current?.querySelector('textarea')?.focus();
    } finally {setSaving(false);}
  }
  function keyboard(e:KeyboardEvent<HTMLTableCellElement>) {
    if(input || blocked || e.target!==e.currentTarget || e.nativeEvent.isComposing)return;
    if(e.key==='Enter' || e.key==='F2'){e.preventDefault();begin(value);return;}
    const directions=['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'];
    const index=directions.indexOf(e.key);
    if(index<0)return;
    const cell=e.currentTarget, tr=cell.parentElement as HTMLTableRowElement;
    const step=index%2 ? 1 : -1;
    const next=index<2 ? tr.cells[cell.cellIndex+step] : cell.closest('table')?.rows[tr.rowIndex+step]?.cells[cell.cellIndex];
    if(next?.tabIndex===0){e.preventDefault();next.focus();}
  }
  return <td ref={td} aria-label={label} data-origin={source} tabIndex={blocked && !input?undefined:0}
    className={style+' term-editable'+(input?' is-editing':'')} onKeyDown={keyboard}
    onDoubleClick={e=>{if(!(e.target as Element).closest('button'))begin(value);}}>
    {input ? <div className="term-inline">
      <textarea aria-label={label+' 편집'} rows={multiline?3:1} autoFocus readOnly={saving}
        maxLength={limits[field]} value={input.value} onFocus={e=>e.target.select()}
        onChange={e=>setInput({...input,value:multiline?e.target.value:e.target.value.replace(/[\r\n]+/g,' ')})}
        onKeyDown={e=>{
          e.stopPropagation();
          if(e.nativeEvent.isComposing || saving)return;
          if(e.key==='Escape'){e.preventDefault();close();}
          if(e.key==='Tab' || (e.key==='Enter' && !(multiline && e.shiftKey))) {
            e.preventDefault();void commit(e.key==='Tab'?(e.shiftKey?-1:1):0);
          }
        }}/>
      {hint && <small>{hint}</small>}
      {error && <small role="alert">{error}</small>}
      <div>
        <button className="plain-icon" disabled={saving} aria-label="셀 편집 취소" data-tip="취소 · Esc" onClick={()=>close()}><X size={15}/></button>
        <button className="plain-icon" disabled={saving} aria-label="셀 저장" data-tip="저장 · Enter" onClick={()=>commit()}><Check size={16}/></button>
      </div>
    </div> : children(begin)}
  </td>;
}

function Candidates({items,chosen,disabled,edit,pick,read}:{
  items:Candidate[];chosen?:Candidate;disabled:boolean;edit:(name:string)=>void;
  pick:(item:Candidate)=>void;read:(target:SourceTarget)=>void;
}) {
  const timer=useRef<number|undefined>(undefined);
  useEffect(()=>()=>window.clearTimeout(timer.current),[disabled,items]);
  return <div className="term-choices">{items.map(item=>{
    const on=chosen===item;
    return <div key={item.name} className={'term-choice'+(on?' is-on':'')+(item.origin==='nonstandard'?' is-inferred':'')}>
      <button type="button" aria-pressed={on} disabled={disabled} data-tip={[item.definition,item.reason,'클릭하여 적용 · 두 번 클릭하여 편집'].filter(Boolean).join('\n')}
        onClick={e=>{
          window.clearTimeout(timer.current);
          if(!e.detail)pick(item);
          else if(e.detail===1)timer.current=window.setTimeout(()=>pick(item),350);
        }}
        onDoubleClick={()=>{window.clearTimeout(timer.current);edit(item.name);}}
        onKeyDown={e=>{if(e.key==='Enter'||e.key==='F2'){e.preventDefault();edit(item.name);}}}>{item.name}</button>
      {item.target && <button type="button" className="button-quiet" aria-label={item.name+' 인용 원문'} data-tip={item.citation}
        onClick={()=>read(item.target!)}><Quote size={13}/></button>}
      {!!item.unknown.length && <small className="std-code is-warn" data-tip="단어 사전에 없는 말이라 약어를 계산하지 못했습니다">미등록 {item.unknown.join(', ')}</small>}
    </div>;
  })}</div>;
}

export function RegistrationCells({chosen,preview,stale,pick,read,...controls}:Controls & {
  chosen?:Candidate;preview?:Candidate;stale:boolean;pick:(item:Candidate)=>void;read:(target:SourceTarget)=>void;
}) {
  const {row,blocked}=controls;
  const shown=preview ?? row;
  const manual=row.origins?.name==='manual' || (!row.origins?.name && row.basis==='직접 수정');
  return <>
    {names.map(kind=>{
      const items=row.proposal?.[kind] ?? [];
      const custom=manual && row.name && (row.manual_column ?? 'standard')===kind;
      const value=custom ? row.name : (chosen?.origin===kind?chosen.name:items[0]?.name) ?? row.name;
      return <Cell key={kind} {...controls} field={kind} style={'term-col is-'+kind} value={value}
        hint="이름을 바꾸면 직접 입력으로 저장하고 기존 인용을 해제합니다.">
        {begin=><>
          {custom && <div className="term-custom"><b>{row.name}</b><small>직접 입력</small></div>}
          {items.length ? <Candidates items={items} chosen={chosen} disabled={blocked || stale} edit={begin} pick={pick} read={read}/> :
            !custom && <span className="std-blank">{!row.proposal?'추천 전':row.proposal.errors[kind] || (kind==='standard'?'근거 있는 후보 없음':'후보 없음')}</span>}
        </>}
      </Cell>;
    })}
    {details.map(field=>{
      const estimate=field!=='definition' && preview?.draft_fields?.[field];
      const value=shown[field] || estimate || '';
      const source=estimate?'ai':shown.origins?.[field] ?? (preview && field==='definition'?'ai':undefined);
      const inferred=source==='ai' && (field!=='definition' || preview?.origin==='nonstandard' || (!preview && row.basis==='AI 비표준 추천'));
      const label=source && (inferred?'AI 추정':originLabels[source]);
      return <Cell key={field} {...controls} field={field} value={value} source={value?source:undefined}
        style={'term-detail '+(field==='definition'?'std-desc':'term-'+field)}
        hint={preview?'수정한 값과 ‘'+preview.name+'’ 후보를 함께 적용합니다.':undefined}>
        {()=> <>
          {!value ? field==='abbr' && shown.name ? <span className="std-code is-warn">약어 확인 필요</span> : '—' :
            field==='definition'?<Description text={value}/>:field==='abbr'?<code>{value}</code>:value}
          {value && label && <small className="term-provenance">{label}</small>}
        </>}
      </Cell>;
    })}
  </>;
}
