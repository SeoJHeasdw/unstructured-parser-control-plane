import { useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { Check, Quote } from 'lucide-react';
import CellEditor, { measure } from './CellEditor';
import type { CellBox } from './CellEditor';
import { originLabels } from './designs';
import type { SourceTarget } from './governance';
import type { Candidate, RegistrationField, WorkRow } from './register';
import { Description } from './TermColumns';
import type { RowRun } from './useRegistrationAgent';

const labels = {name:'신청 용어',standard:'AI 추천 용어',nonstandard:'비표준 용어',english:'영문명',abbr:'영문 약어',definition:'용어 설명'};
const limits = {name:80,standard:80,nonstandard:80,english:200,abbr:128,definition:4000};
const names = ['standard','nonstandard'] as const;
const details = ['english','abbr','definition'] as const;

type Controls = {
  row:WorkRow; blocked:boolean; editing:(active:boolean)=>void;
  save:(field:RegistrationField,value:string)=>Promise<void>;
};

function Cell({row,blocked,editing,save,field,value,style,hint,children}:Controls & {
  field:RegistrationField;value:string;style:string;hint?:string;
  children:(begin:(initial:string)=>void)=>ReactNode;
}) {
  const td=useRef<HTMLTableCellElement>(null);
  const [input,setInput]=useState<{initial:string;value:string;box?:CellBox}>();
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState('');
  const label=row.line+'행 '+labels[field];
  const multiline=field==='definition';
  function begin(initial:string) {
    if(blocked || input)return;
    setError('');editing(true);setInput({initial,value:initial,box:measure(td.current)});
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
  return <td ref={td} aria-label={label} style={input?.box} tabIndex={blocked && !input?undefined:0}
    className={style+' term-editable'+(input?' is-editing':'')} onKeyDown={keyboard}
    onDoubleClick={e=>{if(!(e.target as Element).closest('button'))begin(value);}}>
    {input ? <CellEditor label={label+' 편집'} multiline={multiline} maxLength={limits[field]} busy={saving} hint={hint} error={error}
      value={input.value} change={next=>setInput({...input,value:next})} save={()=>commit()} cancel={()=>close()}
      onKeyDown={e=>{
        e.stopPropagation();
        if(e.nativeEvent.isComposing || saving)return;
        if(e.key==='Escape'){e.preventDefault();close();}
        if(e.key==='Tab' || (e.key==='Enter' && !(multiline && e.shiftKey))) {
          e.preventDefault();void commit(e.key==='Tab'?(e.shiftKey?-1:1):0);
        }
      }}/> : children(begin)}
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
    const from=item.origin==='dictionary'?(item.basis==='단어 조합'?'words':'term'):item.origin==='standard'?'cited':'ai';
    return <div key={item.origin+item.name} className={'term-choice'+(on?' is-on':'')+(item.origin==='nonstandard'?' is-inferred':'')} data-origin={from}>
      <span className="term-chip">
        <button type="button" aria-pressed={on} disabled={disabled} data-tip={[item.definition,item.reason,'클릭하여 적용 · 두 번 클릭하여 편집'].filter(Boolean).join('\n')}
          onClick={e=>{
            window.clearTimeout(timer.current);
            if(!e.detail)pick(item);
            else if(e.detail===1)timer.current=window.setTimeout(()=>pick(item),350);
          }}
          onDoubleClick={()=>{window.clearTimeout(timer.current);edit(item.name);}}
          onKeyDown={e=>{if(e.key==='Enter'||e.key==='F2'){e.preventDefault();edit(item.name);}}}>{on && <Check size={13} aria-hidden="true"/>}{item.name}</button>
        {item.target && <button type="button" className="term-quote" aria-label={item.name+' 인용 원문'} data-tip={item.citation}
          onClick={()=>read(item.target!)}><Quote size={12}/></button>}
      </span>
      {item.origin==='dictionary' && <small className="term-dictionary">{item.basis}</small>}
      {!!item.unknown.length && <small className="term-unknown" data-tip="단어 사전에 없는 말이라 약어를 계산하지 못했습니다">미등록 {item.unknown.join(', ')}</small>}
    </div>;
  })}</div>;
}

/** 도우미가 이 행을 쓰는 동안 보일 자리. 이름은 인용·사전 검사 전이라 누를 수 없다. */
function Writing({run,kind}:{run:RowRun;kind:'standard'|'nonstandard'}) {
  const drafts=[...new Set(run.drafts.filter(d=>d.kind===kind).map(d=>d.name))];
  return <div className="term-writing" aria-label={drafts.length?'작성 중인 후보':undefined}>
    {drafts.map(name=><span key={name} className="agent-ghost">{name}</span>)}{!drafts.length && <i aria-hidden="true"/>}</div>;
}

export function RegistrationCells({chosen,stale,pick,read,run,...controls}:Controls & {
  run?:RowRun;chosen?:Candidate;stale:boolean;pick:(item:Candidate)=>void;read:(target:SourceTarget)=>void;
}) {
  const {row,blocked}=controls;
  const standard=useMemo(()=>[...(row.proposal?.standard ?? []),...(row.proposal?.dictionary ?? [])],[row.proposal]);
  return <>
    {names.map(kind=>{
      const items=kind==='standard'?standard: row.proposal?.nonstandard ?? [];
      const value=(chosen?.origin===kind?chosen.name:items[0]?.name) ?? row.name;
      return <Cell key={kind} {...controls} field={kind} style={'term-col is-'+kind} value={value}
        hint="이름을 바꾸면 신청 용어에 저장하고 기존 인용을 해제합니다.">
        {begin=>run?.state==='active' ? <Writing run={run} kind={kind}/> : items.length ? <Candidates items={items} chosen={chosen} disabled={blocked || stale} edit={begin} pick={pick} read={read}/> :
          <span className="std-blank">{!row.proposal?'추천 전':row.proposal.errors[kind] || (kind==='standard'?'인용·사전 일치 없음':'후보 없음')}</span>}
      </Cell>;
    })}
    <Cell {...controls} field="name" style="term-final" value={row.name}
      hint="입력한 이름을 기준으로 영문명과 약어를 계산합니다.">
      {()=>row.name ? <><b>{row.name}</b><small className="term-provenance" data-origin={row.origins?.name}>{row.basis || '저장값'}</small></> :
        <span className="std-blank">{blocked?'—':'선택 또는 직접 입력'}</span>}
    </Cell>
    {details.map(field=>{
      const value=row[field] || '';
      const source=row.origins?.[field];
      const inferred=source==='ai' && (field!=='definition' || row.basis==='AI 비표준 추천');
      const label=source && (inferred?'AI 추정':originLabels[source]);
      return <Cell key={field} {...controls} field={field} value={value}
        style={'term-detail '+(field==='definition'?'std-desc':'term-'+field)}>
        {()=> <>
          {!value ? field==='abbr' && row.name ? <span className="std-code is-warn">약어 확인 필요</span> : '—' :
            field==='definition'?<Description text={value}/>:field==='abbr'?<code>{value}</code>:value}
          {value && label && <small className="term-provenance" data-origin={source}>{label}</small>}
        </>}
      </Cell>;
    })}
  </>;
}
