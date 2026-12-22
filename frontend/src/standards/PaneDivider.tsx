import { useEffect, useState } from 'react';
import './divider.css';

function read(key:string, fallback:number) {
  try {return Number(localStorage.getItem(key)) || fallback;} catch {return fallback;}
}

/** 이 PC에 기억해 두는 칸 크기 */
export function usePaneSize(key:string, fallback:number) {
  const [size,setSize]=useState(()=>read(key,fallback));
  return [size,(next:number)=>{
    setSize(next);
    try {localStorage.setItem(key,String(next));} catch { /* 저장소 접근이 차단된 브라우저 */ }
  }] as const;
}

/** 옆 칸이 reserve보다 좁아지지 않게 하는 최대 폭. host는 나중에 생겨도 된다. */
export function usePaneLimit(min:number, reserve:number) {
  const [host,setHost]=useState<HTMLElement|null>(null);
  const [limit,setLimit]=useState(760);
  useEffect(()=>{
    if(!host || typeof ResizeObserver==='undefined')return;
    const observer=new ResizeObserver(()=>setLimit(Math.max(min,host.clientWidth-reserve)));
    observer.observe(host);
    return ()=>observer.disconnect();
  },[host,min,reserve]);
  return [setHost,limit] as const;
}

/** 두 칸 사이의 경계. 부모의 왼쪽이나 오른쪽 끝에서 잰 크기를 px나 백분율로 바꾼다. */
export function PaneDivider({label,value,min,max,reset,change,from='left',percent,hidden}:{
  label:string; value:number; min:number; max:number; reset:number; change:(value:number)=>void;
  from?:'left'|'right'; percent?:boolean; hidden?:boolean;
}) {
  const set=(next:number)=>change(Math.round(Math.min(max,Math.max(min,next))));
  const step=(percent ? 3 : 24)*(from==='left' ? 1 : -1);
  return <div className="pane-divider" inert={hidden} aria-hidden={hidden} role="separator" aria-label={label} aria-orientation="vertical"
    tabIndex={hidden ? -1 : 0} aria-valuemin={min} aria-valuemax={max} aria-valuenow={value}
    data-tip="드래그 또는 좌우 키로 크기 조절 · 두 번 눌러 기본 너비"
    onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId);e.preventDefault();}}
    onPointerMove={e=>{
      const bar=e.currentTarget;
      if(!bar.hasPointerCapture(e.pointerId))return;
      const box=bar.parentElement!.getBoundingClientRect(), half=bar.offsetWidth/2;
      const size=(from==='left' ? e.clientX-box.left : box.right-e.clientX)-half;
      set(percent ? size/(box.width-half*2)*100 : size);
    }}
    onDoubleClick={()=>set(reset)}
    onKeyDown={e=>{
      const next=({ArrowLeft:value-step,ArrowRight:value+step,Home:min,End:max,Enter:reset} as Record<string,number>)[e.key];
      if(next!==undefined){e.preventDefault();set(next);}
    }}/>;
}
