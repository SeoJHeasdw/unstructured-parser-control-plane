import { json, send, readBytes } from './api';
import type { Entry, Kind, Shape, PasteRequest } from './api';
import type { PageFind } from '../api/live';
import type { Worksheet } from '../compare/SourceViewer';
import type { FindQuery } from '../compare/textSearch';

export type Action = 'add' | 'edit' | 'delete';
export const actions = { add: '추가', edit: '수정', delete: '삭제' };
export const kinds = { words: '기본 단어', terms: '컬럼 용어' };
export type Receipt = { batch: number; count: number; counts: Partial<Record<Action, number>> };
type Proposal = PasteRequest & { base: string | null; saved_by: string; label: string; mode: Action | 'merge' | 'replace'; original?: string };
export const propose = (kind: Kind, request: Proposal) => send<Receipt>('/api/standards/dictionary/' + kind + '/proposals', json('POST', request));
type RequestInfo = { kind: Kind; author: string; label: string; submitted: string };
export type Batch = RequestInfo & { id: number; count: number; additions: number; edits: number; deletions: number; warnings: number };
export type Change = RequestInfo & {
  id: number; batch: number; action: Action; name: string; before: Entry | null; after: Entry | null; warnings: string[];
  status: 'pending' | 'approved' | 'rejected'; reviewer: string; decided: string; note: string; fingerprint: string | null;
};
export type Decision = { batch: number; ids?: number[]; all_pending?: number; decision: 'approved' | 'rejected'; reviewer: string; note: string };
export const getBatches = () => send<Batch[]>('/api/standards/batches');
export const getChanges = (params: URLSearchParams) => send<{total: number; items: Change[]}>('/api/standards/changes?' + params);
export function decide(key: string, request: Decision) {
  const options = json('POST', request);
  return send<{count: number}>('/api/standards/review', { ...options, headers: { ...options.headers, 'X-Standards-Key': key.trim() } });
}

export type Source = { folder: string; format: string; pages: number; links: number; id: number; title: string; domain: string; created: string; size: number; bytes: number; error: string };
export type Hit = { id: number; source: number; title: string; location: string; body: string };
type Registration = { id: number; duplicate: boolean; size: number; empty: number };
export type FolderNote = { domain: string; path: string; note: string };
export const sources = () => send<{sources: Source[]; folders: FolderNote[]; root?: string; root_setting?: string; connected: boolean}>('/api/standards/sources');
export const saveFolder = (domain: string, path: string, note: string) =>
  send<FolderNote>('/api/standards/folders', json('POST', {domain, path, note}));
export const removeFolder = (domain: string, path: string) =>
  send<{removed: number}>('/api/standards/folders?' + new URLSearchParams({domain, path}), {method: 'DELETE'});
export const note = (domain: string, title: string, text: string, folder = '') => send<Registration>('/api/standards/sources/note', json('POST', {domain, title, text, folder}));
export async function upload(domain: string, file: File, folder = '') {
  if (file.size > 50 * 1024 * 1024) throw new Error('파일 한 개당 50MB까지 올릴 수 있습니다.');
  return send<Registration>('/api/standards/sources/file?' + new URLSearchParams({ domain, folder, filename: file.name, allow_scan:'true' }), {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: await readBytes(file),
  });
}
export const evidence = (domain: string, q: string, source?: number) =>
  send<Hit[]>('/api/standards/evidence?' + new URLSearchParams({ domain, q, ...(source ? {source: String(source)} : {}) }));
type Name = {name: string; abbr: string; basis: string};
export type Column = Name & {line: number; schema: string; table: string; column: string; korean: string; sample: string; datatype: string; candidates: string[]; citation?: string; target?: SourceTarget; reviewed?: boolean; definition?: string};
export type Mapping = Shape & { rows: Column[] };
export type Advice = Name & { candidates: string[]; hits: Hit[]; suggestion: (Name & {reason: string; quote: string; id: number | null; inferred: boolean; definition: string}) | null };
export const mapColumns = (body: PasteRequest & {samples: boolean; table: string}) => send<Mapping>('/api/standards/columns', json('POST', body));
export const advice = (row: Column, domain: string, hint: string, korean: string, generate: boolean, allowInference = false) =>
  send<Advice>('/api/standards/advice', json('POST', {domain, column: row.column, table: [row.schema, row.table].filter(Boolean).join('.'),
    korean, hint, generate, allow_inference:generate && allowInference, datatype: row.datatype, sample: generate ? row.sample : ''}));

export type Draft = {source: number; definition: string; id: number; title: string; location: string; quote: string};
export const definition = (name: string, abbr: string, domain: string) =>
  send<Draft>('/api/standards/definition', json('POST', {name, abbr, domain}));

export type SourceTarget = {source: number; passage?: number; token?: string; quote?: string};
export type Preview = {item: Source; sheets: {name: string; rows: string[][]}[]; focus: Pick<Hit, 'location'|'body'> | null};
export type Related = Source & {saved: boolean; matches: {token: string; passage: number; location: string}[]};
export const sourcePath = (id: number) => '/api/standards/sources/' + id;
export const readSource = ({source, passage}: SourceTarget) => send<Preview>(sourcePath(source) + '/reader' + (passage ? '?passage=' + passage : ''));
export const sheetView = (source: number, sheet: string | undefined, cell: string) =>
  send<Worksheet>(sourcePath(source) + '/sheet?' + new URLSearchParams({...(sheet ? {sheet} : {}), cell}));
export const pageFind = (source: number, page: number, query: FindQuery, signal: AbortSignal) =>
  send<PageFind>(sourcePath(source) + '/pages/' + page + '/find?' + new URLSearchParams({text: query.text, ...(query.ignoreSpaces ? {ignore_spaces: 'true'} : {})}), {signal});
export const getLinks = (source: number, token = '') => send<Related[]>(sourcePath(source) + '/links?focus=' + encodeURIComponent(token.slice(0,200)));
export const saveLink = (source: number, target: number, enabled: boolean) =>
  send<{saved: boolean}>(sourcePath(source) + '/links', json('POST', {target, enabled}));
