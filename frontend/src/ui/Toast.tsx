import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { MouseEvent } from 'react';
import { createPortal } from 'react-dom';
import { CircleCheck, Info, TriangleAlert, X } from 'lucide-react';
import './ui.css';

export type ToastTone = 'ok' | 'info' | 'warn';
/** href가 있으면 링크로 그린다. run이 있으면 일반 클릭은 run이 처리하고, 새 탭 열기(⌘·Ctrl 클릭)는 href를 따른다. */
export type ToastAction = { label: string; href?: string; run?: () => void };
export type ToastOptions = { tone?: ToastTone; action?: ToastAction; hold?: boolean };
type Item = ToastOptions & { id: number; text: string };

const SHOW_MS = 3000;
const ACTION_MS = 6000;
const MAX = 3;
let items: Item[] = [];
let serial = 0;
let layers = 0;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach(listener => listener());
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
const snapshot = () => items;

/**
 * 끝난 작업을 화면 아래에 잠깐 알린다. 같은 글이 이미 떠 있으면 하나로 합치고 시간을 다시 잰다.
 * 오류처럼 사라지면 안 되는 내용은 화면 안에 두고, 일부 실패처럼 읽어야 하는 알림은 hold로 닫을 때까지 둔다.
 */
export function toast(text: string, options: ToastOptions = {}) {
  const id = ++serial;
  items = [...items.filter(item => item.text !== text), { ...options, id, text }].slice(-MAX);
  emit();
  return id;
}
export function dismissToast(id: number) {
  if (!items.some(item => item.id === id)) return;
  items = items.filter(item => item.id !== id);
  emit();
}

const ICONS = { ok: CircleCheck, info: Info, warn: TriangleAlert };

function ToastItem({ item }: { item: Item }) {
  const [paused, setPaused] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const tone = item.tone ?? 'ok';
  const Icon = ICONS[tone];
  useEffect(() => {
    if (paused || item.hold) return;
    const timer = window.setTimeout(() => dismissToast(item.id), item.action ? ACTION_MS : SHOW_MS);
    return () => window.clearTimeout(timer);
  }, [paused, item]);
  const follow = (event: MouseEvent<HTMLElement>) => {
    const run = item.action?.run;
    if (!run || (event.currentTarget instanceof HTMLAnchorElement && (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey))) return;
    event.preventDefault();
    dismissToast(item.id);
    run();
  };
  return <div ref={box} className={'ui-toast is-' + tone} role="status" aria-atomic="true"
    onPointerEnter={() => setPaused(true)} onPointerLeave={() => setPaused(false)}
    onFocus={() => setPaused(true)} onBlur={event => { if (!box.current?.contains(event.relatedTarget as Node)) setPaused(false); }}>
    <Icon size={16} aria-hidden="true" />
    <span className="ui-toast-text">{item.text}</span>
    {item.action && (item.action.href
      ? <a className="ui-toast-action" href={item.action.href} onClick={follow}>{item.action.label}</a>
      : <button type="button" className="ui-toast-action" onClick={follow}>{item.action.label}</button>)}
    <button type="button" className="ui-toast-close" aria-label="알림 닫기" onClick={() => dismissToast(item.id)}><X size={14} /></button>
  </div>;
}

/** toast()로 띄운 알림을 그리는 자리. 앱에 한 번만 둔다. 마우스나 키보드 초점이 올라가 있는 동안은 닫지 않는다. */
export function ToastLayer() {
  const shown = useSyncExternalStore(subscribe, snapshot, snapshot);
  useEffect(() => {
    layers += 1;
    return () => {
      layers -= 1;
      if (!layers && items.length) { items = []; emit(); }
    };
  }, []);
  if (typeof document === 'undefined') return null;
  return createPortal(<div className="ui-toasts">
    {shown.map(item => <ToastItem key={item.id} item={item} />)}
  </div>, document.body);
}
