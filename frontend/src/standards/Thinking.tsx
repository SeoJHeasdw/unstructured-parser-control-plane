import { useEffect, useRef, useState } from 'react';
import { Brain, ChevronDown } from 'lucide-react';
import type { Spent, Thought } from './stream';

export const span = (ms:number) => { const s=Math.max(1,Math.round(ms/1000)); return s<60 ? s+'초' : Math.floor(s/60)+'분 '+(s%60 ? s%60+'초' : ''); };
const amount = (part:{tokens:number;seconds:number}) => '약 '+part.tokens.toLocaleString()+'토큰 '+span(part.seconds*1000).trim();

/** 요청 하나가 어디에 시간을 썼는지 한 줄로 적는다. 조각으로 받지 못한 요청은 걸린 시간만 안다. */
export function spentText({wait,thinking,answer}:Spent) {
  if(!thinking.tokens && !answer.tokens)return '응답까지 '+span(wait*1000).trim();
  return [wait>=3 && '첫 글자까지 '+span(wait*1000).trim(),thinking.tokens && '추론 '+amount(thinking),answer.tokens && '답 '+amount(answer)].filter(Boolean).join(', ');
}

const lastLine = (text:string) => text.trimEnd().split('\n').at(-1)!.trim().slice(-160);

/** 모델의 추론. 받는 동안 마지막 한 줄만 흐르고, 누르면 전체를 펼친다. 끝나면 걸린 시간과 양이 남는다. */
export function Thinking({thought}:{thought:Thought}) {
  const [open,setOpen]=useState(false);
  const page=useRef<HTMLPreElement>(null);
  const {text,tokens,seconds,spent}=thought;
  useEffect(()=>{
    const node=page.current;
    if(open && !spent && node)node.scrollTop=node.scrollHeight;
  },[open,spent,text]);
  const summary=spent ? spentText(spent) : '확인 전 · '+amount({tokens,seconds})+(seconds>=2 ? ' · 초당 '+Math.round(tokens/seconds) : '');
  return <div className={'agent-thought'+(spent?'':' is-live')}>
    <button type="button" aria-expanded={text?open:undefined} disabled={!text} aria-label={'모델의 추론 '+(open?'접기':'펼치기')} onClick={()=>setOpen(!open)}>
      <Brain size={13} aria-hidden="true"/><span>{!spent && !open && <q><bdi>{lastLine(text)}</bdi></q>}<small>{summary}</small></span>
      {text && <ChevronDown size={13} aria-hidden="true"/>}</button>
    {open && <pre ref={page} tabIndex={0} aria-label="모델의 추론">{text}</pre>}
  </div>;
}
