export type Kind = 'words' | 'terms';
export type FieldDef = { key: string; label: string; required: boolean };
export type Columns = Record<string, number | null>;
/** 붙여 넣은 표를 서버가 읽은 모양. 표준 용어 사전 전체 검사처럼 붙여넣기가 없으면 null이다. */
export type Shape = { headers: string[] | null; has_header: boolean | null; columns: Columns | null; fields: FieldDef[] };
export type Issue = { line: number; code: string; name: string; detail: string };
export type DictionarySummary = {
  kind: Kind; label: string; saved_at: string | null; count: number; fingerprint: string; headers: string[]; columns: Columns;
  issue_counts: Record<string, number>; issue_labels: Record<string, string>; issues: Issue[];
};
export type DictionaryState = Record<Kind, DictionarySummary | null> & {
  fields: Record<Kind, FieldDef[]>; labels: Record<Kind, string>; issue_labels: Record<string, string>;
};
export type Entry = {
  name: string; abbr: string; line: number;
  english?: string; synonyms?: string[]; forbidden?: string[]; domain?: string; description?: string;
};
export type Preview = Shape & DictionarySummary & { sample: Entry[] };
export type Piece = { text: string; kind: 'word' | 'synonym' | 'forbidden' | 'digits' | 'unknown'; name: string; abbr: string };
export type TermRef = { name: string; abbr: string; domain: string };
export type NameRow = {
  line: number; name: string; given: string; given_source: 'input' | 'terms' | null; abbr: string; standard_name: string; length: number;
  pieces: Piece[]; options: { abbr: string; pieces: Piece[] }[]; codes: string[]; term: TermRef | null; duplicate_of?: number[];
};
type Versions = Record<Kind, string | null>;
export type NameResult = Shape & {
  rows: NameRow[]; counts: Record<string, number>; max_length: number; code_labels: Record<string, string>;
  needs_person: string[]; warnings: string[]; dictionary: Versions;
};
export type Candidate = { name: string; pieces: Piece[]; term: TermRef | null; evidence: 'term_abbr' | 'term_name' | 'words' | 'partial' };
export type ColumnStatus = 'term' | 'words' | 'partial' | 'unknown' | 'ambiguous' | 'empty';
export type ColumnRow = { line: number; column: string; normalized: string; pieces: Piece[]; candidates: Candidate[]; codes: string[]; status: ColumnStatus };
export type ColumnResult = Shape & { rows: ColumnRow[]; counts: Record<string, number>; code_labels: Record<string, string>; dictionary: Versions };
export type PasteRequest = { text: string; has_header?: boolean | null; columns?: Columns | null };

async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init).catch(() => null);
  if (!response) throw new Error('로컬 서버에 연결하지 못했습니다.');
  const body = await response.json().catch(() => null) as (T & { detail?: unknown }) | null;
  if (!response.ok) {
    const detail = body?.detail;
    throw new Error(typeof detail === 'string' ? detail : Array.isArray(detail) ? '입력 값을 확인해 주세요.' : `HTTP ${response.status}`);
  }
  if (body === null) throw new Error('응답 형식을 확인할 수 없습니다.');
  return body;
}
const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export const getDictionary = () => send<DictionaryState>('/api/standards/dictionary');
export const getEntries = (kind: Kind, q: string, offset = 0, limit = 200) =>
  send<{ total: number; matched: number; entries: Entry[] }>(`/api/standards/dictionary/${kind}/entries?${new URLSearchParams({ q, offset: String(offset), limit: String(limit) })}`);
export const previewDictionary = (kind: Kind, request: PasteRequest) => send<Preview>(`/api/standards/dictionary/${kind}/preview`, json('POST', request));
export const saveDictionary = (kind: Kind, request: PasteRequest & { label: string }) => send<DictionarySummary>(`/api/standards/dictionary/${kind}`, json('PUT', request));
export const abbreviate = (request: PasteRequest & { source?: 'paste' | 'terms'; max_length?: number }) => send<NameResult>('/api/standards/abbreviate', json('POST', request));
export const interpret = (request: PasteRequest) => send<ColumnResult>('/api/standards/interpret', json('POST', request));

/** Excel에 그대로 붙여 넣을 수 있는 TSV. 탭·줄바꿈·큰따옴표가 든 칸은 Excel처럼 큰따옴표로 감싼다. */
export function toTsv(rows: string[][]) {
  return rows.map(row => row.map(cell => /[\t\n\r"]/.test(cell) ? `"${cell.replace(/"/g, '""')}"` : cell).join('\t')).join('\r\n');
}

export function savedAt(value: string | null) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
