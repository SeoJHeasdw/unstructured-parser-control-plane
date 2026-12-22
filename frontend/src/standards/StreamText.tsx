import { useEffect, useMemo, useState } from 'react';

const calm = () => typeof window.matchMedia !== 'function' || window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const TICK = 40;

/** 받은 글을 낱말 단위로 고르게 드러낸다. 조각이 뭉쳐 와도 밀린 양만큼만 빨라진다. 다 드러나면 보통 글로 바꾼다. */
export function StreamText({text}: {text:string}) {
  const words = useMemo(() => text.match(/\s*\S+/g) ?? [], [text]);
  const total = words.length;
  const [shown, setShown] = useState(() => calm() ? Infinity : 0);
  const [settled, setSettled] = useState(() => calm() ? Infinity : 0);
  useEffect(() => {
    if (shown >= total) {
      if (settled >= total) return;
      const timer = window.setTimeout(() => setSettled(total), 280);
      return () => window.clearTimeout(timer);
    }
    const timer = window.setTimeout(() => setShown(document.hidden ? total : shown + Math.max(1, Math.ceil((total - shown) / 9))), TICK);
    return () => window.clearTimeout(timer);
  }, [shown, settled, total]);
  if (settled >= total) return <>{text}</>;
  return <span className="agent-words" aria-hidden="true">{words.slice(0, shown).map((word, i) => <span key={i}>{word}</span>)}</span>;
}
