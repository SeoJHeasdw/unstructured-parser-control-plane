import type { StoredChunk } from './live';
import type { Metrics, QuestionKind } from './retrieval';

/** 검색 결과가 가리키는 자리: 문서와 청크 번호, 결과 줄, 원본 쪽·시트. */
export type SearchPlace = { doc_id: string; name: string; seq: number | null; format: string; index: number; line: number; regions: { page?: number; sheet?: string }[]; run_id: string };
/** 같은 글로 접힌 다른 자리. same_file: 바이트가 같은 원본 파일인지(SHA-256). */
export type SamePlace = SearchPlace & { same_file: boolean; is_stale?: boolean; flags?: string[]; qc_counts?: StoredChunk['qc_counts'] };
export type RankMode = 'hybrid'|'keyword'|'semantic';
export type SearchHit = SearchPlace & { ranks?: Partial<Record<RankMode,number>>; similarity?: number|null; is_stale: boolean; chunk: StoredChunk & { line_end: number }; score: number; exact: number; exact_total: number; matched: string[]; same: SamePlace[] };
export type SearchResponse = { query: string; marks: string[]; terms: string[]; engine: 'fts5' | 'scan'; results: SearchHit[];
  timing_ms?: {total:number; keyword:number; semantic:number}; documents?:number; chunks?:number };
export type SearchStatus = { documents: number; failed: number; chunks: number; pending: number; engine: 'fts5' | 'scan';
  indexing: { state: string; total?: number; done?: number; failed?: number } };
type RankMetrics = Metrics & { rank: number | null };
export type SearchEvalRow = { id: string; question: string; doc_id: string; answer: string; kind: QuestionKind; doc: RankMetrics; span: RankMetrics | null;
  phrase_found: boolean | null; top: SearchPlace | null };
export type SearchEval = { total: number; questions: SearchEvalRow[]; skipped: { no_document: number; not_indexed: number }; span_questions: number; phrase_missing: number;
  doc: Metrics | null; span: Metrics | null; by_kind: Record<string, { questions: number; doc: Metrics | null; span: Metrics | null }> };

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = `요청을 처리하지 못했습니다. (HTTP ${response.status})`;
    try { const body = await response.json() as { detail?: unknown }; if (typeof body.detail === 'string') message = body.detail; } catch { }
    throw new Error(message);
  }
  return await response.json() as T;
}

export async function searchChunks(query: string, limit: number, signal?: AbortSignal): Promise<SearchResponse> {
  return read<SearchResponse>(await fetch(`/api/search?${new URLSearchParams({ q: query, limit: String(limit) })}`, { signal }));
}
export async function getSearchStatus(signal?: AbortSignal): Promise<SearchStatus> {
  return read<SearchStatus>(await fetch('/api/search/status', { signal }));
}
/** 임베딩 평가의 평가 질문으로 키워드 검색의 순위를 잰다(외부 호출 없음). */
export async function evaluateSearch(): Promise<SearchEval> {
  return read<SearchEval>(await fetch('/api/search/evaluate', { method: 'POST' }));
}

export async function compareSearch(collection:string, question:string, limit:number, signal:AbortSignal) {
  return read<SearchResponse>(await fetch('/api/retrieval/compare-search', {
    method:'POST', signal, headers:{'Content-Type':'application/json'},
    body:JSON.stringify({collection,question,limit,allow_model:true}),
  }));
}
