import { memo } from 'react';
import type { ReactNode } from 'react';

/** 한 번 연 화면을 숨겨 둔다. 숨은 동안에는 셸이 다시 그려도 그 화면을 다시 계산하지 않는다. */
export const Held = memo(function Held({active, children}: {active: boolean; children: ReactNode}) {
  return <div hidden={!active}>{children}</div>;
}, (before, after) => !before.active && !after.active);
