import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { LoaderCircle } from 'lucide-react';
import type { Progress } from './api';

/** 오래 걸리는 작업의 진행 팝업. 화면 가운데에 띄우고 끝날 때까지 뒤 화면 조작을 막는다. 중지는 팝업 안에 둔다. */
export function Transfer({value, title, onStop, stopping}: {value?: Progress; title?: string; onStop?: () => void; stopping?: boolean}) {
  const box = useRef<HTMLDivElement>(null);
  const open = !!value;
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    (box.current?.querySelector<HTMLElement>('button') ?? box.current)?.focus({preventScroll: true});
    return () => { if (opener?.isConnected) opener.focus({preventScroll: true}); };
  }, [open]);
  if (!value || typeof document === 'undefined') return null;
  return createPortal(<div className="std-busy-overlay">
    <div ref={box} className="std-busy" role="alertdialog" aria-modal="true" aria-busy="true" aria-label={title ?? value.stage} tabIndex={-1}
      onKeyDown={event => { if (event.key === 'Tab' || event.key === 'Escape') event.preventDefault(); }}>
      <strong><LoaderCircle size={18} className="ui-spin" aria-hidden="true"/>{title ?? '처리 중'}</strong>
      <progress aria-label={value.stage} max={100} value={value.percent}/>
      <span role="status">{value.stage} {value.percent != null && value.percent + '%'}</span>
      {onStop && <button type="button" className="button-secondary" disabled={stopping} onClick={onStop}>{stopping ? '현재 요청 후 중지합니다' : '중지'}</button>}
    </div>
  </div>, document.body);
}
