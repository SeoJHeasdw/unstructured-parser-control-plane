import { useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { Check, Pencil, Quote, TriangleAlert } from 'lucide-react';
import CellEditor, { measure } from './CellEditor';
import type { CellBox } from './CellEditor';
import type { SourceTarget } from './governance';
import type { Candidate, Proposal, RegistrationField, WorkRow } from './register';
import { TermName, WordRequests } from './TermPieces';
import { existing } from './useRegistrationAgent';
import type { RowRun } from './useRegistrationAgent';

/** 승인된 용어는 표준 용어 추천에, 단어를 조합하거나 새로 지은 이름은 비표준 용어 추천에 둔다. */
export function recommendations(proposal?:Proposal|null) {
  const {standard=[],nonstandard=[],dictionary=[]}=proposal ?? {};
  const named=new Set(nonstandard.map(item=>item.name.replace(/\s/g,'')));
  return {standard:[...standard,...dictionary.filter(existing)],
    nonstandard:[...dictionary.filter(item=>!existing(item) && !named.has(item.name.replace(/\s/g,''))),...nonstandard]};
}

const labels = {standard:'표준 용어 추천',nonstandard:'비표준 용어 추천',name:'확정 용어'};
const names = ['standard','nonstandard'] as const;

type Controls = {
  row:WorkRow; blocked:boolean; editing:(active:boolean)=>void;
  save:(field:RegistrationField,value:string)=>Promise<void>;
};
type Words = {waiting:string[]; request:(word:string)=>void};

function Cell({row,blocked,editing,save,field,value,style,hint,children}:Controls & {
  field:keyof typeof labels;value:string;style:string;hint?:string;
  children:(begin:(initial:string)=>void)=>ReactNode;
}) {
  const td=useRef<HTMLTableCellElement>(null);
  const [input,setInput]=useState<{initial:string;value:string;box?:CellBox}>();
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState('');
  const label=row.line+'행 '+labels[field];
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
    onDoubleClick={e=>{if(!(e.target as Element).closest('button,a'))begin(value);}}>
    {input ? <CellEditor label={label+' 편집'} maxLength={80} busy={saving} hint={hint} error={error}
      value={input.value} change={next=>setInput({...input,value:next})} save={()=>commit()} cancel={()=>close()}
      onKeyDown={e=>{
        e.stopPropagation();
        if(e.nativeEvent.isComposing || saving)return;
        if(e.key==='Escape'){e.preventDefault();close();}
        if(e.key==='Tab' || e.key==='Enter') {
          e.preventDefault();void commit(e.key==='Tab'?(e.shiftKey?-1:1):0);
        }
      }}/> : children(begin)}
  </td>;
}

function Candidates({items,chosen,disabled,edit,pick,read,...words}:Words & {
  items:Candidate[];chosen?:Candidate;disabled:boolean;edit:(name:string)=>void;
  pick:(item:Candidate)=>void;read:(target:SourceTarget)=>void;
}) {
  const timer=useRef<number|undefined>(undefined);
  useEffect(()=>()=>window.clearTimeout(timer.current),[disabled,items]);
  return <div className="term-choices">{items.map(item=>{
    const on=chosen===item;
    const inferred=item.origin==='nonstandard' && !item.target;
    return <div key={item.origin+item.name} className={'term-choice'+(on?' is-on':'')+(inferred?' is-inferred':'')} data-origin={existing(item)?'term':item.origin==='dictionary'?'words':'ai'}>
      <span className="term-chip">
        <button type="button" aria-pressed={on} disabled={disabled} data-tip={[item.definition,item.reason,'클릭하여 적용 · 두 번 클릭하여 편집'].filter(Boolean).join('\n')}
          onClick={e=>{
            window.clearTimeout(timer.current);
            if(!e.detail)pick(item);
            else if(e.detail===1)timer.current=window.setTimeout(()=>pick(item),350);
          }}
          onDoubleClick={()=>{window.clearTimeout(timer.current);edit(item.name);}}
          onKeyDown={e=>{if(e.key==='Enter'||e.key==='F2'){e.preventDefault();edit(item.name);}}}>{on && <Check size={13} aria-hidden="true"/>}<span><TermName name={item.name} pieces={item.pieces}/></span></button>
        {item.target && <button type="button" className="term-quote" aria-label={item.name+' 인용 원문'} data-tip={item.citation}
          onClick={()=>read(item.target!)}><Quote size={12}/></button>}
      </span>
      {item.origin==='dictionary' && <small className="term-dictionary">{item.basis==='단어 조합'?'단어 조합':'이름 일치'}</small>}
      <WordRequests pieces={item.pieces} {...words}/>
      {!!item.cautions?.length && <small className="term-unknown" data-tip={item.cautions.join('\n')}><TriangleAlert size={12} aria-hidden="true"/> 금칙어 관계 확인</small>}
    </div>;
  })}</div>;
}

/** 도우미가 이 행을 쓰는 동안 보일 자리. 이름은 인용·사전 검사 전이라 누를 수 없다. */
function Writing({run,kind}:{run:RowRun;kind:'standard'|'nonstandard'}) {
  const drafts=[...new Set(run.drafts.filter(d=>d.kind===kind).map(d=>d.name))];
  return <div className="term-writing" aria-label={drafts.length?'작성 중인 후보':undefined}>
    {drafts.map(name=><span key={name} className="agent-ghost">{name}</span>)}{!drafts.length && <i aria-hidden="true"/>}</div>;
}

export function RegistrationCells({chosen,stale,pick,read,run,waiting,request,...controls}:Controls & Words & {
  run?:RowRun;chosen?:Candidate;stale:boolean;pick:(item:Candidate)=>void;read:(target:SourceTarget)=>void;
}) {
  const {row,blocked}=controls;
  const recommended=useMemo(()=>recommendations(row.proposal),[row.proposal]);
  const early=useMemo(()=>recommendations(run?.early),[run?.early]);
  return <>
    {names.map(kind=>{
      const items=recommended[kind];
      const value=(chosen && items.includes(chosen)?chosen.name:items[0]?.name) ?? row.name;
      return <Cell key={kind} {...controls} field={kind} style={'term-col is-'+kind} value={value}
        hint="고친 이름은 확정 용어에 저장합니다.">
        {begin=>run?.state==='active' ? <>
          {!!early[kind].length && <Candidates items={early[kind]} disabled edit={begin} pick={pick} read={read} waiting={waiting} request={request}/>}<Writing run={run} kind={kind}/></> : items.length ? <Candidates items={items} chosen={chosen} disabled={blocked || stale} edit={begin} pick={pick} read={read} waiting={waiting} request={request}/> :
          <span className="std-blank">{!row.proposal?'추천 전':row.proposal.format_error?'답변 형식 오류 · 직접 확인':row.proposal.errors.model?'모델의 추천을 받지 못함':row.proposal.errors[kind] || (kind==='standard'?'맞는 표준 용어 없음':'추천 없음')}</span>}
      </Cell>;
    })}
    <Cell {...controls} field="name" style="term-final" value={row.name}
      hint="표준·비표준 용어 추천을 참고해 적습니다. 영문명·약어·설명은 신청 검토에서 만듭니다.">
      {begin=><>
        <span className="term-final-name">{row.name ? <b><TermName name={row.name} pieces={row.pieces}/></b> : <span className="std-blank">{blocked?'—':'추천을 누르거나 직접 입력'}</span>}
          <button type="button" className="plain-icon" disabled={blocked} aria-label={row.line+'행 확정 용어 '+(row.name?'고치기':'직접 입력')}
            data-tip={row.name?'확정 용어 고치기':'확정 용어 직접 입력'} onClick={()=>begin(row.name)}><Pencil size={14}/></button></span>
        {row.name && <small className="term-provenance" data-origin={row.origins?.name}>{row.basis || '저장값'}</small>}
        <WordRequests pieces={row.pieces} waiting={waiting} request={request}/>
      </>}
    </Cell>
  </>;
}
