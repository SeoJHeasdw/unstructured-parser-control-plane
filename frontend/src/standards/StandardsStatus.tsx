import { useCallback, useEffect, useState } from 'react';
import { Sparkles } from 'lucide-react';
import { practice } from './api';
import { modelStatus, setupHint } from './ai';
import { getBatches } from './governance';
import { useUpdates } from './sync';

/** 승인 대기 항목 수. active가 될 때 읽고, active인 동안 요청 판이 바뀌면 다시 읽는다. 문서 처리 화면에서는 서버에 묻지 않는다. */
export function usePendingCount(active: boolean) {
  const [count, setCount] = useState<number>();
  const read = useCallback(() => {
    getBatches().then(rows => { if (Array.isArray(rows)) setCount(rows.reduce((sum, row) => sum + row.count, 0)); }, () => {});
  }, []);
  useEffect(() => { if (active) read(); }, [active, read]);
  useUpdates(active, 'requests', read);
  return count;
}

/** 사이드바 '승인 관리' 옆 대기 건수. 0건이면 그리지 않는다. */
export function PendingBadge({ active }: { active: boolean }) {
  const count = usePendingCount(active);
  if (!count) return null;
  const text = count > 999 ? '999+' : count.toLocaleString();
  return <span className="std-nav-count" aria-label={'승인 대기 ' + count.toLocaleString() + '건'} data-tip={'승인 대기 ' + count.toLocaleString() + '건'} data-tip-side="right">{text}</span>;
}

/** 생성 모델이 없을 때 상단 바에 한 번만 알린다. 각 화면의 AI 버튼은 꺼 두고 이유는 버튼 툴팁으로 보인다. */
export function AiStatus({ newTab = true }: { newTab?: boolean }) {
  const [configured, setConfigured] = useState<boolean>();
  useEffect(() => {
    let live = true;
    const check = () => modelStatus().then(status => { if (live) setConfigured(status.configured); }, () => { if (live) setConfigured(false); });
    check();
    window.addEventListener('focus', check);
    return () => { live = false; window.removeEventListener('focus', check); };
  }, []);
  if (configured !== false) return null;
  const body = <><Sparkles size={14} aria-hidden="true" />AI 꺼짐</>;
  const tip = 'AI 꺼짐 · ' + setupHint;
  if (practice) return <span className="std-ai-off" tabIndex={0} aria-label={tip} data-tip={tip}>{body}</span>;
  return <a className="std-ai-off" href="/?view=models&tab=chat" aria-label={tip} data-tip={tip}
    {...newTab ? { target: '_blank', rel: 'noreferrer' } : {}}>{body}</a>;
}
