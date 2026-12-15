import { useEffect, useRef } from 'react';
import { send } from './api';

type Versions = Record<'sources' | 'requests' | 'dictionary', number>;

export function useUpdates(active: boolean, topic: keyof Versions, changed: () => void) {
  const callback = useRef(changed);
  callback.current = changed;
  useEffect(() => {
    if (!active) return;
    let version: number | undefined;
    let live = true, pending = false;
    async function check() {
      if (pending || document.hidden) return;
      pending = true;
      try {
        const result = await send<Versions>('/api/standards/updates');
        if (!live || typeof result[topic] !== 'number') return;
        if (version !== undefined && version !== result[topic]) callback.current();
        version = result[topic];
      } catch {
        // 연결 복구 시 마지막으로 읽은 판과 비교한다.
      } finally { pending = false; }
    }
    check();
    const timer = window.setInterval(check, 10000);
    document.addEventListener('visibilitychange', check);
    return () => { live = false; window.clearInterval(timer); document.removeEventListener('visibilitychange', check); };
  }, [active,topic]);
}
