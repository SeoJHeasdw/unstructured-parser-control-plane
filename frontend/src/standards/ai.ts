import { useEffect, useRef, useState } from 'react';
import { practice, json, send, RequestError } from './api';
import type { Entry, Kind } from './api';
import { sourcePath } from './governance';
import type { Hit } from './governance';
import './ai.css';

export const setupHint = practice ? '실습 사전에서는 AI 호출이 꺼져 있습니다. 일반 사전에서 사용할 수 있습니다.' : '생성 모델 미설정 · 사전 PC의 설정 → 모델 연결에서 등록하세요.';
export type Citation = Omit<Hit, 'body'> & { quote: string };
export type Answer = { answer: string; citations: Citation[]; searched: number };
export type Concept = { kind: Kind; name: string; definition: string; known: boolean; citation: Citation };
type Range = { offset: number; end: number; total: number };
export type Analysis = Range & { topic: string; summary: string; citation: Citation; concepts: Concept[] };
export type Relations = Range & { links: {left: Citation; right: Citation; reason: string}[] };
export type Option = { english: string; abbr: string; reason: string; used: string[] };
export type Opinion = { id: number; note: string; attention: boolean; comparison: Pick<Entry, 'name'|'abbr'|'description'|'domain'> | null };
export const ask = (domain: string, question: string) =>
  send<Answer>('/api/standards/ai/question', json('POST', { domain, question }));
export const analyze = (id: number, offset: number) =>
  send<Analysis>(sourcePath(id) + '/analysis?offset=' + offset, { method: 'POST' });
export const compare = (id: number, offset: number) =>
  send<Relations>(sourcePath(id) + '/relations?offset=' + offset, { method: 'POST' });
export const wordIdeas = (name: string, definition: string) =>
  send<{options: Option[]}>('/api/standards/ai/word', json('POST', { name, definition }));
export const inspect = (ids: number[], choice: ModelChoice = {}) =>
  send<{reviews: Opinion[]}>('/api/standards/ai/review', json('POST', { ids, ...choice }));
export type ModelChoice = {connection?:string; effort?:string};
export type ModelStatus = {configured:boolean; connections?:{key:string;label:string;model_id:string;reasoning:string}[]};
/** 도우미는 근거를 따져야 하므로, 연결에 추론 방식을 따로 정하지 않았으면 높음으로 묻는다. */
export function thorough(models:ModelStatus,choice:ModelChoice):ModelChoice {
  const selected=models.connections?.find(c=>c.key===choice.connection) ?? models.connections?.[0];
  return !choice.effort && selected?.reasoning==='auto' ? {...choice,effort:'high'} : choice;
}
export const modelStatus = () => send<ModelStatus>('/api/standards/ai/status');

export function useModelConfigured(active: boolean, refresh = 0) {
  return useModels(active,refresh).configured;
}

export function useModels(active:boolean,refresh=0) {
  const [models,setModels]=useState<ModelStatus>({configured:false});
  useEffect(() => {
    if (!active) return;
    let serial = 0;
    function check() {
      const current = ++serial;
      modelStatus().then(status => {
        if (current === serial) setModels(status);
      }, () => { if (current === serial) setModels({configured:false}); });
    }
    check();
    window.addEventListener('focus', check);
    return () => { serial++; window.removeEventListener('focus', check); };
  }, [active, refresh]);
  return models;
}

/** 추천한 유의어 한 쌍. similar·other_similar는 두 단어에 지금 적힌 유의어다(승인 요청은 양쪽에 서로를 더한다). */
export type SimilarPair = { line: number; word: string; similar: string[]; other_line: number; other: string; other_similar: string[]; reason: string };
export const similarWords = (lines: number[]) =>
  send<{pairs: SimilarPair[]; skipped: string[]; fingerprint: string}>('/api/standards/ai/similar', json('POST', { lines }));

export function useQueue<T>(scope: string, active = true) {
  const [items, setItems] = useState<Record<number,T | string>>({});
  const [progress, setProgress] = useState('');
  const [percent, setPercent] = useState<number>();
  const [stopping, setStopping] = useState(false);
  const current = useRef<{stop: boolean} | null>(null);
  useEffect(() => {
    setItems({}); setProgress(''); setPercent(undefined); setStopping(false);
    return () => {current.current = null;};
  }, [scope]);
  useEffect(() => {
    if (!active && current.current) current.current.stop = true;
  },[active]);
  async function run(ids: number[], size: number, request: (ids: number[]) => Promise<Record<number,T>>) {
    if (current.current || !ids.length) return;
    const job = {stop:false};
    current.current = job;
    setStopping(false);
    for (let i = 0; i < ids.length; i += size) {
      if (current.current !== job || job.stop) break;
      setProgress(i + ' / ' + ids.length + '건 완료');
      setPercent(Math.floor(i * 100 / ids.length));
      const part = ids.slice(i, i+size);
      let results: Record<number,T> = {};
      let message = '검토 의견을 받지 못했습니다. 다시 요청해 주세요.';
      try {results = await request(part);}
      catch (e) {
        message = (e as Error).message;
        if (!(e instanceof RequestError) || e.status !== 422) job.stop = true;
      }
      if (current.current === job) {
        const update = Object.fromEntries(part.map(id => [id, results[id] ?? message]));
        setItems(prev => ({...prev,...update}));
      }
    }
    if (current.current === job) {current.current = null; setProgress(''); setPercent(undefined); setStopping(false);}
  }
  function stop() {
    if (current.current) {current.current.stop = true; setStopping(true);}
  }
  return {items, run, progress, percent, stopping, stop};
}
