import { useEffect, useMemo, useState } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { ChevronRight, ChevronsDownUp, ChevronsUpDown, FileSpreadsheet, FileText, Folder, FolderOpen, FolderPlus, FolderTree } from 'lucide-react';
import { HelpTip } from '../ui';
import type { FolderNote, Source } from './governance';
import { dragFolder } from './dropFiles';
import { mapRows } from './FolderMap';
import type { MapRow } from './FolderMap';

export type DropTarget = {domain:string; path:string};
type Props = {domains:string[]; folders:FolderNote[]; sources:Source[]; current:string; at:string;
  choose:(domain:string,path:string)=>void; open:(id:number)=>void; check:(file:Source)=>ReactNode;
  menu:(domain:string,row:MapRow|null,event:MouseEvent)=>void; fileMenu:(file:Source,event:MouseEvent)=>void; drag:(id:number)=>object; create:()=>void;
  drop:{over?:string; bind:(key:string,target:DropTarget)=>object}};
const full = (domain:string,path:string) => [domain,path].filter(Boolean).join('/');

export default function LibraryTree({domains,folders,sources,current,at,choose,open,check,menu,fileMenu,drag,create,drop}:Props) {
  const [expanded,setExpanded] = useState<string[]>([]);
  const selected = full(current,at);
  useEffect(() => {
    if (selected) setExpanded(prev => [...new Set([...prev,...selected.split('/').map((_,i,p) => p.slice(0,i+1).join('/'))])]);
  },[selected]);
  const tree = useMemo(() => {
    const children = new Map<string,MapRow[]>();
    const files = new Map<string,Source[]>();
    const paths:string[] = [];
    for (const d of domains) {
      for (const r of mapRows(d,sources,folders)) {
        const path = full(d,r.path);
        const parent = path.split('/').slice(0,-1).join('/');
        if (!children.has(parent)) children.set(parent,[]);
        children.get(parent)!.push(r);
        paths.push(path);
      }
    }
    for (const item of sources) {
      const path = full(item.domain,item.folder);
      if (!files.has(path)) files.set(path,[]);
      files.get(path)!.push(item);
    }
    return {children,files,paths};
  },[domains,folders,sources]);

  function branch(parent:string):ReactNode {
    const domain = parent.split('/')[0];
    return <ul>
      {tree.children.get(parent)?.map(row => {
        const area = domain || row.name;
        const path = full(area,row.path);
        const shown = expanded.includes(path);
        const expandable = tree.children.has(path) || tree.files.has(path);
        const Icon = shown && expandable ? FolderOpen : Folder;
        return <li key={path}>
          <div aria-current={selected === path ? 'location' : undefined} className={drop.over === 'tree:'+path ? 'is-drop' : undefined}
            onContextMenu={event => menu(area,row,event)} {...(row.path ? dragFolder({domain:area,path:row.path}) : {})} {...drop.bind('tree:'+path,{domain:area,path:row.path})}>
            {expandable ? <button aria-expanded={shown} aria-label={path+(shown ? ' 접기' : ' 펼치기')}
              onClick={() => setExpanded(shown ? expanded.filter(v => v !== path) : [...expanded,path])}><ChevronRight size={14}/></button>
              : <i/>}
            <button aria-label={'트리에서 '+path+' 선택'} title={row.note || path}
              onClick={() => {choose(area,row.path);if(!shown) setExpanded([...expanded,path]);}}>
              <Icon size={16}/><span>{row.name}</span><small>{row.count}</small></button>
          </div>
          {expandable && shown && branch(path)}
        </li>;
      })}
      {tree.files.get(parent)?.map(item => {
        const Icon = ['xlsx','xlsm','csv','tsv'].includes(item.format) ? FileSpreadsheet : FileText;
        return <li key={item.id} className="tree-leaf" data-source={item.id} onContextMenu={event => fileMenu(item,event)}>{sources.length > 1 && check(item)}<button className="tree-file" data-format={item.format} title={item.title} {...drag(item.id)}
          aria-label={'트리에서 '+item.title+' 열기'} onClick={() => open(item.id)}><Icon size={15}/><span>{item.title}</span></button></li>;
      })}
    </ul>;
  }

  return <nav className="rel-tree" aria-label="업무 자료 트리" onContextMenu={event => {if (!(event.target as HTMLElement).closest('li')) menu('',null,event);}}>
    <header><FolderTree size={17}/><b>폴더</b>
      <HelpTip text="폴더를 오른쪽 클릭하면 만들기·올리기 메뉴가 나옵니다. 탐색기의 파일이나 폴더를 폴더 위로 끌어다 놓아도 올라갑니다."/>
      <button aria-label={current ? '새 폴더 만들기' : '새 업무 영역 만들기'} data-tip={current ? '선택한 폴더 안에 새 폴더' : '새 업무 영역'} onClick={create}><FolderPlus size={16}/></button>
      <button aria-label="폴더 모두 펼치기" data-tip="모두 펼치기" onClick={() => setExpanded(tree.paths)}><ChevronsUpDown size={16}/></button>
      <button aria-label="폴더 모두 접기" data-tip="모두 접기" onClick={() => setExpanded([])}><ChevronsDownUp size={16}/></button>
    </header>
    {branch('')}
  </nav>;
}
