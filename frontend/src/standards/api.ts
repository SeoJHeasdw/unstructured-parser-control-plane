import type { Choices } from './columnFilters';
export const practice = new URLSearchParams(window.location.search).get('practice') === '1';
export function standardsUrl(url: string) {
  const root = '/api/standards/';
  if (!practice || !url.startsWith(root) || url.startsWith(root + 'practice/')) return url;
  return root + 'practice/' + url.slice(root.length);
}
export type Kind = 'words' | 'terms' | 'domains';
export type Origin = {system: string; schema?: string; table: string; column: string};
/** 서버의 source_path와 같은 글. 스키마가 있으면 네 칸이고, 시스템이 비면 앞의 점을 남긴다. */
export const sourcePathText = (row: Origin) => row.schema ? [row.system,row.schema,row.table,row.column].join('.') :
  [row.system,row.table,row.column].filter(Boolean).join('.');
export type Cleanup = {line: number; before: string; prefix: string; after: string};
export type FieldDef = { key: string; label: string; required: boolean };
export type Columns = Record<string, number | null>;
/** 붙여 넣은 표를 서버가 읽은 모양. 표준 용어 사전 전체 검사처럼 붙여넣기가 없으면 null이다. */
export type Shape = { headers: string[] | null; has_header: boolean | null; header_line?: number | null; columns: Columns | null; fields: FieldDef[] };
export type Issue = { line: number; code: string; name: string; detail: string };
export type DictionarySummary = {
  kind: Kind; label: string; saved_at: string | null; saved_by?: string; saved_from?: string; count: number; deleted?: number; fingerprint: string; headers: string[]; columns: Columns;
  issue_counts: Record<string, number>; issue_labels: Record<string, string>; issues: Issue[];
};
export type DictionaryState = Record<Kind, DictionarySummary | null> & {
  practice_available?: boolean; fields: Record<Kind, FieldDef[]>; labels: Record<Kind, string>; issue_labels: Record<string, string>;
};
/** systems·usage는 계산 열이다(단어는 마지막 동기화 값, 용어의 systems는 원천에서 바로). deleted는 DEL_YN(Y면 삭제).
 *  단어의 id는 승인할 때마다 줄 순서로 다시 매긴다. usage_terms는 연결된 용어 이름 앞 3개, similar_pending은 승인 대기 중인 유의어다. */
export type Entry = {
  name: string; abbr: string; line: number; id?: string;
  classifier?: string; sources?: Origin[]; checks?: string[]; parts?: Entry[]; standard?: Entry | null;
  english?: string; synonyms?: string[]; similar?: string[]; forbidden?: string[]; domain?: string; description?: string; words?: string;
  note?: string; deleted?: string; format?: string; type?: string; length?: string; systems?: string; usage?: number;
  usage_terms?: string[]; similar_pending?: string[];
};
export type Preview = Shape & DictionarySummary & { blocking_error?: string | null; sample: Entry[]; cleanups?: Cleanup[] };
export type Removed = '' | 'include' | 'only';
/** master는 방금 한 동기화가 원천 마스터에서 바꾼 행 수. */
export type SyncState = { synced: string | null; by: string; stale: boolean;
  master?: { linked: number; unlinked: number; filled: number; changed: number; schema_check?: number; skipped?: number } };
export type Piece = { text: string; kind: 'word' | 'synonym' | 'forbidden' | 'digits' | 'unknown'; name: string; abbr: string };
export type TermRef = { sources?: string[]; id?: string; name: string; abbr: string; domain: string };
export type NameRow = {
  line: number; name: string; given: string; given_source: 'input' | 'terms' | null; abbr: string; standard_name: string; length: number;
  pieces: Piece[]; options: { abbr: string; pieces: Piece[] }[]; codes: string[]; term: TermRef | null; duplicate_of?: number[];
};
type Versions = Record<'words'|'terms', string | null> & { domains?: string | null };
/** 사전에 없는 말. 이어진 말은 경계를 알 수 없어 한 후보다. names는 앞 5개, lines는 앞 50개. */
export type NewWord = { text: string; count: number; names: string[]; lines: number[] };
export type NameResult = Shape & {
  rows: NameRow[]; counts: Record<string, number>; new_words: NewWord[]; max_length: number; code_labels: Record<string, string>;
  needs_person: string[]; warnings: string[]; dictionary: Versions;
};
export type Candidate = { name: string; pieces: Piece[]; term: TermRef | null; evidence: 'term_abbr' | 'term_name' | 'words' | 'partial' };
export type ColumnStatus = 'term' | 'words' | 'partial' | 'unknown' | 'ambiguous' | 'empty';
export type ColumnRow = { line: number; column: string; normalized: string; pieces: Piece[]; candidates: Candidate[]; codes: string[]; status: ColumnStatus };
export type ColumnResult = Shape & { rows: ColumnRow[]; counts: Record<string, number>; code_labels: Record<string, string>; dictionary: Versions };
export type PasteRequest = { text: string; has_header?: boolean | null; columns?: Columns | null };
export type FillKey = 'words' | 'length' | 'word_ids' | 'word_definitions';
/** 용어 사전 한 줄의 점검. fill은 비어 있던 칸에 채울 값(단어를 확정한 줄만). */
export type TermRow = {
  line: number; name: string; standard_name: string; words_given: string; pieces: Piece[]; words: string; length_given: string; length: number;
  abbr_given: string; abbr: string; abbr_diff: { word: string; given: string; expected: string }[]; english_given: string; english: string;
  word_ids: string; word_definitions: string; fill: Partial<Record<FillKey, string | number>>; codes: string[]; notes: string[];
  status: 'ok' | 'person' | 'warn' | 'empty';
};
export type TermResult = Shape & {
  rows: TermRow[]; counts: Record<string, number>; new_words: NewWord[]; code_labels: Record<string, string>;
  needs_person: string[]; warnings: string[]; fills: FillKey[]; max_length: number; dictionary: Versions;
};
export type TermRequest = PasteRequest & { max_length?: number };

export class RequestError extends Error {
  constructor(message: string, readonly status: number, readonly detail?: unknown) { super(message); }
}

export async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(standardsUrl(url), init).catch(() => null);
  if (!response) throw new Error('로컬 서버에 연결하지 못했습니다.');
  const body = await response.json().catch(() => null) as (T & { detail?: unknown }) | null;
  if (!response.ok) {
    const detail = body?.detail;
    const problem = detail && typeof detail === 'object' && 'message' in detail ? String(detail.message) : '';
    throw new RequestError(typeof detail === 'string' ? detail : Array.isArray(detail) ? '입력 값을 확인해 주세요.' : problem || `HTTP ${response.status}`, response.status, detail);
  }
  if (body === null) throw new Error('응답 형식을 확인할 수 없습니다.');
  return body;
}
export const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export const getDictionary = () => send<DictionaryState>('/api/standards/dictionary');
const entryParams = (q: string, system: string, columnFilter: string, deleted: Removed = '') =>
  new URLSearchParams({ q, ...(system === '?' ? {incomplete:'true'} : system ? {system} : {}), ...(columnFilter ? {column_filter:columnFilter} : {}),
    ...(deleted ? {deleted} : {}) });
export type EntryPage = { total: number; matched: number; deleted?: number; entries: Entry[]; systems?: Record<string,number>; incomplete?: number; sync?: SyncState };
export const getEntries = (kind: Kind, q: string, offset = 0, limit = 200, system = '', columnFilter = '', deleted: Removed = '', signal?: AbortSignal) =>
  send<EntryPage>(`/api/standards/dictionary/${kind}/entries?${new URLSearchParams({ ...Object.fromEntries(entryParams(q, system, columnFilter, deleted)), offset: String(offset), limit: String(limit) })}`, {signal});
export const getEntryChoices = (kind: Kind, q: string, system: string, columnFilter: string, facet: string, valueQuery: string, deleted: Removed = '') =>
  send<Choices>(`/api/standards/dictionary/${kind}/entries?${new URLSearchParams({ ...Object.fromEntries(entryParams(q, system, columnFilter, deleted)), facet, value_q: valueQuery })}`);
export const getSync = () => send<SyncState>('/api/standards/dictionary/sync');
export const runSync = (by: string) => send<SyncState>('/api/standards/dictionary/sync?' + new URLSearchParams({by}), {method: 'POST'});
export function restoreEntries(kind: Kind, key: string, body: {lines: number[]; reviewer: string; note: string}) {
  const options = json('POST', body);
  return send<{count: number; fingerprint: string}>(`/api/standards/dictionary/${kind}/restore`, {...options, headers: {...options.headers, 'X-Standards-Key': key.trim()}});
}
export const previewDictionary = (kind: Kind, request: PasteRequest) => send<Preview>(`/api/standards/dictionary/${kind}/preview`, json('POST', request));
const USER_KEY = practice ? 'docops.practice.user' : 'docops.standards.user';
/** 사전을 저장한 사람으로 남길 이름. 이 브라우저에만 기억한다. */
export function rememberedName() {
  try { return localStorage.getItem(USER_KEY) ?? ''; } catch { return ''; }
}
export function rememberName(name: string) {
  try { localStorage.setItem(USER_KEY, name.trim()); } catch { }
}
export const abbreviate = (request: PasteRequest & { source?: 'paste' | 'terms'; max_length?: number }) => send<NameResult>('/api/standards/abbreviate', json('POST', request));
export const interpret = (request: PasteRequest) => send<ColumnResult>('/api/standards/interpret', json('POST', request));
/** 올린 xlsx·csv의 시트마다 붙여넣기와 같은 글. lines는 Excel 행 수(칸 안 줄바꿈은 세지 않음). */
export type SheetFile = { filename: string; sheets: { name: string; hidden: boolean; lines: number; text: string }[]; selected: number };

export type Progress = {stage: string; percent?: number};
export type Report = (value: Progress) => void;

export function readBytes(file: File, report?: Report) {
  return new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader();
    report?.({stage:'파일 읽는 중',percent:0});
    reader.onprogress = e => { if (e.total) report?.({stage:'파일 읽는 중',percent:Math.floor(e.loaded*100/e.total)}); };
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file);
  });
}

const BLOCKED = '보안 프로그램이 막았을 수 있습니다. 서버 폴더에서 고르거나 Excel에서 복사해 붙여 넣어 주세요.';

/** 고객사 보안 프로그램이 브라우저의 multipart 파일 전송을 막고, 파일 바이트를 본문 그대로 보내는 것은 통과시킨다. */
export async function sendBytes(url: string, data: ArrayBuffer, report?: Report): Promise<Response | null> {
  const endpoint = standardsUrl(url);
  const headers = {'Content-Type': 'application/octet-stream'};
  if (!report || data.byteLength < 65536) {
    report?.({stage:'파일 전송 및 서버 처리 중'});
    return fetch(endpoint, {method:'POST', headers, body:data}).catch(() => null);
  }
  return new Promise(resolve => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST',endpoint);
    xhr.setRequestHeader('Content-Type',headers['Content-Type']);
    xhr.upload.onprogress = e => report({stage:'파일 전송 중',percent:Math.floor(100*e.loaded/(e.total || data.byteLength))});
    xhr.upload.onload = () => report({stage:'전송 100% · 서버에서 표 읽는 중'});
    xhr.onerror = xhr.onabort = xhr.ontimeout = () => resolve(null);
    xhr.onload = () => resolve(new Response(xhr.responseText,{status:xhr.status,headers:{'Content-Type':xhr.getResponseHeader('Content-Type') || ''}}));
    report({stage:'파일 전송 중', percent:0});
    xhr.send(data);
  });
}

export async function readSheetFile(file: File, report?: Report) {
  let data: ArrayBuffer;
  try {
    data = await readBytes(file,report);
  } catch {
    throw new Error(`브라우저가 이 파일을 읽지 못했습니다(보내기 전). ${BLOCKED}`);
  }
  const params=new URLSearchParams({filename:file.name});
  let timer:number | undefined;
  if (report && data.byteLength>=65536) {
    const transfer=Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-');
    params.set('transfer',transfer);
    let fetching=false;
    timer=window.setInterval(async ()=>{
      if (fetching) return;
      fetching=true;
      try {
        const result=await send<{stage?:string;percent?:number|null}>('/api/standards/file/progress?transfer='+transfer);
        if (timer !== undefined && result.stage) report({stage:result.stage,percent:result.percent ?? undefined});
      } catch {} finally {fetching=false;}
    },450);
  }
  const response = await sendBytes('/api/standards/file?' + params,data,report).finally(()=>{
    window.clearInterval(timer);timer=undefined;
  });
  if (response) {
    const body = await response.json().catch(() => null) as (SheetFile & { detail?: unknown }) | null;
    if (response.ok && Array.isArray(body?.sheets)) return body!;
    if (!response.ok && body && 'detail' in body) {
      throw new RequestError(typeof body.detail === 'string' ? body.detail : '입력 값을 확인해 주세요.', response.status);
    }
    const type = response.headers.get('content-type')?.split(';')[0];
    throw new Error(`파일을 보냈지만 이 서버의 응답이 아닙니다(HTTP ${response.status}${type ? `, ${type}` : ''}). ${BLOCKED}`);
  }
  const reachable = await fetch(standardsUrl('/api/standards/dictionary')).then(next => next.ok, () => false);
  throw new Error(reachable
    ? `서버는 켜져 있는데 파일 전송만 서버에 닿지 못했습니다. ${BLOCKED}`
    : '서버에 연결하지 못했습니다. 사전 PC의 콘솔이 켜져 있는지 확인해 주세요.');
}
/** 서버 PC의 가져올 폴더(브라우저 파일 전송이 막힌 PC용)와 그 안의 표 파일. */
export type FolderListing = {
  folders: { index: number; path: string; exists: boolean }[];
  files: { folder: number; path: string; name: string; size: number; modified: string }[]; truncated: boolean;
};
export const getFolderFiles = () => send<FolderListing>('/api/standards/folder');
export const readFolderFile = (folder: number, path: string) => send<SheetFile>('/api/standards/folder/read', json('POST', { folder, path }));
export const checkTerms = (request: TermRequest) => send<TermResult>('/api/standards/terms/check', json('POST', request));

export type XlsxSheet = { name: string; headers: string[]; rows: (string | number | null)[][] };

export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function postXlsx(url: string, payload: unknown, filename: string) {
  const response = await fetch(standardsUrl(url), json('POST', payload)).catch(() => null);
  if (!response) throw new Error('로컬 서버에 연결하지 못했습니다.');
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null;
    throw new Error(typeof body?.detail === 'string' ? body.detail : `HTTP ${response.status}`);
  }
  saveBlob(await response.blob(), filename);
}

/** 화면의 표를 서버에서 xlsx로 만들어 내려받는다. 서버는 저장하지 않는다. */
export const downloadXlsx = (filename: string, sheets: XlsxSheet[]) => postXlsx('/api/standards/xlsx', { filename, sheets }, filename);
/** 붙여 넣은 용어 사전 시트에 빈 칸만 채우고 점검 열을 더한 xlsx. 서버가 같은 글을 다시 점검해 만든다. */
export const downloadTermCheck = (filename: string, request: TermRequest) =>
  postXlsx('/api/standards/terms/check/xlsx', { ...request, filename }, filename);

export const dictionaryXlsx = (kind: Kind) => standardsUrl(`/api/standards/dictionary/${kind}/xlsx`);

/** 파일 이름에 붙일 지금 시각(20261214-1530). */
export function stamp(date = new Date()) {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}`;
}

/** Excel에 그대로 붙여 넣을 수 있는 TSV. 탭·줄바꿈·큰따옴표가 든 칸은 Excel처럼 큰따옴표로 감싼다. */
export function toTsv(rows: (string | number | null)[][]) {
  return rows.map(row => row.map(value => {
    const cell = value === null ? '' : String(value);
    return /[\t\n\r"]/.test(cell) ? `"${cell.replace(/"/g, '""')}"` : cell;
  }).join('\t')).join('\r\n');
}

export function savedAt(value: string | null) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export type Rule = { id: string; group: string; title: string; meaning: string; keep: string; how: string;
  steps?: string[]; checks?: { scope: string; code: string; label: string }[];
  examples: string[]; issues: string[]; states: string[]; tests: string[] };
export type RulesCatalog = { groups: string[]; keeps: Record<string, string>; issues: Record<string, string>; states: Record<string, string>;
  rules: Rule[]; formats: { code: string; name: string; type: string; names: string[] }[];
  classifiers: string[]; domain_groups: { name: string; domains: string[] }[] };
export const getRules = () => send<RulesCatalog>('/api/standards/rules');
