import { LiveRequestError } from './live';
import type { LiveStatus } from './live';

export type Verdict = 'added' | 'modified' | 'moved' | 'unchanged' | 'missing' | 'unreadable';
export type ScanState = 'scanning' | 'ready' | 'applying' | 'applied' | 'failed' | 'discarded';
export type ScanNeeds = { new: number; new_contents: number; new_bytes: number; unparsed: number; parsed: number; failed: number; processing: number; left_out?: number };
export type ScanCounts = Record<Verdict, number> & { duplicates: number; parse_candidates?: number; needs: ScanNeeds; missing_alert: boolean };
export type SourceJob = {
  kind: 'scan' | 'apply'; scan_id: string; source_id: string;
  phase: 'listing' | 'hashing' | 'matching' | 'importing' | 'recording' | 'queueing';
  files: number; files_done: number; bytes: number; bytes_done: number; started: number; fill_done?: number; fill_total?: number;
};
export type SourceScan = {
  id: string; source_id: string; seq: number; root: string; folder: string; base_scan_id: string | null; state: ScanState;
  created_at: string; finished_at: string | null; applied_at: string | null;
  files: number | null; bytes: number | null; seconds: number | null; previous_present: number | null;
  counts: ScanCounts | null; options: { record_missing: boolean; parse: boolean; via?: 'screen' | 'agent' } | null;
  outcome: { imported: number; linked: number; skipped: number; left_out?: number; queued: number; not_queued: number } | null;
  error: string | null; progress?: SourceJob;
};
export type Source = {
  id: string; name: string; root: string; folder: string; created_at: string; updated_at: string; last_scan_id: string | null;
  present: number; deleted: number; last_scan: SourceScan | null; latest_scan: SourceScan | null;
};
export type SourceDetail = Source & { scans: SourceScan[] };
type DocFields = { doc_seq: number | null; doc_name: string | null; doc_status: LiveStatus | null; doc_format: string | null };
export type ScanItem = DocFields & {
  key: string; path: string | null; size: number | null; mtime: string | null; sha256: string | null; verdict: Verdict;
  prev_sha256: string | null; moved_from: string | null; duplicate_of: string | null; document_id: string | null; note: string | null; doc_id: string | null;
};
export type LedgerItem = DocFields & {
  key: string; path: string; sha256: string | null; size: number | null; mtime: string | null; state: 'present' | 'deleted';
  first_scan_id: string; last_scan_id: string; changed_scan_id: string | null; deleted_scan_id: string | null; moved_to: string | null; document_id: string | null;
};
export type Page<T> = { total: number; items: T[] };
export type ItemFilter = { verdict?: Verdict | 'duplicates' | ''; need?: 'new' | 'left_out' | 'unparsed' | 'parsed' | 'failed' | 'processing' | ''; q?: string; offset?: number; limit?: number };

const URL_BASE = '/api/live/sources';
export const documentSetUrl = (id: string) => `${URL_BASE}/${encodeURIComponent(id)}/document-set.jsonl`;

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = `요청을 처리하지 못했습니다. (HTTP ${response.status})`;
    try { const body = await response.json() as { detail?: unknown }; if (typeof body.detail === 'string') message = body.detail; } catch { }
    throw new LiveRequestError(message, response.status);
  }
  return await response.json() as T;
}
const post = (url: string, body?: unknown) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
const query = (params: Record<string, string | number | undefined>) =>
  new URLSearchParams(Object.entries(params).filter(([, value]) => value !== undefined && value !== '').map(([key, value]) => [key, String(value)])).toString();

export async function listSources(signal?: AbortSignal) {
  return read<{ sources: Source[]; job: SourceJob | null }>(await fetch(URL_BASE, { signal }));
}
export async function createSource(name: string, root: number, folder: string) {
  return read<Source>(await post(URL_BASE, { name, root, folder }));
}
export async function updateSource(id: string, change: { name?: string; root?: number; folder?: string }) {
  return read<Source>(await fetch(`${URL_BASE}/${id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(change) }));
}
export async function deleteSource(id: string) {
  const response = await fetch(`${URL_BASE}/${id}`, { method: 'DELETE' });
  if (!response.ok) await read(response);
}
export async function getSource(id: string, signal?: AbortSignal) {
  return read<SourceDetail>(await fetch(`${URL_BASE}/${id}`, { signal }));
}
export async function startScan(id: string) {
  return read<SourceScan>(await post(`${URL_BASE}/${id}/scans`));
}
export async function getScan(id: string, scan: string, signal?: AbortSignal) {
  return read<SourceScan>(await fetch(`${URL_BASE}/${id}/scans/${scan}`, { signal }));
}
export async function listScanItems(id: string, scan: string, filter: ItemFilter, signal?: AbortSignal) {
  return read<Page<ScanItem>>(await fetch(`${URL_BASE}/${id}/scans/${scan}/items?${query(filter)}`, { signal }));
}
export async function applyScan(id: string, scan: string, recordMissing: boolean, parse: boolean) {
  return read<SourceScan>(await post(`${URL_BASE}/${id}/scans/${scan}/apply`, { record_missing: recordMissing, parse }));
}
export async function discardScan(id: string, scan: string) {
  return read<SourceScan>(await post(`${URL_BASE}/${id}/scans/${scan}/discard`));
}
export async function listLedger(id: string, filter: { state?: 'present' | 'deleted' | 'all'; q?: string; offset?: number; limit?: number }, signal?: AbortSignal) {
  return read<Page<LedgerItem>>(await fetch(`${URL_BASE}/${id}/items?${query(filter)}`, { signal }));
}
