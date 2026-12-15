import { useId, useRef, useState } from 'react';
import type { KeyboardEvent, ClipboardEvent } from 'react';
import { BookOpen, Check, Sparkles } from 'lucide-react';
import { send } from './api';
import { previewRows } from './shared';
import ColumnFilter from './ColumnFilter';
import type { FilterSource } from './columnFilters';
import { canSubmit, locked, states } from './designs';
import type { Row, Edit } from './designs';

const fields = ['name','definition','abbr','domain','system','table'] as const;
const labels = ['용어','용어 설명','영문 컬럼명 / 약어','도메인','원천 시스템','원천 테이블'];
export const extraColumns = [['words','단어 조합'],['basis','추천 근거'],['datatype','자료형'],['schema','스키마'],['korean','기존 한글명']] as const;
type Cell = {line:number; version:number; col:number; original:string; value:string};
type Props = {
  rows:Row[]; selected:number[]; disabled:boolean;
  select:(ids:number[])=>void; detail:(row:Row)=>void; editing:(active:boolean)=>void;
  save:(items:Edit[])=>Promise<boolean>; error:(text:string)=>void; filters?:FilterSource;
};
export default function DesignGrid({rows,selected,disabled,select,detail,editing,save,error,filters}:Props) {
  const listId = useId();
  const grid = useRef<HTMLTableElement>(null);
  const [cell,setCell] = useState<Cell>();
  const [focus,setFocus] = useState([0,0]);
  const [domains,setDomains]=useState<string[]>([]);
  const available = rows.filter(r => canSubmit(r) || r.state === 'ai');
  const onPage = available.map(r => r.line);
  function move(i:number,j:number) {
    const to = grid.current?.querySelector<HTMLElement>('[data-cell="'+i+'-'+j+'"]');
    if (to) to.focus();
  }
  function begin(i:number,j:number) {
    const r = rows[i];
    if (locked(r) || disabled || cell) return;
    setDomains([]);
    if (fields[j]==='domain' && r.name) {
      send<{domains:string[]}>('/api/standards/dictionary/compose?'+new URLSearchParams({name:r.name,words:r.words || ''}))
        .then(result=>setDomains(result.domains ?? []),()=>setDomains([]));
    }
    const value=r[fields[j]] ?? '';
    setCell({line:r.line,version:r.version,col:j,original:value,value});
    editing(true);
  }
  function close() { setCell(undefined); editing(false); }
  async function commit(i:number,j:number,dir?:string,shift=false) {
    if (!cell || disabled) return;
    if (cell.value !== cell.original && !await save([{line:cell.line,version:cell.version,values:{[fields[j]]:cell.value}}])) return;
    close();
    if (dir) {
      const step = shift ? -1 : 1;
      requestAnimationFrame(() => move(dir === 'Enter' ? Math.min(rows.length-1,Math.max(0,i+step)) : i,
        dir === 'Tab' ? Math.max(0,Math.min(fields.length-1,j+step)) : j));
    }
  }
  function keyboard(e:KeyboardEvent,i:number,j:number) {
    if (cell || disabled || e.ctrlKey || e.metaKey || e.nativeEvent.isComposing) return;
    const directions:Record<string,number[]> = {ArrowUp:[-1,0],ArrowDown:[1,0],ArrowLeft:[0,-1],ArrowRight:[0,1]};
    const offset = directions[e.key];
    if (offset) {e.preventDefault(); move(i+offset[0],j+offset[1]);}
    if (e.key === 'Enter' || e.key === 'F2') { e.preventDefault(); begin(i,j); }
  }
  function paste(e:ClipboardEvent,i:number,j:number) {
    if (cell || disabled) return;
    e.preventDefault();
    const matrix = previewRows(e.clipboardData.getData('text/plain'),rows.length+1,'tsv');
    if (!matrix.length) return;
    if (matrix.length+i>rows.length || matrix.some(v=>v.length+j>fields.length))
      return error('붙여넣을 범위가 현재 페이지 또는 편집할 열을 벗어납니다. 복사한 범위를 줄여 주세요.');
    const edits:Edit[] = [];
    for (const [n,values] of matrix.entries()) {
      const row=rows[i+n];
      if (locked(row) || row.draft) return error(row.line+'행의 승인 상태 또는 AI 초안을 확인하세요. 붙여넣은 값은 저장되지 않았습니다.');
      edits.push({line:row.line,version:row.version,values:Object.fromEntries(values.map((value,k)=>[fields[j+k],value]))});
    }
    if (edits.length*matrix[0].length===1 || window.confirm(matrix.length+'행에 붙여넣고 공유 작업표에 저장할까요?')) save(edits);
  }
  const all = onPage.length>0 && onPage.every(id=>selected.includes(id));
  return <div className="design-scroll" role="region" aria-label="원천 컬럼 작업표">
    <datalist id={listId}>{domains.map(d=><option key={d} value={d}/>)}</datalist>
    <table className="design-grid" ref={grid}>
      <thead><tr><th><input type="checkbox" aria-label="현재 페이지 선택" checked={all} disabled={disabled || !onPage.length || !!cell}
        onChange={()=>select(all ? [] : onPage)}/></th><th>행</th><th>원천 컬럼<ColumnFilter column="column" label="원천 컬럼" source={filters}/></th>
        <th>상태<ColumnFilter column="state" label="상태" source={filters} text={false} show={value=>states[value as keyof typeof states] ?? value}/></th>
        {labels.map((label,j)=><th key={label}>{label}<ColumnFilter column={fields[j]} label={label} source={filters}/></th>)}
        {extraColumns.map(([key,label])=><th key={key}>{label}<ColumnFilter column={key} label={label} source={filters}/></th>)}</tr></thead>
      <tbody>{rows.map((row,i)=>{
        const chosen=selected.includes(row.line), draft=row.draft;
        return <tr key={row.line} className={chosen?'marked':''}>
          <td><input type="checkbox" aria-label={row.line+'행 선택'} disabled={disabled || !!cell || (!canSubmit(row) && !draft)} checked={chosen}
            onChange={()=>select(chosen ? selected.filter(id=>id!==row.line) : [...selected,row.line])}/></td>
          <td>{row.line}</td>
          <td><button className="design-origin" onClick={()=>detail(row)} disabled={!!cell || disabled} title="컬럼과 업무 근거 보기">
            <BookOpen size={14}/><span><b>{row.column}</b><small>{[row.system,row.table].filter(Boolean).join('.') || '테이블 미지정'}</small></span></button></td>
          <td><button className={'design-state is-'+row.state} disabled={!!cell || disabled} onClick={()=>detail(row)}
            title={row.note || (row.state==='missing'?'용어·약어·원천 테이블을 확인하세요.':'상세 보기')}>
            {draft && <Sparkles size={12}/>}{draft?.basis.includes('추정')?'AI 추정':states[row.state]}{row.batch && ' #'+row.batch}</button></td>
          {fields.map((key,j)=>{
            const active = cell?.line===row.line && cell.col===j;
            const value = draft && key!=='table' && key!=='system' ? draft[key] : row[key];
            return <td key={key} data-cell={i+'-'+j} tabIndex={i===focus[0] && j===focus[1]?0:-1}
              aria-label={row.line+'행 '+labels[j]} title={value || labels[j]}
              className={(locked(row) ? 'fixed' : 'writable')+(draft && j<4?' suggested':'')+(active?' editing':'')}
              onFocus={()=>setFocus([i,j])} onDoubleClick={()=>draft ? detail(row) : begin(i,j)}
              onKeyDown={e=>{if (draft && ['Enter','F2'].includes(e.key)) detail(row); else keyboard(e,i,j);}}
              onPaste={e=>paste(e,i,j)}>
              {active && cell ? <div><input autoFocus list={key==='domain'?listId:undefined} aria-label={labels[j]+' 편집'} value={cell.value} readOnly={disabled}
                onFocus={e=>e.target.select()} onChange={e=>setCell({...cell,value:e.target.value})}
                onKeyDown={e=>{
                  e.stopPropagation();
                  if (e.nativeEvent.isComposing) return;
                  if (['Enter','Tab'].includes(e.key)) {e.preventDefault();commit(i,j,e.key,e.shiftKey);}
                  if (e.key==='Escape') {e.preventDefault();close();move(i,j);}
                }}/>
                <button aria-label="셀 저장" disabled={disabled} onClick={()=>commit(i,j)}><Check size={15}/></button>
                <button aria-label="셀 편집 취소" disabled={disabled} onClick={close}>×</button></div> :
                value || <span className="design-blank">{!locked(row) && !value && [0,2,5].includes(j) ? '입력 필요' : '—'}</span>}
            </td>;
          })}
          <td>{draft?.words ?? row.words}</td><td>{draft?.basis ?? row.basis}</td><td>{row.datatype}</td><td>{row.schema}</td><td>{row.korean}</td>
        </tr>;
      })}</tbody>
    </table>
  </div>;
}
