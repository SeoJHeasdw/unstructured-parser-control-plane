export type Reasoning = 'auto' | 'low' | 'template';
/** 서버가 남긴 마지막 확인. 지금 설정으로 확인한 것만 온다. */
export type SavedCheck = Check & { checked_at: string };
export type ChatConnection = { check?: SavedCheck; reasoning?: Reasoning; key: 'primary' | 'secondary'; label: string; base_url: string; model_id: string; api_key_set: boolean; configured: boolean; saved?: boolean };
export type EmbeddingConnection = { checks?: Record<string, SavedCheck>; key: string; label: string; base_url: string; models: string[]; api_key_set: boolean; configured: boolean; saved?: boolean };
/** ocr: 비전 모델(메인) · doc_ocr: 글자 읽기를 맡는 문서 OCR 모델(선택) */
export type OcrSlot = 'ocr' | 'doc_ocr';
export const isOcrSlot = (slot: string): slot is OcrSlot => slot === 'ocr' || slot === 'doc_ocr';
/** auto: 서버가 고름, region: 레이아웃 영역마다 호출, page: 쪽 전체를 한 번 호출 */
export type OcrMode = 'auto' | 'region' | 'page';
/** document: 문서 OCR 모델, general: 범용 비전 모델 */
export type OcrKind = 'document' | 'general';
export type OcrPrompts = { text_prompt: string; table_prompt: string; page_prompt: string };
export type OcrConnection = OcrPrompts & {
  check?: SavedCheck;
  key: OcrSlot; label: string; base_url: string; model_id: string; api_key_set: boolean; configured: boolean; mode: OcrMode; model_kind?: OcrKind; saved?: boolean;
  /** 게이트웨이로 동시에 보내는 OCR 요청 수(1~16). 함께 처리하는 문서 전체의 합계 */
  concurrency?: number;
  /** 지금 이 PC에서 실제로 쓰는 방식과 그 이유 */
  method?: { mode: 'region' | 'page'; reason: string; prompt_field?: keyof OcrPrompts };
  defaults?: OcrPrompts & { mode: OcrMode };
  general_defaults?: OcrPrompts & { mode: OcrMode };
};
export type ProbeSlot = 'reranker' | 'decision';
export type Protocol = 'rerank' | 'ranking' | 'chat' | 'classify';
export type ProbeConnection = Omit<ChatConnection, 'key'> & {key: ProbeSlot; protocol: Protocol};
export type ModelTabId = 'chat' | 'embed' | 'ocr' | ProbeSlot;
export type Listing = Partial<Record<ProbeSlot, ProbeConnection>> & { connections: ChatConnection[]; embedding: EmbeddingConnection | null; ocr?: OcrConnection | null; doc_ocr?: OcrConnection | null };
export type Slot = ProbeSlot | 'primary' | 'secondary' | 'embedding' | OcrSlot;
export type Check = { ok: boolean; status: number | null; latency_ms: number; reply?: string; model?: string; models?: string[]; dims?: number; tokens?: number | null; error?: string; note?: string };
export type Draft = { reasoning?: Reasoning; protocol?: Protocol; label: string; base_url: string; model_id: string; models: string[]; api_key: string; clear_api_key: boolean } & Partial<OcrPrompts & { mode: OcrMode; model_kind: OcrKind; concurrency: string }>;

async function readError(response: Response) {
  const body = await response.json().catch(() => null) as { detail?: unknown } | null;
  return typeof body?.detail === 'string' ? body.detail : `HTTP ${response.status}`;
}

async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) throw new Error(await readError(response));
  return response.json() as Promise<T>;
}

const jsonInit = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export async function runCheck(url: string, body?: unknown): Promise<Check> {
  const response = await fetch(url, body === undefined ? { method: 'POST' } : jsonInit('POST', body)).catch(() => null);
  if (!response) return { ok: false, status: null, latency_ms: 0, error: '로컬 서버에 연결하지 못했습니다.' };
  const payload = await response.json().catch(() => null) as (Partial<Check> & { detail?: string }) | null;
  if (typeof payload?.ok !== 'boolean') return { ok: false, status: response.status, latency_ms: 0, error: payload?.detail ?? (response.ok ? '응답 형식을 확인할 수 없습니다.' : `HTTP ${response.status}`) };
  return payload as Check;
}

const keyPatch = (draft: Draft) => draft.clear_api_key ? { clear_api_key: true } : draft.api_key.trim() ? { api_key: draft.api_key } : {};
const ocrFields = (draft: Draft) => ({
  label: draft.label, base_url: draft.base_url, model_id: draft.model_id, mode: draft.mode ?? 'auto',
  ...(draft.model_kind ? { model_kind: draft.model_kind } : {}),
  text_prompt: draft.text_prompt ?? '', table_prompt: draft.table_prompt ?? '', page_prompt: draft.page_prompt ?? '', ...keyPatch(draft),
  ...(draft.concurrency !== undefined ? { concurrency: /^\d+$/.test(draft.concurrency.trim()) ? Number(draft.concurrency.trim()) : draft.concurrency.trim() } : {}),
});

export const saveConnection = (slot: Slot, draft: Draft) => send<Listing>(`/api/models/${slot}`, jsonInit('PUT', isOcrSlot(slot) ? ocrFields(draft) : {
  label: draft.label, base_url: draft.base_url, protocol: draft.protocol, reasoning: draft.reasoning, ...(slot === 'embedding' ? { models: draft.models } : { model_id: draft.model_id }), ...keyPatch(draft),
}));
export const forgetConnection = (slot: Slot) => send<Listing>(`/api/models/${slot}/saved`, { method: 'DELETE' });
export const draftBody = (slot: Slot, draft: Draft, model?: string) => isOcrSlot(slot) ? { kind: slot, ...ocrFields(draft) } : {
  kind: slot === 'embedding' ? 'embed' : slot === 'reranker' || slot === 'decision' ? slot : 'chat', protocol: draft.protocol, reasoning: draft.reasoning, key: slot === 'embedding' ? undefined : slot, base_url: draft.base_url,
  model_id: draft.model_id, models: draft.models, model, ...keyPatch(draft),
};
