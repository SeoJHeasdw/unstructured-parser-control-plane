import { useUpdates } from './sync';
import { useCallback, useEffect, useState } from 'react';
import { sources } from './governance';
import type { FolderNote, Source } from './governance';

type Catalog = {sources: Source[]; folders: FolderNote[]; root?: string; connected: boolean};

export function useSources(active: boolean) {
  const [catalog, setCatalog] = useState<Catalog>({sources:[], folders:[], connected:false});
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState({retry:false});
  const reload = useCallback(() => setRefresh({retry:false}), []);
  useUpdates(active, 'sources', reload);
  useEffect(() => {
    if (!active) return;
    let live = true;
    sources(refresh.retry).then(result => {
      if (live) {if (Array.isArray(result.sources)) setCatalog({...result, folders: result.folders ?? []}); setError('');}
    }, e => {if (live) setError(e.message);});
    return () => {live = false;};
  }, [active, refresh]);
  const domains = Array.from(new Set([...catalog.sources.map(i => i.domain), ...catalog.folders.map(f => f.domain)]));
  return {...catalog, domains, error, reload, retry: () => setRefresh({retry:true})};
}
