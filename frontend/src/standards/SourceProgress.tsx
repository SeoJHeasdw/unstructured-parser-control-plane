import { LoadBar } from '../ui';
import type { SyncProgress } from './governance';
import type { useSources } from './useSources';

/** 업무 자료 목록을 읽는 중이거나, 새 파일을 색인하는 동안의 진행 막대. */
export function SourceProgress({catalog, compact}: {catalog: Pick<ReturnType<typeof useSources>, 'loaded' | 'sync' | 'error' | 'sources'> & {last?: SyncProgress}; compact?: boolean}) {
  const {sync, last, loaded, error} = catalog;
  if (sync) return sync.total ? <LoadBar compact={compact} label={catalog.sources.length ? '새로 바뀐 파일을 읽는 중입니다. 읽은 자료부터 보입니다.' : '업무 자료를 처음 읽는 중입니다.'} done={sync.done} total={sync.total}/>
    : <LoadBar compact={compact} label="업무 자료 폴더를 확인하는 중입니다."/>;
  if (!loaded && !error) return <LoadBar compact={compact} label="업무 자료 목록을 불러오는 중입니다."/>;
  if (last?.unread_count) return <p className="std-note is-warn" role="status">읽지 못한 폴더 {last.unread_count.toLocaleString()}곳({last.unread?.slice(0,3).map(path => path || '기준 폴더').join(', ')}{last.unread_count > 3 && ' 외'}).
    그 폴더의 자료와 연결은 지우지 않고 전에 읽은 그대로 두었습니다. 폴더 권한과 네트워크를 확인하고 새로 읽으세요.</p>;
  if (last?.full) return <p className="std-note is-warn" role="status">업무 자료가 너무 많아 앞부분만 읽었습니다. 기준 폴더에서 쓰지 않는 자료를 옮기세요.</p>;
  return null;
}
