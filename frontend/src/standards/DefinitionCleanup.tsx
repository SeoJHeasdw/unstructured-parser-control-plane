import { useEffect, useState } from 'react';
import { Sparkles } from 'lucide-react';
import { json, send } from './api';
import type { Cleanup, Kind, Preview } from './api';
import { modelStatus, setupHint } from './ai';

type Prefixes = Record<number,string>;
export default function DefinitionCleanup({kind,text,preview,picked,change}:{
  kind:Kind; text:string; preview:Preview; picked:Prefixes; change:(next:Prefixes)=>void;
}) {
  const [connected,setConnected] = useState(false);
  const [suggestions,setSuggestions] = useState<Cleanup[]>([]);
  const [offset,setOffset] = useState<number|null>(0);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [shown,setShown] = useState(12);
  useEffect(() => {
    let live = true;
    modelStatus().then(r => {if (live) setConnected(r.configured);},() => {});
    return () => {live = false;};
  }, []);
  const rules = preview.cleanups || [];
  const found = new Set(rules.map(row => row.line));
  const items = [...rules,...suggestions.filter(row => !found.has(row.line))];
  async function inspect() {
    setBusy(true); setError('');
    try {
      const result = await send<{cleanups:Cleanup[];next:number|null}>('/api/standards/dictionary/' + kind + '/inspect?offset=' + offset,
        json('POST',{text,has_header:preview.has_header,columns:preview.columns}));
      setSuggestions(prev => [...prev,...result.cleanups]); setOffset(result.next);
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <section className="gov-clean">
    <div className="gov-bar">
      <strong>정의 앞 검토 메모 · {items.length}건</strong>
      <button type="button" className="button-secondary" disabled={!connected || busy || offset === null} onClick={inspect}>
        <Sparkles size={14}/>{busy ? '확인 중…' : offset === null ? 'AI 확인 완료' : offset ? 'AI로 다음 10건 확인' : 'AI로 메모 찾기'}</button>
      <span>{connected ? '정의만 최대 10건씩 보냅니다.' : setupHint}</span>
    </div>
    {error && <p className="std-error">{error}</p>}
    {items.length > 0 && <>
      <div className="gov-bar"><span>체크한 행에서만 표시된 앞부분을 뺍니다. 나머지는 원문 그대로 신청합니다.</span>
        <button className="text-button" onClick={() => change(Object.fromEntries(items.map(row => [row.line,row.prefix])))}>전체 선택</button>
        <button className="text-button" onClick={() => change({})}>선택 해제</button></div>
      {items.slice(0,shown).map(row => <label key={row.line}><input type="checkbox" checked={!!picked[row.line]}
        onChange={e => {const next = {...picked}; if(e.target.checked) next[row.line] = row.prefix; else delete next[row.line]; change(next);}}/>
        <b>{row.line}행 · {found.has(row.line) ? '규칙' : 'AI'}</b>
        <span><del>{row.prefix}</del> {row.after}</span></label>)}
      {shown < items.length && <button className="text-button" onClick={() => setShown(v=>v+40)}>더 보기</button>}
    </>}
  </section>;
}
