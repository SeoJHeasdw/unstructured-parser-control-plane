import { useUpdates } from './sync';
import { useCallback, useEffect, useState } from 'react';
import { sources, sourcesProgress } from './governance';
import type { FolderNote, Source, SyncProgress } from './governance';

type Catalog = {sources: Source[]; folders: FolderNote[]; root?: string; connected: boolean};
/** 폴더 확인이 끝나지 않았을 때 진행을 묻는 간격. */
const POLL_MS = 1000;

/** 업무 자료 목록. 폴더 확인이 길어지면 지금 색인의 목록을 먼저 보이고, 끝나면 다시 읽는다. sync는 도는 동안만 있다. */
export function useSources(active: boolean) {
  const [catalog, setCatalog] = useState<Catalog>({sources:[], folders:[], connected:false});
  const [loaded, setLoaded] = useState(false);
  const [sync, setSync] = useState<SyncProgress>();
  const [last, setLast] = useState<SyncProgress>();
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState({retry:false, scan:true});
  const reload = useCallback(() => setRefresh({retry:false, scan:true}), []);
  // 색인이 바뀐 것이므로 폴더는 다시 훑지 않는다.
  const reread = useCallback(() => setRefresh({retry:false, scan:false}), []);
  useUpdates(active, 'sources', reread);
  useEffect(() => {
    if (!active) return;
    let live = true, timer: number | undefined;
    async function read(retry: boolean, scan: boolean) {
      const result = await sources(retry, scan);
      if (!live) return;
      if (Array.isArray(result.sources)) setCatalog({...result, folders: result.folders ?? []});
      setLoaded(true); setError('');
      follow(result.sync);
    }
    function follow(state?: SyncProgress) {
      setSync(state?.running ? state : undefined);
      if (state) setLast(state.running ? undefined : state);
      if (state?.running) timer = window.setTimeout(poll, POLL_MS);
    }
    function poll() {
      sourcesProgress().then(state => {
        if (!live) return;
        if (state.running) follow(state);
        else read(false, false).catch(fail);
      }, () => { if (live) timer = window.setTimeout(poll, POLL_MS * 3); });
    }
    function fail(e: Error) { if (live) { setError(e.message); setSync(undefined); } }
    read(refresh.retry, refresh.scan).catch(fail);
    return () => { live = false; window.clearTimeout(timer); };
  }, [active, refresh]);
  const domains = Array.from(new Set([...catalog.sources.map(i => i.domain), ...catalog.folders.map(f => f.domain)]));
  return {...catalog, domains, loaded, sync, last, error, reload, retry: () => setRefresh({retry:true, scan:true})};
}

/** 업무 자료 색인을 기다리는 동안의 진행. 돌고 있지 않으면 없다. */
export function useSyncProgress(waiting: boolean) {
  const [state, setState] = useState<SyncProgress>();
  useEffect(() => {
    if (!waiting) return;
    let live = true;
    const timer = window.setInterval(() => {
      sourcesProgress().then(next => { if (live) setState(next); }, () => {});
    }, POLL_MS);
    return () => { live = false; window.clearInterval(timer); setState(undefined); };
  }, [waiting]);
  return state?.running ? state : undefined;
}
