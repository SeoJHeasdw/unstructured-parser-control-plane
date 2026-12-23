import { LoadBar } from '../ui';
import type { useSources } from './useSources';

/** 업무 자료 목록을 읽는 중이거나, 새 파일을 색인하는 동안의 진행 막대. */
export function SourceProgress({catalog, compact}: {catalog: Pick<ReturnType<typeof useSources>, 'loaded' | 'sync' | 'error' | 'sources'>; compact?: boolean}) {
  const {sync, loaded, error} = catalog;
  if (sync) return sync.total ? <LoadBar compact={compact} label={catalog.sources.length ? '새로 바뀐 파일을 읽는 중입니다. 읽은 자료부터 보입니다.' : '업무 자료를 처음 읽는 중입니다.'} done={sync.done} total={sync.total}/>
    : <LoadBar compact={compact} label="업무 자료 폴더를 확인하는 중입니다."/>;
  if (!loaded && !error) return <LoadBar compact={compact} label="업무 자료 목록을 불러오는 중입니다."/>;
  return null;
}
