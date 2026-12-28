import { useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import { Check, CornerDownLeft, LoaderCircle } from 'lucide-react';
import './cell.css';

/** 편집을 여는 순간의 칸 크기. 편집기가 떠도 표의 행 높이와 열 너비가 흔들리지 않게 한다. */
export type CellBox = {height: number; minWidth: number};
export const measure = (cell?: HTMLElement | null): CellBox | undefined => cell ? {height: cell.offsetHeight, minWidth: cell.offsetWidth} : undefined;

type Props = {
  /** 입력칸 이름: '65행 영문명 편집' */
  label: string;
  value: string;
  change: (value: string) => void;
  onKeyDown: (event: ReactKeyboardEvent<HTMLTextAreaElement>) => void;
  save: () => void;
  cancel: () => void;
  blur?: () => void;
  multiline?: boolean;
  busy?: boolean;
  maxLength?: number;
  hint?: string;
  error?: string;
  /** 고르면 바로 채우는 값(사전에 있는 규격 등) */
  choices?: string[];
  /** 저장 대신 다른 말을 쓰는 화면(수정분을 모아 신청하는 사전) */
  saveText?: string;
};

/** 표의 셀 편집기. 좁은 칸 위에 떠서 값 전체와 저장·취소를 함께 보인다. 세 작업표가 같은 것을 쓴다. */
export default function CellEditor({label, value, change, onKeyDown, save, cancel, blur, multiline, busy, maxLength, hint, error, choices, saveText = '저장'}: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState({x: 0, up: false});
  useLayoutEffect(() => {
    const box = host.current!;
    function escape(event: KeyboardEvent) {
      if (event.defaultPrevented || (event.key !== 'Escape' && event.code !== 'Escape')) return;
      if (box.closest('[hidden], [inert]') || !box.isConnected) return;
      const inside = box.contains(event.target as Node);
      if (!inside && (event.type === 'keyup' || document.querySelector('[role="dialog"]'))) return;
      event.preventDefault();
      event.stopPropagation();
      if (!busy && !event.repeat) cancel();
    }
    document.addEventListener('keydown', escape, true);
    document.addEventListener('keyup', escape, true);
    return () => {
      document.removeEventListener('keydown', escape, true);
      document.removeEventListener('keyup', escape, true);
    };
  }, [busy, cancel]);
  useLayoutEffect(() => {
    const box = host.current!;
    let frame = box.parentElement;
    while (frame && !/(auto|scroll)/.test(getComputedStyle(frame).overflowX + getComputedStyle(frame).overflowY)) frame = frame.parentElement;
    const cell = box.parentElement?.getBoundingClientRect();
    if (!frame || !cell) return;
    // 넓은 칸은 끝이 표 밖에 있을 수 있어 칸이 아니라 보이는 범위에 맞춰 민다.
    const view = frame.getBoundingClientRect(), own = box.getBoundingClientRect();
    const over = cell.left + own.width - (view.left + frame.clientWidth - 8);
    setPlace({x: over > 0 ? -Math.min(over, Math.max(0, cell.left - view.left - 8)) : 0,
      up: cell.top + own.height > view.top + frame.clientHeight && cell.bottom - own.height > view.top + 40});
  }, [choices?.length, error]);
  // 단추를 눌러도 입력칸의 초점을 빼앗지 않는다: 초점이 빠지면 저장하는 화면에서 취소가 저장으로 바뀐다.
  const keep = (event: React.MouseEvent) => event.preventDefault();
  return <div ref={host} className={'cell-editor' + (multiline ? ' is-long' : '') + (place.up ? ' is-up' : '') + (error ? ' has-error' : '')}
    style={place.x ? {marginLeft: place.x} : undefined} aria-busy={busy}>
    <textarea aria-label={label} aria-invalid={!!error} autoFocus rows={multiline ? 3 : 1} readOnly={busy} maxLength={maxLength} value={value} spellCheck={false}
      onFocus={event => event.target.select()} onBlur={blur} onKeyDown={onKeyDown}
      onChange={event => change(multiline ? event.target.value : event.target.value.replace(/[\r\n]+/g, ' '))}/>
    {!!choices?.length && <div className="cell-choices" role="group" aria-label="사전에 있는 값">{choices.map(choice =>
      <button key={choice} type="button" aria-pressed={choice === value} onMouseDown={keep} onClick={() => change(choice)}>{choice}</button>)}</div>}
    {error ? <p className="cell-error" role="alert">{error}</p> : hint && <p className="cell-hint">{hint}</p>}
    <div className="cell-foot">
      <button type="button" disabled={busy} aria-label="셀 편집 취소" onMouseDown={keep} onClick={cancel}>취소<kbd className="ui-kbd">Esc</kbd></button>
      <button type="button" className="is-save" disabled={busy} aria-label="셀 저장" onMouseDown={keep} onClick={save}>
        {busy ? <LoaderCircle size={14} className="ui-spin" aria-hidden="true"/> : <Check size={14} aria-hidden="true"/>}{saveText}<kbd className="ui-kbd"><CornerDownLeft size={11}/></kbd></button>
    </div>
  </div>;
}
