import { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { toast } from '../ui';
import { getSync, rememberedName, runSync, savedAt } from './api';
import type { SyncState } from './api';
import './catalog.css';

/** 동기화가 원천 마스터에서 바꾼 것을 한 줄로. */
export function syncResult({master}: SyncState) {
  const changed = master && ([['새로 연결', master.linked], ['연결 해제', master.unlinked], ['사전으로 채움', master.filled]] as const)
    .filter(([, count]) => count).map(([label, count]) => label + ' ' + count.toLocaleString() + '행').join(', ');
  const updates = [master?.added && '용어 사전의 새 원천 ' + master.added.toLocaleString() + '행 추가',
    master?.changed && master.changed.toLocaleString() + '행 갱신' + (changed ? '(' + changed + ')' : '')].filter(Boolean).join(' · ');
  return '단어·용어 ID와 용어 연결을 맞췄습니다. ' + (updates ? '원천 마스터 ' + updates + '.' : '원천 마스터는 바뀐 행이 없습니다.')
    + (master?.deleted ? ' 원천 마스터에서 삭제한 원천 ' + master.deleted.toLocaleString() + '개는 되살리지 않았습니다. 관리자가 복원합니다.' : '')
    + (master?.no_system ? ' 시스템이 없는 원천 ' + master.no_system.toLocaleString() + '개는 더하지 않았습니다.' : '')
    + (master?.skipped ? ' 그 사이 바뀐 ' + master.skipped.toLocaleString() + '행은 다음 동기화에서 다시 맞춥니다.' : '');
}

/** 단어·용어 ID·용어 연결·원천 마스터를 승인된 사전에 맞추는 단추와 마지막으로 맞춘 때. watch가 바뀌면 상태를 다시 읽는다. */
export default function SyncControl({active, ready=true, disabled, watch, done, failed}: {
  active:boolean; ready?:boolean; disabled?:boolean; watch?:unknown; done:()=>void; failed:(message:string)=>void;
}) {
  const [sync, setSync] = useState<SyncState>();
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!active) return;
    let live = true;
    getSync().then(next => { if (live) setSync(next); }, () => {});
    return () => { live = false; };
  }, [active, watch]);
  async function run() {
    setBusy(true); failed('');
    try {
      const next = await runSync(rememberedName());
      setSync(next); toast(syncResult(next)); done();
    } catch (e) { failed((e as Error).message); }
    finally { setBusy(false); }
  }
  return <div className={'dict-sync' + (ready && (!sync?.synced || sync.stale) ? ' is-stale' : '')}>
    <span role="status" data-tip="단어·용어 ID, 용어 연결 현황, 원천 마스터를 승인된 사전에 마지막으로 맞춘 때입니다.">
      {sync?.synced ? (sync.stale ? '사전 변경 후 미반영, ' : '마지막 동기화 ') + savedAt(sync.synced) : '동기화 전'}{sync?.by && ', ' + sync.by}</span>
    <button className="button-secondary" disabled={busy || disabled || !ready} onClick={run}
      data-tip={ready ? '승인된 단어·용어·도메인을 기준으로 단어·용어 ID와 용어 연결 현황을 맞추고 원천 마스터의 매핑을 갱신합니다. 용어에만 있는 원천은 원천 마스터에 행으로 더합니다.' : '단어 또는 용어 사전을 먼저 등록하세요.'}>
      <RefreshCw size={14} className={busy ? 'ui-spin' : undefined}/>{busy ? '동기화 중…' : '동기화'}</button>
  </div>;
}
