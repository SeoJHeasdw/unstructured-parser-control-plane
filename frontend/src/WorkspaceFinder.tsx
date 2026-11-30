import { useEffect, useId, useRef, useState } from 'react';
import { ArrowDown, ArrowUp, CornerDownLeft, Search } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Modal } from './ui';

export type FinderItem = {
  key: string;
  label: string;
  description: string;
  group: string;
  alias?: string;
  icon: LucideIcon;
  current?: boolean;
  select: () => void;
};

function grouped(items: FinderItem[]) {
  const groups = new Map<string, FinderItem[]>();
  for (const item of items) groups.set(item.group, [...(groups.get(item.group) ?? []), item]);
  return [...groups].map(([name, members]) => ({ name, members }));
}

export function WorkspaceFinder({ items, onClose }: { items: FinderItem[]; onClose: () => void }) {
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();
  const terms = query.trim().toLocaleLowerCase().split(/\s+/);
  const groups = grouped(items.filter(item => {
    const text = `${item.label} ${item.group} ${item.description} ${item.alias ?? ''}`.toLocaleLowerCase();
    return terms.every(term => text.includes(term));
  }));
  const matches = groups.flatMap(group => group.members);
  const highlighted = matches[index];
  const optionId = (key: string) => `${listId}-${key}`;
  const highlightedKey = highlighted?.key;

  useEffect(() => {
    if (highlightedKey) document.getElementById(`${listId}-${highlightedKey}`)?.scrollIntoView?.({ block: 'nearest' });
  }, [highlightedKey, listId]);

  return <Modal open onClose={onClose} title="화면 찾기" initialFocus={input}
    footer={<div className="finder-keys"><span><kbd><ArrowUp size={12}/></kbd><kbd><ArrowDown size={12}/></kbd> 선택</span><span><kbd><CornerDownLeft size={12}/></kbd> 열기</span><span><kbd>Esc</kbd> 닫기</span></div>}>
    <div className="finder-search">
      <Search size={18} aria-hidden="true" />
      <input ref={input} value={query} autoComplete="off" spellCheck={false} placeholder="예: 파일 업로드, 청킹, 초기화" role="combobox" aria-label="화면 검색"
        aria-expanded="true" aria-controls={listId} aria-autocomplete="list" aria-activedescendant={highlighted && optionId(highlighted.key)}
        onChange={event => { setQuery(event.target.value); setIndex(0); }}
        onKeyDown={event => {
          if (!matches.length || event.nativeEvent.isComposing || event.keyCode === 229) return;
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            const direction = event.key === 'ArrowDown' ? 1 : -1;
            setIndex((index + direction + matches.length) % matches.length);
          } else if (event.key === 'Enter' && highlighted) {
            event.preventDefault();
            highlighted.select();
          }
        }} />
    </div>
    <div id={listId} role="listbox" aria-label="이동할 화면" className="finder-list">
      {groups.map((group, order) => <div key={group.name} className="finder-section" role="presentation">
        <div id={`${listId}-group-${order}`} className="finder-heading" aria-hidden="true">{group.name}</div>
        <div role="group" aria-labelledby={`${listId}-group-${order}`}>
          {group.members.map(item => {
            const position = matches.indexOf(item), Icon = item.icon, selected = position === index;
            // 마우스가 실제로 움직일 때만 선택을 옮긴다. 키보드 이동으로 목록이 스크롤돼 줄이 포인터 밑을 지나가도 선택이 튀지 않는다.
            return <div key={item.key} id={optionId(item.key)} role="option" aria-selected={selected} className="finder-option"
              onMouseMove={() => { if (!selected) setIndex(position); }} onMouseDown={event => event.preventDefault()} onClick={item.select}>
              <Icon size={16} strokeWidth={1.8} aria-hidden="true" />
              <span className="finder-label">{item.label}</span>
              <span className="finder-description">{item.description}</span>
              {item.current && <span className="finder-current">현재 화면</span>}
              <CornerDownLeft className="finder-enter" size={14} aria-hidden="true" />
            </div>;
          })}
        </div>
      </div>)}
    </div>
    {!matches.length && <p className="finder-empty" role="status">일치하는 화면이 없습니다. 다른 검색어를 입력해 보세요.</p>}
  </Modal>;
}
