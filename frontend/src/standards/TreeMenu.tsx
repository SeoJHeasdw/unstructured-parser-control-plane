import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { createPortal } from 'react-dom';

export type MenuItem = {label: string; icon?: ReactNode; run: () => void};
export type MenuAt = {x: number; y: number; title: string; items: MenuItem[]};

/** 폴더 오른쪽 클릭(또는 메뉴 키) 메뉴. 화살표로 고르고 Enter로 실행, Esc·바깥 클릭으로 닫는다. */
export default function TreeMenu({menu, close}: {menu: MenuAt; close: () => void}) {
  const ref = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState({left: menu.x, top: menu.y});
  useLayoutEffect(() => {
    const box = ref.current?.getBoundingClientRect();
    if (box) setPlace({left: Math.max(4, Math.min(menu.x, window.innerWidth - box.width - 4)), top: Math.max(4, Math.min(menu.y, window.innerHeight - box.height - 4))});
    ref.current?.querySelector<HTMLElement>('button')?.focus({preventScroll: true});
  }, [menu]);
  useEffect(() => {
    const away = (event: Event) => {if (!ref.current?.contains(event.target as Node)) close();};
    document.addEventListener('mousedown', away);
    window.addEventListener('resize', close);
    window.addEventListener('scroll', close, true);
    return () => {
      document.removeEventListener('mousedown', away);
      window.removeEventListener('resize', close);
      window.removeEventListener('scroll', close, true);
    };
  }, [close]);
  function keys(event: KeyboardEvent) {
    const buttons = [...(ref.current?.querySelectorAll<HTMLButtonElement>('button') ?? [])];
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === 'Escape' || event.key === 'Tab') {event.preventDefault(); event.stopPropagation(); close();}
    else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      buttons[(at + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length]?.focus();
    }
  }
  return createPortal(<div ref={ref} className="tree-menu" role="menu" aria-label={menu.title} style={place} onKeyDown={keys}
    onContextMenu={event => event.preventDefault()}>
    <small>{menu.title}</small>
    {menu.items.map(item => <button key={item.label} type="button" role="menuitem" onClick={() => {close(); item.run();}}>{item.icon}{item.label}</button>)}
  </div>, document.body);
}
