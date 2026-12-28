import { useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent, ClipboardEvent, ReactNode } from 'react';
import { Sparkles } from 'lucide-react';
import { useConfirm } from '../ui';
import { send } from './api';
import CellEditor, { measure } from './CellEditor';
import type { CellBox } from './CellEditor';
import { previewRows, useSearchRows } from './shared';
import { fields as every, mappingLabels, MappingHeaders, MappingOrigin } from './TermColumns';
import type { MappingColumn } from './TermColumns';
import type { FilterSource } from './columnFilters';
import { originLabels, locked, stateHelp, states } from './designs';
import type { Row, Edit } from './designs';

type Cell = {line:number; version:number; col:number; original:string; box?:CellBox};
type Props = {
  rows:Row[]; query?:string; selected:number[]; selecting?:boolean; disabled:boolean;
  select:(ids:number[])=>void; detail:(row:Row)=>void; editing:(active:boolean)=>void;
  save:(items:Edit[])=>Promise<boolean>; error:(text:string)=>void; filters?:FilterSource; hide?:MappingColumn[];
};
function MappingEditor({initial,label,busy,multiline,choices,commit,cancel}:{
  initial:string; label:string; busy:boolean; multiline:boolean; choices?:string[];
  commit:(value:string,dir?:string,shift?:boolean)=>void; cancel:()=>void;
}) {
  const [value,setValue]=useState(initial);
  return <CellEditor label={label} value={value} busy={busy} multiline={multiline} choices={choices} change={setValue}
    save={()=>commit(value)} cancel={cancel} onKeyDown={e=>{
      e.stopPropagation();
      if (e.nativeEvent.isComposing || e.keyCode===229) return;
      if (e.key==='Tab' || (e.key==='Enter' && !(multiline && e.shiftKey))) {
        e.preventDefault();commit(value,e.key,e.shiftKey);
      }
    }}/>;
}

export default function DesignGrid({rows,query='',selected,selecting,disabled,select,detail,editing,save,error,filters,hide=[]}:Props) {
  const visible = useSearchRows(rows,query);
  const fields = every.filter(key=>!hide.includes(key));
  const labels = fields.map(key=>mappingLabels[key]);
  const grid = useRef<HTMLTableElement>(null);
  useLayoutEffect(()=>{
    if (grid.current?.parentElement) grid.current.parentElement.scrollTop=0;
  },[query]);
  const [cell,setCell] = useState<Cell>();
  const [confirmDialog,ask] = useConfirm();
  const [focus,setFocus] = useState([0,0]);
  const [domains,setDomains]=useState<string[]>([]);
  const available = selecting ? rows : rows.filter(r => r.state !== 'pending');
  const onPage = available.map(r => r.line);
  function move(i:number,j:number) {
    const to = grid.current?.querySelector<HTMLElement>('[data-cell="'+i+'-'+j+'"]');
    if (to) to.focus();
  }
  function begin(i:number,j:number) {
    const r = rows[i];
    if (selecting || locked(r) || disabled || cell) return;
    setDomains([]);
    if (fields[j]==='domain' && r.name) {
      send<{domains:string[]}>('/api/standards/dictionary/compose?'+new URLSearchParams({name:r.name,words:r.words || ''}))
        .then(result=>setDomains(result.domains ?? []),()=>setDomains([]));
    }
    const value=r[fields[j]] ?? '';
    setCell({line:r.line,version:r.version,col:j,original:value,box:measure(grid.current?.querySelector<HTMLElement>('[data-cell="'+i+'-'+j+'"]'))});
    editing(true);
  }
  function close() { setCell(undefined); editing(false); }
  async function commit(i:number,j:number,value:string,dir?:string,shift=false) {
    if (!cell || disabled) return;
    if (value !== cell.original && !await save([{line:cell.line,version:cell.version,values:{[fields[j]]:value}}])) return;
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
  async function paste(e:ClipboardEvent,i:number,j:number) {
    if (selecting || cell || disabled) return;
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
    if (edits.length*matrix[0].length===1 || await ask({title:'여러 칸 붙여넣기',confirm:matrix.length+'행에 붙여넣고 저장',
      body:matrix.length+'행 · '+matrix[0].length+'열을 '+rows[i].line+'행 '+labels[j]+' 칸부터 붙여 넣고 공유 작업표에 바로 저장합니다. 다른 PC에서도 바로 보입니다.'})) save(edits);
  }
  const all = onPage.length>0 && onPage.every(id=>selected.includes(id));
  return <div className="design-scroll" role="region" aria-label="원천 컬럼 작업표">
    {confirmDialog}
    <table className="design-grid mapping-grid" ref={grid}>
      <thead><tr><th><input type="checkbox" aria-label="현재 페이지 선택" checked={all} disabled={disabled || !onPage.length || !!cell}
        onChange={()=>select(all ? [] : onPage)}/></th><MappingHeaders filters={filters} hide={hide}/></tr></thead>
      <tbody>{visible.map((row,i)=>{
        const chosen=selected.includes(row.line), draft=row.draft;
        function display(key:string, value?:string) {
          const source = draft && !['system','table'].includes(key) ? 'ai' : row.origins?.[key];
          if (!value || !source) return value;
          const detail = source==='words' ? row.words : source==='term' ? row.name : '';
          return <span className="mapping-value" data-origin={source}
            title={[originLabels[source],detail,value].filter(Boolean).join(' · ')}>{value}</span>;
        }
        return <tr key={row.line} className={chosen?'marked':''}>
          <td><input type="checkbox" aria-label={row.line+'행 선택'} disabled={disabled || !!cell || (!selecting && row.state === 'pending')} checked={chosen}
            onChange={()=>select(chosen ? selected.filter(id=>id!==row.line) : [...selected,row.line])}/></td>
          <td>{row.line}</td>
          <td><MappingOrigin column={row.column} system={row.system} table={row.table} disabled={selecting || !!cell || disabled} onClick={()=>detail(row)}/></td>
          <td><button className={'design-state is-'+row.state} disabled={selecting || !!cell || disabled} onClick={()=>detail(row)}
            data-tip={row.note ? '처리 의견: '+row.note : stateHelp[row.state]}>
            {draft && <Sparkles size={12}/>}{draft?.basis.includes('추정')?'AI 추정':states[row.state]}{row.batch && ' #'+row.batch}</button></td>
          {fields.map((key,j)=>{
            const active = cell?.line===row.line && cell.col===j;
            const value = draft && key!=='table' && key!=='system' ? draft[key] : row[key];
            return <td key={key} data-col={key} data-cell={i+'-'+j} data-code={key==='abbr' || undefined} style={active?cell?.box:undefined} tabIndex={i===Math.min(focus[0],visible.length-1) && j===Math.min(focus[1],fields.length-1)?0:-1}
              aria-label={row.line+'행 '+labels[j]} title={value || labels[j]}
              className={(selecting || locked(row) ? 'fixed' : 'writable')+(draft && key!=='system' && key!=='table'?' suggested':'')+(active?' editing':'')}
              onFocus={()=>{if (focus[0]!==i || focus[1]!==j) setFocus([i,j]);}} onDoubleClick={()=>draft && !selecting ? detail(row) : begin(i,j)}
              onKeyDown={e=>{if (draft && !selecting && ['Enter','F2'].includes(e.key)) detail(row); else keyboard(e,i,j);}}
              onPaste={e=>paste(e,i,j)}>
              {active && cell ? <MappingEditor label={labels[j]+' 편집'} initial={cell.original} busy={disabled} multiline={key==='definition'}
                choices={key==='domain'?domains:undefined} commit={(value,dir,shift)=>commit(i,j,value,dir,shift)}
                cancel={()=>{close();move(i,j);}}/> :
                display(key,value) || <span className={'design-blank'+(!locked(row) && !value && ['name','abbr','table'].includes(key) ? ' is-required' : '')}>—</span>}
            </td>;
          })}
          {([['words',display('words',draft?.words ?? row.words)],['basis',draft?.basis ?? row.basis],['datatype',row.datatype],['schema',row.schema],
            ['korean',row.korean],['english',!draft && display('english',row.english)]] as [MappingColumn, ReactNode][])
            .filter(([key])=>!hide.includes(key)).map(([key,value])=><td key={key} data-col={key}>{value}</td>)}
        </tr>;
      })}</tbody>
    </table>
  </div>;
}
