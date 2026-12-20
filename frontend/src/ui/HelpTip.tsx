import type { ReactNode } from 'react';
import { CircleHelp } from 'lucide-react';
import './ui.css';

/**
 * 늘 펼쳐 둘 필요 없는 설명을 작은 아이콘 뒤로 옮긴다. 마우스를 올리거나 Tab으로 초점이 오면 공통 툴팁으로 보인다.
 * 상태·경고·주 버튼 이름처럼 놓치면 안 되는 글은 숨기지 않는다(툴팁은 터치 화면에서 뜨지 않는다).
 */
export function HelpTip({ text, icon, children, side }: { text: string; icon?: ReactNode; children?: ReactNode; side?: 'top' | 'bottom' | 'left' | 'right' }) {
  return <span className={'ui-help' + (children ? ' has-label' : '')} tabIndex={0} role="img" aria-label={text} data-tip={text} data-tip-side={side}>
    {icon ?? <CircleHelp size={15} aria-hidden="true" />}{children}
  </span>;
}
