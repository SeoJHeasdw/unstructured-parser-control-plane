import type { Choices } from './columnFilters';
import { json, send, readBytes, sendBytes, standardsUrl } from './api';
import type { Entry, Kind, Report, PasteRequest } from './api';
import type { PageFind } from '../api/live';
import type { Worksheet } from '../compare/SourceViewer';
import type { FindQuery } from '../compare/textSearch';

export type Action = 'add' | 'edit' | 'delete' | 'restore';
export const actions = { add: '추가', edit: '수정', delete: '삭제', restore: '복원' };
export const kinds = { words: '단어', terms: '용어', domains: '도메인' };
export type Receipt = { batch: number; count: number; counts: Partial<Record<Action, number>> };
type Proposal = PasteRequest & { base: string | null; saved_by: string; label: string; mode: Exclude<Action,'restore'> | 'merge' | 'replace'; original?: string; original_line?: number; prefixes?: Record<number,string> };
export const propose = (kind: Kind, request: Proposal) => send<Receipt>('/api/standards/dictionary/' + kind + '/proposals', json('POST', request));
type RequestInfo = { kind: Kind; author: string; label: string; submitted: string };
export type Batch = RequestInfo & { id: number; count: number; additions: number; edits: number; deletions: number; warnings: number };
export type Change = RequestInfo & {
  id: number; batch: number; linked_terms?: number; action: Action; name: string; before: Entry | null; after: Entry | null; warnings: string[];
  submitted_entry?: Entry; submitted_warnings?: string[];
  mapping?: Pick<Column, 'column'|'line'|'system'|'table'|'datatype'|'korean'|'basis'>;
  compare?: {relation: string; name: string; abbr: string; domain: string; id: string; sources: number; line: number}[];
  status: 'pending' | 'approved' | 'rejected'; reviewer: string; decided: string; note: string; fingerprint: string | null;
  /** undone: 이 변경을 되돌린 요청 번호, cascade: 따라 바뀐 항목이면 원래 단어·도메인 변경의 요청 번호 */
  undone?: number | null; cascade?: number | null;
};
export type ImpactRow = {before: Entry; after: Entry; group: string};
export type Corrections = Record<number, Record<string, string>>;
/** cautions: 함께 바뀌는 용어의 영문명이 다른 용어와 같아지는 곳 */
export type Impact = {cautions?: string[]; corrected?: Record<number, {after:Entry; warnings:string[]}>; version: string; versions?: Partial<Record<Kind,string>>; choices: Record<string, string[]>; terms: ImpactRow[]; domains: ImpactRow[]};
export type Decision = { corrections?: Corrections; impact?: string; replacements?: Record<number, string>; batch: number; ids?: number[]; all_pending?: number; decision: 'approved' | 'rejected'; reviewer: string; note: string };
export const getImpact = (body: Pick<Decision,'batch'|'ids'|'all_pending'|'corrections'>) => send<Impact>('/api/standards/review/impact', json('POST', body));
export const getBatches = () => send<Batch[]>('/api/standards/batches');
export const getChanges = (params: URLSearchParams) => send<{total: number; items: Change[]}>('/api/standards/changes?' + params);
export const getChangeChoices = (params: URLSearchParams, facet: string, valueQuery: string) =>
  send<Choices>('/api/standards/changes?' + new URLSearchParams([...params, ['facet', facet], ['value_q', valueQuery]]));
export function decide(key: string, request: Decision) {
  const options = json('POST', request);
  return send<{count: number}>('/api/standards/review', { ...options, headers: { ...options.headers, 'X-Standards-Key': key.trim() } });
}

/** kept: 그 뒤에 다시 바뀌어 그대로 두는 칸, blocked: 되돌리지 않는 까닭 */
export type UndoItem = {id: number; name: string; action: Exclude<Action,'add'>; before: Entry | null; after: Entry | null; kept: string[]; notes: string[]; blocked: string};
/** whole: 같은 요청에서 되돌릴 수 있는 이력 수 */
export type Undo = {batch: number; kind: Kind; whole: number; ready: number; held: number; items: UndoItem[]; blocked: UndoItem[]; impact: Impact; error: string; version: string};
export type Undone = {batch: number; count: number; held: number; terms: number; domains: number};
export const previewUndo = (change: number, whole: boolean) => send<Undo>('/api/standards/undo/preview', json('POST', {change, whole}));
export function applyUndo(key: string, body: {change: number; whole: boolean; version: string; replacements: Record<number,string>; reviewer: string; note: string}) {
  const options = json('POST', body);
  return send<Undone>('/api/standards/undo', {...options, headers: {...options.headers, 'X-Standards-Key': key.trim()}});
}

export const moveSource = (id: number, domain: string, folder: string) =>
  send<{id: number; path: string; moved: boolean}>('/api/standards/sources/' + id + '/move', json('POST', {domain, folder}));
export const copySource = (id: number, domain: string, folder: string) =>
  send<{id: number; path: string}>('/api/standards/sources/' + id + '/copy', json('POST', {domain, folder}));
export const moveFolder = (domain: string, path: string, to_domain: string, to_path: string) =>
  send<{domain: string; path: string; moved: boolean}>('/api/standards/folders/move', json('POST', {domain, path, to_domain, to_path}));
export const removeSource = (id: number, digest?: string) => send<{removed: number}>('/api/standards/sources/' + id + (digest ? '?digest=' + encodeURIComponent(digest) : ''), {method: 'DELETE'});

export type Source = { digest?: string; folder: string; format: string; pages: number; links: number; id: number; title: string; domain: string; created: string; size: number; bytes: number; error: string };
export type Hit = { id: number; source: number; title: string; location: string; body: string };
type Registration = { id: number; duplicate: boolean; size: number; empty: number; error?: string };
export type FolderNote = { domain: string; path: string; note: string };
/** unread: 이번에 읽지 못한 폴더(앞 20개), full: 자료가 너무 많아 앞부분만 읽음 */
export type SyncProgress = {running: boolean; stage: string; done: number; total: number; unread?: string[]; unread_count?: number; full?: boolean};
export const sources = (retryErrors = false, scan = true) => send<{sources: Source[]; folders: FolderNote[]; root?: string; root_setting?: string; connected: boolean; sync?: SyncProgress}>(
  '/api/standards/sources' + (retryErrors ? '?retry_errors=true' : scan ? '' : '?scan=false'));
export const sourcesProgress = () => send<SyncProgress>('/api/standards/sources/progress');
export const trashFolder = (domain: string, path: string, sources: number[]) =>
  send<{removed: number; trash: string}>('/api/standards/folders/trash', json('POST', {domain, path, sources}));
export const saveFolder = (domain: string, path: string, note: string | null) =>
  send<FolderNote>('/api/standards/folders', json('POST', {domain, path, note}));
export const note = (domain: string, title: string, text: string, folder = '') => send<Registration>('/api/standards/sources/note', json('POST', {domain, title, text, folder}));
export async function upload(domain: string, file: File, folder = '', report?: Report) {
  const url = '/api/standards/sources/file?' + new URLSearchParams({ domain, folder, filename: file.name });
  const response = await sendBytes(url, await readBytes(file,report), report);
  const result = await response?.json().catch(() => null);
  if (!response?.ok || !result) throw new Error(typeof result?.detail === 'string' ? result.detail : '파일 전송에 실패했습니다. 서버 연결을 확인하세요.');
  return result as Registration;
}
export const evidence = (domain: string, q: string, source?: number) =>
  send<Hit[]>('/api/standards/evidence?' + new URLSearchParams({ domain, q, ...(source ? {source: String(source)} : {}) }));
type Name = {name: string; abbr: string; basis: string};
export type Column = Name & {source?: number; line: number; system?: string; table: string; column: string; korean: string; sample: string; datatype: string; candidates: string[]; citation?: string; target?: SourceTarget; reviewed?: boolean; definition?: string};
export type Advice = Name & { candidates: string[]; hits: Hit[]; suggestion: (Name & {reason: string; quote: string; id: number | null; inferred: boolean; inference?:string; definition: string}) | null };
export const advice = (row: Column, domain: string, hint: string, korean: string, generate: boolean, allowInference = false) =>
  send<Advice>('/api/standards/advice', json('POST', {domain, source:row.source, column: row.column, system: row.system, table:row.table,
    korean, hint, generate, allow_inference:generate && allowInference, allow_name:generate && allowInference && !row.sample, datatype: row.datatype, sample: generate ? row.sample : ''}));

export type Draft = {source: number; definition: string; id: number; title: string; location: string; quote: string};
export const definition = (name: string, abbr: string, domain: string) =>
  send<Draft>('/api/standards/definition', json('POST', {name, abbr, domain}));

export type SourceTarget = {source: number; passage?: number; token?: string; quote?: string};
export type Preview = {item: Source; recovered?: boolean; sheets: {name: string; rows: string[][]}[]; focus: Pick<Hit, 'location'|'body'> | null};
export type Related = Source & {saved: boolean; matches: {token: string; passage: number; location: string; origin_location?: string}[]};
export const sourcePath = (id: number) => standardsUrl('/api/standards/sources/' + id);
export const readSource = ({source, passage}: SourceTarget) => send<Preview>(sourcePath(source) + '/reader' + (passage ? '?passage=' + passage : ''));
export const sheetView = (source: number, sheet: string | undefined, cell: string) =>
  send<Worksheet>(sourcePath(source) + '/sheet?' + new URLSearchParams({...(sheet ? {sheet} : {}), cell}));
export const pageFind = (source: number, page: number, query: FindQuery, signal: AbortSignal) =>
  send<PageFind>(sourcePath(source) + '/pages/' + page + '/find?' + new URLSearchParams({text: query.text, ...(query.ignoreSpaces ? {ignore_spaces: 'true'} : {})}), {signal});
export const getLinks = (source: number, token = '') => send<Related[]>(sourcePath(source) + '/links?focus=' + encodeURIComponent(token.slice(0,200)));
export const saveLink = (source: number, target: number, enabled: boolean) =>
  send<{saved: boolean}>(sourcePath(source) + '/links', json('POST', {target, enabled}));
