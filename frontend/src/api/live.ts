import type { ShapeDef } from '../compare/shapeGeometry';

export type LiveStatus = 'uploaded' | 'processing' | 'completed' | 'failed' | 'unsupported';
export type QcState = 'pending' | 'needs_review' | 'undetermined' | 'no_findings' | 'pass_candidate' | 'unavailable';
export type DocQc = { state: QcState; label: string; unresolved: number | null; previous?: boolean;
 wrong?: number };
export type OcrCounts = { ocr_calls?: number | null; ocr_descriptions?: number | null; ocr_retries?: number | null };
export type LiveDoc = OcrCounts & { id: string; name: string; format: string; size_bytes: number; pdf_pages?: number | null; last_duration_ms?: number | null; status: LiveStatus; created_at: string; updated_at: string; parser: string | null; error: string | null; error_code?: string | null; seq?: number | null; qc?: DocQc | null; chunks?: ChunkSummary | null;
  /** 메일 첨부·ZIP 속 파일이면 그것이 든 문서(먼저 올린 것). count: 그런 문서 수 */
  inside?: (ContainerDoc & { count: number }) | null };
export type ContainerDoc = { id: string; seq: number; name: string; format: string };
/** unread: 읽지 않아 이 문서의 판정을 막는 파일. unread_inside: 그 파일(ZIP·메일) 안에서 읽지 않은 수. reason: 읽지 않은 이유 */
export type ContainedFile = { address: string; name: string; size_bytes: number; note: string | null; unread: boolean; unread_inside: number; reason: string | null;
  document: (ContainerDoc & { status: LiveStatus; error_code: string | null; qc?: DocQc | null }) | null };
/** working: 읽지 않은 것 가운데 지금 파싱하는 중이거나 기다리는 파일(안쪽 단계 포함) */
export type Contained = { files: ContainedFile[]; unread: number; working: number; inside: ContainerDoc[] };
/** 문서함 행의 저장 청크 상태. 성공한 파싱이 없으면 null */
export type ChunkSummary = { state: 'ready' | 'failed' | 'pending'; count: number; error?: string | null };
/** reused: 앞서 같은 그림을 읽은 답을 다시 쓴 수(모델을 부르지 않음) */
export type OcrTiming = { calls: 0; reused?: number } | {
  calls: number; page_calls: number; picture_calls: number; description_calls: number; table_calls?: number; concurrency: number; peak: number;
  active_ms: number; request_ms: number; median_ms: number; slowest_ms: number; slowest_page: number;
  retries: number; timeouts: number; rate_limited: number; server_errors: number; thoughts: number; reused?: number;
};
export type LiveResult = { id: string; markdown: string; parser: string; parser_version: string; is_stale: boolean; fidelity?: {findings?: {message: string}[]} | null; warnings: string[];
  duration_ms?: number | null; ocr_timing?: OcrTiming | null };
export type ResultLocation = { start_line: number; end_line: number; page: number | null; start_offset?: number | null; end_offset?: number | null; sheet: string | null; row: number | null; column: number | null; columns: number | null };
export type ParseRun = OcrCounts & { run_id: string; completed_at: string | null; parser: string | null; parser_version: string | null; ocr_enabled: boolean | null; is_latest: boolean; duration_ms?: number | null };
export type StoredParseRun = ParseRun & { markdown: string; warnings: string[]; locations: ResultLocation[]; evidence?: (Record<string, unknown> & {ocr_timing?: OcrTiming}) | null; options?: ProcessOptions | null };
/** 원천 계약(텍스트·CSV)과 파싱 설정 항목(서버 app/parse_policy.py). 비우면 파싱 설정 화면의 값을 쓴다. */
export type ProcessOptions = { csv_delimiter?: ',' | ';' | '\t' | '|'; encoding?: 'utf-8' | 'utf-8-sig' | 'cp949' | 'utf-16' | 'utf-16-le' | 'utf-16-be' | 'utf-32';
  xlsx_hidden?: 'exclude' | 'include'; xlsx_screened?: 'include' | 'exclude'; xlsx_hidden_sheets?: 'exclude' | 'include';
  pptx_hidden_slides?: 'exclude' | 'include'; pptx_covered?: 'exclude' | 'include'; pptx_notes?: 'include' | 'exclude'; pptx_comments?: 'include' | 'exclude';
  xlsx_comments?: 'include' | 'exclude';
  pdf_covered?: 'exclude' | 'include'; pdf_cropped?: 'exclude' | 'include'; pdf_unseen?: 'exclude' | 'include'; pdf_tables?: 'cells' | 'lines'; pdf_aligned_tables?: 'cells' | 'lines'; pdf_model_tables?: 'leave' | 'ask';
  docx_hidden_text?: 'exclude' | 'include'; docx_changes?: 'final' | 'original'; docx_comments?: 'include' | 'exclude';
  html_details?: 'keep' | 'drop'; mail_body?: 'auto' | 'html' | 'plain'; attached_files?: 'read' | 'list'; image_description?: 'diagram' | 'off' | 'on'; office_unseen?: 'exclude' | 'include'; symbol_forms?: 'unify' | 'keep' };
export type PolicyKey = Exclude<keyof ProcessOptions, 'csv_delimiter' | 'encoding'>;
/** 파싱 설정 항목: 고를 값, 추천 기본값과 이유, 지금 값과 출처(saved: 이 화면에서 저장 · env: .env · default: 추천 기본값). */
export type ParsePolicy = { key: PolicyKey; label: string; group: string; formats: string[]; choices: { value: string; label: string }[];
  default: string; reason: string; value: string; origin: 'saved' | 'env' | 'default'; checked_by_source: boolean;
  /** 이 항목이 왜 갈리는지 적은 엣지 케이스 */
  edge_cases?: { id: string; title: string }[] };
export type SourcePreview =
 | { kind: 'text'; text: string; truncated: boolean }
 | { kind: 'sheet'; sheets: string[]; sheet: string; first_row: number; cell: string; columns: string[]; rows: string[][];
     /** 숨긴 시트: {이름: 'hidden' | 'veryHidden'} */
     hidden_sheets?: Record<string, string>;
     /** 원본 열의 화면 폭(px, 숨긴 열은 펼쳤을 때의 폭)과 숨김. 열 너비를 읽지 못했으면 없다 */
     widths?: number[] | null; hidden?: boolean[] | null;
     /** 창 안 행의 숨김(직접 숨김·필터·그룹 접기) */
     hidden_rows?: boolean[] | null;
     /** 창 안 병합 범위: [창 안 행, 창 안 열, 행 수, 열 수, 원래 범위('A1:M1')]. 첫 칸이 창 밖이면 그 값이 창 안 첫 칸에 온다 */
     merges?: ([number, number, number, number] | [number, number, number, number, string])[];
     /** 창 안 수식 칸: [창 안 행, 창 안 열, '=수식', 저장된 계산값 없음]. 칸에는 Excel처럼 저장된 계산값을 보인다 */
     formulas?: [number, number, string, boolean][];
     /** Excel 한 칸 최대 글자 수(32,767자)를 넘어 앞부분만 보낸 칸: [창 안 행, 창 안 열, 원본 글자 수] */
     cut?: [number, number, number][];
     /** 원본 칸 맞춤: [창 안 행, 창 안 열, 가로, 세로]. 가로 'left'·세로 기본값이 아닌 칸만 */
     align?: [number, number, SheetAlign | null, 'top' | 'middle' | 'bottom' | null][];
     /** 아래는 Excel 화면 재현용. 창 안 행의 원본 높이(px, 숨긴 행은 펼쳤을 때 높이) */
     heights?: number[] | null;
     /** 통합문서 기본 글꼴(pt)과 눈금선 표시 */
     font?: { name: string; size: number }; gridlines?: boolean;
     /** 칸 서식 목록(같은 서식은 한 번)과 [창 안 행, 창 안 열, 서식 번호]. 기본 글꼴과 같은 값은 빠진다 */
     styles?: CellLook[]; cell_styles?: [number, number, number][];
     /** 글자마다 서식이 다른 칸: [창 안 행, 창 안 열, 서식 조각] */
     rich?: [number, number, TextRun[]][];
     /** 칸 안 그림: [창 안 행, 창 안 열, 그림 부분 경로, 브라우저가 그릴 수 있는 형식] */
     pictures?: [number, number, string, boolean][];
     /** 칸 메모: [창 안 행, 창 안 열, 글] */
     notes?: [number, number, string][];
     /** 셀 위 도형·그림·선·차트 자리·양식 컨트롤(쌓인 순서) */
     drawings?: SheetDrawing[];
     /** 시트 내용이 끝나는 [행, 열]. 창(첫 행 first_row, 첫 열 first_col)이 이보다 작으면 큰 시트를 나눠 그린 것이다 */
     extent?: [number, number]; first_col?: number;
     /** 행마다 열 한 자씩: 'n' 숫자·날짜(옆 칸으로 넘치지 않고 좁으면 ####), 'g' 일반 서식 숫자(좁으면 자릿수를 줄인다), 그 밖은 빈칸 */
     kinds?: string[];
     /** 높이를 고정한 행(창 안 번호): Excel이 열 때 내용에 맞추지 않아 넘치는 글이 잘린다. line: 줄 바꿈 글의 줄 간격(글꼴 크기 배수) */
     fixed_rows?: number[]; line?: number;
     /** 표시 형식의 채우기(*x): [창 안 행, 창 안 열, 앞 글, 채울 글자, 뒤 글] */
     fills?: [number, number, string, string, string][];
     /** 조건부 서식 데이터 막대·아이콘(아이콘 집합 이름, 0 = 가장 낮은 값), 자동 필터 단추가 있는 칸 */
     bars?: [number, number, DataBar][]; icons?: [number, number, string, number][]; buttons?: [number, number][];
     /** 차트 시트 이름(시트 목록 sheets에 함께 있다)과, 고른 시트가 차트 시트면 그 차트(px 크기) */
     chart_sheets?: string[]; chartsheet?: { chart: ChartSpec | null; width: number; height: number } };

export type ChartText = { text: string; size: number | null; bold: boolean | null; color: string | null; overlay: boolean };
export type ChartLabels = { value: boolean; percent: boolean; category: boolean; series: boolean; position: string | null; format: string | null; size: number | null };
export type ChartSeries = {
  name: string; order: number; categories: (string | null)[]; values: (number | null)[]; x?: (number | null)[]; sizes?: (number | null)[];
  format: string | null; fill: string | null; line: (Partial<DrawingLine> & { none?: boolean }) | null; no_fill: boolean; smooth: boolean;
  labels: ChartLabels | null; invert: boolean; auto: string; marker?: { symbol: string | null; size: number; fill: string | null; line: string | null };
  points?: Record<string, { fill: string | null; line: unknown }>;
};
export type ChartGroup = {
  type: 'bar' | 'line' | 'area' | 'pie' | 'doughnut' | 'scatter' | 'radar' | 'bubble'; series: ChartSeries[]; axes: string[];
  direction: 'col' | 'bar'; grouping: string; gap: number; overlap: number; vary: boolean; hole: number; first_angle: number;
  scatter_style: string | null; radar_style: string | null; markers: boolean; labels: ChartLabels | null;
};
export type ChartAxis = {
  id: string; kind: 'category' | 'value' | 'date' | 'series'; position: string; deleted: boolean; reverse: boolean;
  min: number | null; max: number | null; major: number | null; format: string | null; linked: boolean; gridlines: boolean;
  grid_color: string | null; title: ChartText | null; labels: string; line: string | null; between: string | null;
};
/** 차트 XML에서 읽은 그릴 모양: 저장된 표시값, 계열 색(없으면 테마 강조색 auto), 축·범례·제목 */
export type ChartSpec = {
  title: ChartText | null; legend: { position: string; overlay: boolean; size: number | null; deleted: number[] } | null;
  groups: ChartGroup[]; axes: ChartAxis[]; rounded: boolean; fill: string | null; border: string | null; plot_fill: string | null;
  size: number | null; accents: string[]; modern: boolean;
};

/** 데이터 막대: 칸 폭에 대한 비율 [start, end], 음수 축 자리(axis), 그라데이션·테두리, 오른쪽에서 왼쪽으로(rtl) */
export type DataBar = { start: number; end: number; color: string; gradient: boolean; border: string | null; rtl: boolean; axis?: number; axis_color?: string };

/** 칸 가로 맞춤(왼쪽·기본값은 null) */
export type SheetAlign = 'center' | 'right' | 'justify' | 'centerContinuous' | 'distributed' | 'fill';

export type BorderEdge = [number, 'solid' | 'dashed' | 'dotted' | 'double', string];
export type CellLook = {
  bold?: boolean; italic?: boolean; underline?: 'single' | 'double'; strike?: boolean; size?: number; font?: string; color?: string;
  fill?: string; border?: Partial<Record<'top' | 'right' | 'bottom' | 'left', BorderEdge>>;
  wrap?: boolean; shrink?: boolean; indent?: number; rotate?: number;
  /** 그라데이션 채우기(선형 각도: 0 = 왼쪽→오른쪽, 시계 방향)와 대각선 테두리 [px, 선, 색, 왼쪽 아래→오른쪽 위, 왼쪽 위→오른쪽 아래] */
  gradient?: { type: 'linear'; degree: number; stops: [number, string][] } | { type: 'path'; center: [number, number]; stops: [number, string][] };
  diagonal?: [number, BorderEdge[1], string, boolean, boolean];
};
export type TextRun = {
  text: string; bold?: boolean; italic?: boolean; underline?: 'single' | 'double'; strike?: boolean; size?: number;
  font?: string; font_ea?: string; color?: string; script?: 'sup' | 'sub';
};
/** 창 안 자리: [행, 열(0부터), 그 행 위에서 px, 그 열 왼쪽에서 px]. px는 Excel 기준(숨긴 칸 0), 창 밖이면 음수이거나 칸보다 크다 */
export type SheetPoint = [number, number, number, number];
export type DrawingLine = { color: string; width: number; dash: 'solid' | 'dashed' | 'dotted'; head?: string; tail?: string };
export type DrawingText = {
  anchor: 'top' | 'middle' | 'bottom'; inset: [number, number, number, number]; wrap: boolean; vertical: string | null;
  paragraphs: { align: 'left' | 'center' | 'right' | 'justify'; runs: TextRun[]; size: number }[];
};
type DrawingBase = { name?: string; alt?: string; rotate?: number; flip_h?: boolean; flip_v?: boolean };
export type DrawingBody = DrawingBase & (
  /** geom: 기본 도형 이름(a:prstGeom), adjust: 저장된 조정값, custom: 사용자 정의 도형(a:custGeom, compare/shapeGeometry의 정의) */
  | { kind: 'shape'; geom: string; adjust?: Record<string, number>; custom?: ShapeDef; fill: string | null; opacity?: number; line: DrawingLine | null; text: DrawingText | null }
  | { kind: 'line'; geom: string; line: DrawingLine }
  | { kind: 'picture'; src: string | null; format: string | null; drawable: boolean; crop?: [number, number, number, number]; line: DrawingLine | null }
  | { kind: 'group'; children: (DrawingBody & { rel: [number, number, number, number] })[] }
  | { kind: 'frame'; label: string; title: string | null; series?: string[]; chart?: ChartSpec }
  | { kind: 'control'; control: 'checkbox' | 'radio'; state: string; text: string });
/** at: 파서가 이 도형의 글을 넣는 칸(도형 왼쪽 위가 놓인 칸, 병합이면 범위 첫 칸). to(두 칸 고정) 또는 ext(크기 고정 px) */
export type SheetDrawing = DrawingBody & { at: string; from: SheetPoint; to?: SheetPoint; ext?: [number, number] };

const DOCUMENTS_URL = '/api/live/documents';
const documentUrl = (id:string) => `${DOCUMENTS_URL}/${encodeURIComponent(id)}`;
export const liveSourceUrl = (id: string) => `${documentUrl(id)}/source`;
/** 원문 보기용 Word 원본: 기호 글꼴(Wingdings·Symbol) 글자를 결과와 같은 유니코드 기호로 바꾼 사본(브라우저에 기호 글꼴이 없을 수 있다). */
export const liveSourceViewUrl = (id: string) => `${liveSourceUrl(id)}?view=display`;
/** 통합문서 안 그림 한 장(원본 보기의 셀 위 그림·칸 안 그림). part는 source-preview가 준 경로 */
export const liveSourceMediaUrl = (id: string, part: string) => `${documentUrl(id)}/source-media?${new URLSearchParams({ part })}`;

export class LiveRequestError extends Error {
 constructor(message: string, readonly status: number) { super(message); }
}

async function readResponse<T>(response:Response):Promise<T> {
 if (!response.ok) {
  let message = `요청을 처리하지 못했습니다. (HTTP ${response.status})`;
  try { const body = await response.json() as {detail?:unknown;message?:unknown}; const detail = body.detail ?? body.message; if(typeof detail === 'string')message = detail; } catch { }
  throw new LiveRequestError(message, response.status);
 }
 return await response.json() as T;
}

export async function listLiveDocuments(signal?: AbortSignal):Promise<LiveDoc[]> {
 const body = await readResponse<{documents:LiveDoc[]}>(await (signal ? fetch(DOCUMENTS_URL, {signal}) : fetch(DOCUMENTS_URL)));
 if(!Array.isArray(body.documents))throw new Error('문서 목록의 응답 형식을 확인할 수 없습니다.');
 return body.documents;
}

export async function listParseRuns(id: string, signal: AbortSignal): Promise<ParseRun[]> {
 const body = await readResponse<{runs: ParseRun[]}>(await fetch(`${documentUrl(id)}/runs`, {signal}));
 if (!Array.isArray(body.runs)) throw new Error('성공 실행 목록을 확인할 수 없습니다.');
 return body.runs;
}

export async function getParseRun(id: string, runId: string, signal: AbortSignal): Promise<StoredParseRun> {
 return readResponse<StoredParseRun>(await fetch(`${documentUrl(id)}/runs/${encodeURIComponent(runId)}`, {signal}));
}

export async function getSourcePreview(id: string, signal: AbortSignal, sheet?: string, cell?: string): Promise<SourcePreview> {
 const params = new URLSearchParams();
 if (sheet) params.set('sheet', sheet);
 if (cell) params.set('cell', cell);
 return readResponse<SourcePreview>(await fetch(`${documentUrl(id)}/source-preview?${params}`, {signal}));
}

/** 파서와 별개로 읽은 원본 글자의 단위(쪽·슬라이드·시트·메일 본문 등)와 줄. 화면에 그리지 못하는 형식의 원본 보기로 쓴다. */
export type SourceUnitInfo = { key: string; label: string; page: number | null; sheet: string | null; kind: string; note: string; chars: number };
/** 원본 글자를 읽은 조건: run_id가 있으면 그 실행을 만든 파싱 설정(legacy: 기록이 없어 그 항목이 생기기 전 동작으로 읽은 항목), 없으면 문서 기본 보기. */
export type SourceBasis = { run_id: string | null; policies: Record<string, string>; legacy: string[]; encoding?: string; delimiter?: string; hidden?: string };
export type SourceTextIndex = { format: string; method: string; notes: string[]; truncated: boolean; units: SourceUnitInfo[]; basis?: SourceBasis };
export type SourceUnitLines = SourceUnitInfo & { lines: { text: string; ref: string }[] };
/** 원본 글자 요청의 공통 인자: 실행을 고르면 그 실행의 조건으로 읽는다. */
function sourceTextUrl(id: string, params: Record<string, string>, run?: string) {
  const query = new URLSearchParams(params);
  if (run) query.set('run', run);
  const text = query.toString();
  return `${documentUrl(id)}/source-text${text ? `?${text}` : ''}`;
}
export async function getSourceTextIndex(id: string, signal: AbortSignal, run?: string): Promise<SourceTextIndex> {
  return readResponse<SourceTextIndex>(await fetch(sourceTextUrl(id, {}, run), {signal}));
}
export async function getSourceUnit(id: string, unit: string, signal: AbortSignal, run?: string): Promise<SourceUnitLines> {
  const body = await readResponse<{ unit: SourceUnitLines }>(await fetch(sourceTextUrl(id, { unit }, run), {signal}));
  return body.unit;
}
/** 그림 원본 한 프레임(PNG, 서버가 EXIF 방향 적용). TIFF처럼 브라우저가 못 그리는 형식과 여러 쪽 그림 */
export async function getSourceImage(id: string, frame: number, signal: AbortSignal): Promise<{ blob: Blob; frames: number }> {
  const response = await fetch(`${documentUrl(id)}/source-image?frame=${frame}`, {signal});
  if (!response.ok) await readResponse(response);
  return { blob: await response.blob(), frames: Number(response.headers.get('X-Frame-Count') || 1) || 1 };
}

/** PDF 원본 한 쪽의 그림(찾은 글자를 그 위에 칠하는 보기). */
export const liveSourcePageUrl = (id: string, page: number) => `${documentUrl(id)}/source-page?page=${page}`;
/** PDF 원본 한 쪽에서 찾은 자리: 자리마다 [왼쪽, 위, 오른쪽, 아래](쪽 그림에 대한 0~1 비율) 상자들. 원본 찾기와 같은 기준이다. */
export type PageFind = { page: number; pages: number; hits: number[][][]; more: boolean };
export async function findOnSourcePage(id: string, page: number, text: string, ignoreSpaces: boolean, signal: AbortSignal): Promise<PageFind> {
  const params = new URLSearchParams({ page: String(page), find: text });
  if (ignoreSpaces) params.set('ignore_spaces', 'true');
  return readResponse<PageFind>(await fetch(`${documentUrl(id)}/source-page-find?${params}`, {signal}));
}

/** 결과의 칸·줄이나 자동 대조의 상자가 PDF 원본 한 쪽의 어디인지. 모양은 PageFind와 같고 hits는 0~1곳이다. */
export async function locateOnSourcePage(id: string, page: number, mark: { text?: string; near?: string[]; nth?: number; box?: number[] }, signal: AbortSignal): Promise<PageFind> {
  const params = new URLSearchParams({ page: String(page) });
  if (mark.box) params.set('box', mark.box.join(','));
  else {
    params.set('text', (mark.text ?? '').slice(0, 2000));
    for (const text of (mark.near ?? []).slice(0, 8)) params.append('near', text.slice(0, 200));
    if (mark.nth) params.set('nth', String(mark.nth));
  }
  return readResponse<PageFind>(await fetch(`${documentUrl(id)}/source-page-locate?${params}`, {signal}));
}

/** 원본에서 찾은 줄(파서와 별개로 읽은 원본 글자). cell은 통합문서에서 처음 나온 셀. */
export type SourceHit = { unit: string; label: string; page: number | null; sheet: string | null; ref: string; row: number | null; text: string; count: number; cell?: string };
export type SourceFind = { hits: SourceHit[]; total: number; more: boolean; truncated: boolean; no_text_units: number; no_text_labels: string[]; method: string; basis?: SourceBasis };
export async function findSourceText(id: string, text: string, ignoreSpaces: boolean, signal: AbortSignal, limit = 200, run?: string): Promise<SourceFind> {
  const params: Record<string, string> = { find: text, limit: String(limit) };
  if (ignoreSpaces) params.ignore_spaces = 'true';
  return readResponse<SourceFind>(await fetch(sourceTextUrl(id, params, run), {signal}));
}

export type VerifySpot = {
 key: string; id?: string; rank?: number; severity: 'high' | 'medium' | 'low'; kind: string; message: string; unit: string; label: string;
 page: number | null; sheet: string | null; cell: string | null; ref: string; line: number | null; line_end: number | null;
 source: string; source_hit: string; result: string; result_hit: string; result_role?: 'same' | 'before'; source_layer?: string;
 /** 표 구조 의심점(PDF): 글이 놓인 방향의 쪽 좌표(왼쪽, 위, 오른쪽, 아래) */
 bbox?: number[];
 /** 이 자리를 모델로 다시 읽은 마지막 기록 */
 reading?: SpotReading;
};
/** 모델에 그림만 보내 받은 답. *_absent는 원본 글자·결과의 값 가운데 답에 없는 것 */
export type SpotReading = { text: string; model: string; same_model: boolean; created_at: string; source_absent: string[]; result_absent: string[]; source_values: number; result_values: number };
export async function rereadSpot(id: string, ref: string, run?: string): Promise<SpotReading> {
 return readResponse(await fetch(`${documentUrl(id)}/verify/spots/${encodeURIComponent(ref)}/reading${run ? `?run=${encodeURIComponent(run)}` : ''}`, { method: 'POST' }));
}
export type VerifyUnit = { key: string; label: string; page: number | null; sheet: string | null; kind: string; note: string; source_chars: number;
 matched_chars: number; coverage: number | null; numbers_missing: number; numbers_extra: number; spots: number; state: string; result_lines: number[] };
export type QcReason = { code: string; message: string; blocking: boolean; [key: string]: unknown };
export type QcCheck = { id: string; label: string; state: 'done' | 'partial' | 'unverified' | string; detail?: string; method?: string;
 source_layer?: string; derived_from?: string; units?: number; checked?: number; excluded?: number; unverified?: number;
 /** 다른 근거로 다시 본 항목(target이 있는 것)의 수. shares: 파서와 함께 쓰는 근거 */
 target?: number; agreed?: number; conflict?: number; shares?: string };
export type QcGate = { state: Exclude<QcState, 'pending' | 'unavailable'>; label: string; reasons: QcReason[]; unresolved: number; unresolved_high: number;
 open_reviews: number; wrong_reviews: number; note?: string };
export type VerifyResult = {
 id: string; run_id: string; is_latest: boolean; method: string; format: string; parser: string;
 summary: { units: number; checked: number; source_chars: number; matched_chars: number; coverage: number | null; spots: number; high: number; medium: number; low: number; scan_units: number };
 units: VerifyUnit[]; spots: VerifySpot[]; spots_total: number; top: string[]; notes: string[];
 rule_version?: string; document_status?: string; spots_matched?: number; page?: { offset: number; limit: number; order: string; next: number | null };
 top_spots?: VerifySpot[]; gate?: QcGate; reasons?: QcReason[]; checks?: QcCheck[]; verdicts?: Record<string, string>;
};
export type VerifyQuery = { severity?: ('high' | 'medium' | 'low')[]; unit?: string; order?: 'priority' | 'document'; offset?: number; limit?: number; unreviewed?: boolean };
export async function getVerify(id: string, run: string | undefined, signal?: AbortSignal, query: VerifyQuery = {}): Promise<VerifyResult> {
 const params = new URLSearchParams();
 if (run) params.set('run', run);
 if (query.severity?.length) params.set('severity', query.severity.join(','));
 if (query.unit) params.set('unit', query.unit);
 if (query.order) params.set('order', query.order);
 if (query.offset) params.set('offset', String(query.offset));
 if (query.limit) params.set('limit', String(query.limit));
 if (query.unreviewed) params.set('unreviewed', 'true');
 const text = params.toString();
 const body = await readResponse<VerifyResult>(await fetch(`${documentUrl(id)}/verify${text ? `?${text}` : ''}`, signal ? {signal} : undefined));
 if (!Array.isArray(body.spots)) throw new Error('자동 대조의 응답 형식을 확인할 수 없습니다.');
 return body;
}
export async function getVerifySpot(id: string, ref: string, run: string | undefined, signal?: AbortSignal): Promise<VerifySpot & { run_id: string }> {
 const query = run ? `?run=${encodeURIComponent(run)}` : '';
 return readResponse(await fetch(`${documentUrl(id)}/verify/spots/${encodeURIComponent(ref)}${query}`, signal ? {signal} : undefined));
}

export type QcSummary = { rule_version: string; documents: number; taken_out?: number; parsed: number; qc_done: number; qc_pending: number; qc_unavailable: number;
 states: Record<'needs_review' | 'undetermined' | 'no_findings' | 'pass_candidate', number>; not_parsed: Record<string, number>; human_decided: number; processing: number;
 previous_results?: Record<string, number>;
 qc_stale?: number; reverify?: { state: 'idle' | 'running' | 'done' | 'failed' | 'stopped'; total: number; stale: number; done: number; failed: number; rule_version: string } };
export async function getQcSummary(signal?: AbortSignal): Promise<QcSummary> {
 return readResponse<QcSummary>(await fetch('/api/live/qc-summary', signal ? {signal} : undefined));
}

export async function getLiveDocument(id:string, signal:AbortSignal):Promise<LiveDoc> {
 return readResponse<LiveDoc>(await fetch(documentUrl(id),{signal}));
}

export type HistoryEntry = { created_at: string; status: string; message: string };
export async function getDocumentHistory(id: string, signal: AbortSignal): Promise<HistoryEntry[]> {
 const body = await readResponse<{history: HistoryEntry[]}>(await fetch(`${documentUrl(id)}/history`, {signal}));
 return body.history;
}

function readBytes(file:File) {
 return new Promise<ArrayBuffer>((resolve,reject)=>{
  const reader=new FileReader();
  reader.onload=()=>resolve(reader.result as ArrayBuffer);
  reader.onerror=()=>reject(new Error('브라우저가 이 파일을 읽지 못했습니다. 보안 프로그램이 막았거나 파일이 잠겨 있을 수 있습니다.'));
  reader.readAsArrayBuffer(file);
 });
}

/** 고객사 보안 프로그램이 multipart 파일 전송을 막아, 파일 바이트를 본문 그대로 보낸다. */
export async function uploadLiveDocument(file:File):Promise<LiveDoc> {
 return readResponse<LiveDoc>(await fetch(`${DOCUMENTS_URL}?${new URLSearchParams({filename:file.name})}`,
  {method:'POST',headers:{'Content-Type':'application/octet-stream'},body:await readBytes(file)}));
}

export async function getParseSettings(signal?: AbortSignal): Promise<ParsePolicy[]> {
 return (await readResponse<{ policies: ParsePolicy[] }>(await fetch('/api/live/parse-settings', { signal }))).policies;
}

export type EdgeCaseKind = 'rule' | 'setting' | 'person';
/** 엣지 케이스 한 항목(서버 app/edge_cases.py): 문서의 함정, 흔한 파서 결과, 콘솔의 처리와 그 처리를 고정한 시험·합성 표본. */
export type EdgeCase = { id: string; group: string; title: string; trap: string; failure: string; handling: string; kind: EdgeCaseKind;
  check: string; tests: string[]; samples: string[];
  policy: { key: PolicyKey; label: string; default: string; value?: string; choices: { value: string; label: string }[] } | null };
export type EdgeCaseCatalog = { cases: EdgeCase[]; groups: string[]; kinds: Record<EdgeCaseKind, string> };

export async function getEdgeCases(signal?: AbortSignal): Promise<EdgeCaseCatalog> {
  return readResponse<EdgeCaseCatalog>(await fetch('/api/live/edge-cases', { signal }));
}

export type WitnessExample = { label: string; checks: string[]; question: string; method: string; original: string[]; parsed: string[]; finding: string; review: string; limit: string; test: string };
export type FlowStage = { id: string; title: string; headline: string; does: string; limit: string; phase: 'read' | 'check'; basis?: string; looks?: string[]; examples?: WitnessExample[]; jobs?: string[]; formats: string[]; absent: string;
  branch: { to: 'model' | 'person'; title: string; when: string; then: string } | null;
  scene: { source: string[]; result: string[]; naive: string[]; note: string; box: [number, number, number, number] | null;
    hidden?: [string, [number, number, number, number]] | null; sample: string | null; test: string | null } | null;
  policies: { key: PolicyKey; label: string; value: string }[]; cases: { id: string; title: string; kind: EdgeCaseKind }[]; code: string[] };
export type CheckLevel = 'twice' | 'once' | 'person' | 'unread' | 'none';
export type FlowFamily = { id: string; label: string; formats: string[]; summary: string; stages: FlowStage[]; checks: { level: CheckLevel; note: string }[] };
/** 형식마다 원본이 결과가 되고 확인되기까지의 단계(서버 app/parser_flow.py)와 이 PC의 모델 연결 상태. */
/** 모델이 맡는 일. 연결은 하나이고, document·general은 그 종류를 연결했을 때 이 일을 하는지, on은 지금 파싱 설정이 켰는지다. */
export type ModelJob = { id: string; title: string; short: string; when: string; guard: string; document: boolean; general: boolean; policy: PolicyKey | null; on: boolean };
export type ParserFlowListing = { flows: FlowFamily[]; jobs?: ModelJob[]; questions: string[]; levels: Record<CheckLevel, string>; measures: { label: string; found: number; total: number }[];
  outcomes?: { label: string; detail: string }[];
  model: { configured: boolean; kind?: 'document' | 'general' | null; reader?: boolean }; pdf_layout_model: boolean };

export async function getParserFlow(signal?: AbortSignal): Promise<ParserFlowListing> {
  const listing = await readResponse<ParserFlowListing>(await fetch('/api/live/parser-flow', { signal }));
  if (!Array.isArray(listing?.flows) || !listing.flows.length) throw new Error('파서 플로우의 응답 형식을 확인할 수 없습니다.');
  return listing;
}

/** 값이 null이면 저장값을 지워 .env·추천 기본값으로 돌린다. */
export async function saveParseSettings(values: Partial<Record<PolicyKey, string | null>>): Promise<ParsePolicy[]> {
 return (await readResponse<{ policies: ParsePolicy[] }>(await fetch('/api/live/parse-settings', {
  method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ values }) }))).policies;
}

export type ChunkFinding = { key?: string; id?: string | null; severity?: string; kind?: string; message?: string; page?: number | null; sheet?: string | null; cell?: string | null;
  line?: number | null; review?: { id: number; status: string } | null };
export type StoredChunk = { index: number; text: string; start: number; end: number; line: number; line_end: number; kind: string; chars: number; est_tokens: number;
  flags: string[]; page?: number | null; heading_path?: string[]; regions?: { page?: number; sheet?: string }[];
  qc?: ChunkFinding[]; qc_total?: number; qc_counts?: { wrong: number; unclear: number; open: number } };
export type ChunkStrategy = { kind: string; name: string; params: Record<string, unknown> };
/** 저장 청크: none(성공한 파싱 없음) · pending(나누는 중) · failed(나누지 못함) · ready */
export type ChunkEmbedding = { storage?:'local'|'milvus'; collection?:string; collection_id?:string; db?:string; model: string; connection: string; dims: number; count: number; created_at: string };
export type DocChunks = { revision?: string; custom?: boolean; embedding?: ChunkEmbedding | null; state: 'none' | 'pending' | 'failed' | 'ready'; strategy: ChunkStrategy; strategy_label: string; run_id: string | null; is_stale: boolean;
  chunks: StoredChunk[]; error: string | null; created_at: string | null; indexing?: boolean;
  qc: { state?: string; label?: string; unresolved?: number | null; attached: number; wrong: number; unclear: number } | null };

export async function getDocumentChunks(id:string, signal?:AbortSignal):Promise<DocChunks> {
 return readResponse<DocChunks>(await fetch(`${documentUrl(id)}/chunks`, {signal}));
}

/** 최신 성공 실행을 지금 전략으로 다시 나눈다(파싱은 다시 하지 않음). */
export async function rechunkDocument(id:string):Promise<DocChunks> {
 return readResponse<DocChunks>(await fetch(`${documentUrl(id)}/chunks`, {method:'POST'}));
}

export async function processLiveDocument(id:string, options?: ProcessOptions):Promise<LiveDoc> {
 const body = options && Object.keys(options).length ? { headers: {'Content-Type': 'application/json'}, body: JSON.stringify(options) } : {};
 return readResponse<LiveDoc>(await fetch(`${documentUrl(id)}/process`,{method:'POST', ...body}));
}

export type DocSort = 'recent' | 'updated' | 'name';
/** facets.formats의 키 ''는 확장자 없음 */
export type DocPage = { documents: LiveDoc[]; total: number; next_cursor: string | null; facets: { formats: Record<string, number>; statuses: Record<string, number> };
 legacy?: boolean; stamp?: string | null };
/** 문서 목록 변경 표식. 작업 에이전트·다른 창이 올리거나 처리한 문서를 문서함이 알아채는 데만 쓴다(목록보다 훨씬 가볍다). */
export async function getDocumentStamp(signal?: AbortSignal): Promise<string> {
 const body = await readResponse<{documents?: unknown}>(await fetch('/api/live/changes', signal ? {signal} : undefined));
 if (typeof body.documents !== 'string') throw new Error('문서 변경 표식의 응답 형식을 확인할 수 없습니다.');
 return body.documents;
}
export type QcFilter = keyof QcSummary['states'];
export type DocQuery = { q?: string; qc?: QcFilter; status?: string; format?: string | null; sort?: DocSort; cursor?: string | null; limit?: number };
export async function listDocumentPage(query: DocQuery, signal?: AbortSignal): Promise<DocPage> {
 const params = new URLSearchParams();
 if (query.q?.trim()) params.set('q', query.q.trim());
 params.set('status', query.status || 'all');
 if (query.qc) params.set('qc', query.qc);
 if (query.format !== null && query.format !== undefined) params.set('format', query.format === '' ? '-' : query.format);
 params.set('sort', query.sort ?? 'recent');
 if (query.cursor) params.set('cursor', query.cursor);
 params.set('limit', String(query.limit ?? 50));
 const body = await readResponse<DocPage>(await fetch(`${DOCUMENTS_URL}?${params}`, signal ? {signal} : undefined));
 if (!Array.isArray(body.documents)) throw new Error('문서 목록의 응답 형식을 확인할 수 없습니다.');
 if (typeof body.total !== 'number') return { documents: body.documents, total: body.documents.length, next_cursor: null, facets: { formats: {}, statuses: {} }, legacy: true };
 return body;
}
export async function getDocumentsByIds(ids: string[], signal?: AbortSignal): Promise<LiveDoc[]> {
 if (!ids.length) return [];
 const body = await readResponse<{documents: LiveDoc[]}>(await fetch(`${DOCUMENTS_URL}?ids=${encodeURIComponent(ids.join(','))}`, signal ? {signal} : undefined));
 return Array.isArray(body.documents) ? body.documents : [];
}

export async function getContained(id: string, signal: AbortSignal): Promise<Contained> {
 const body = await readResponse<Contained>(await fetch(`${documentUrl(id)}/contained`, {signal}));
 if (!Array.isArray(body?.files) || !Array.isArray(body.inside)) throw new Error('안에 든 파일 목록을 확인할 수 없습니다.');
 return body;
}

export async function getLiveResult(id:string, signal:AbortSignal):Promise<LiveResult|null> {
 const response = await fetch(`${documentUrl(id)}/result`,{signal});
 if (response.status !== 409) return readResponse<LiveResult>(response);
 let detail: unknown;
 try { detail = ((await response.json()) as {detail?:unknown}).detail; } catch { }
 // The current API lacks an error code for this case; isolate the message dependency here.
 if (detail === '완료된 파싱 결과가 없습니다.') return null;
 throw new Error(typeof detail === 'string' ? detail : '결과를 불러오지 못했습니다. (HTTP 409)');
}

/* 구조 분석은 사용자가 요청할 때만 실행한다. */
export type StructLink = { kind: string; target: string; location: string; evidence: string };
export type StructNode = { name: string; ext: string; size: number; kind: string; location: string; detected: string | null; flags: string[]; stats: Record<string, unknown>; links: StructLink[]; children: StructNode[]; hash: string | null; duplicate_of: string | null };
export type StructSummary = { documents: number; derived: number; max_depth: number; links: number; by_child_kind: Record<string, number>; by_link_kind: Record<string, number>; flags: Record<string, number>; detected: Record<string, number> };
export type LiveStructure = { id: string; name: string; format: string; inspected_at: string; root: StructNode; summary: StructSummary };

export async function inspectLiveDocument(id:string):Promise<LiveStructure> {
 return readResponse<LiveStructure>(await fetch(`${documentUrl(id)}/structure`,{method:'POST'}));
}
export async function getLiveStructure(id:string, signal?:AbortSignal):Promise<LiveStructure|null> {
 const response = await fetch(`${documentUrl(id)}/structure`,{signal});
 if (response.status === 409) return null;
 return readResponse<LiveStructure>(response);
}

export type ImportRoot = { index: number; path: string; name: string };
/** setting: 허용 폴더를 정하는 .env 항목 이름 */
export type ImportRoots = { roots: ImportRoot[]; notes: string[]; default: boolean; setting: string };
export type ImportFileState = 'ready' | 'no_parser' | 'empty';
export type ImportExisting = { id: string; seq: number | null; status: string };
export type ImportFile = { path: string; name: string; format: string; size_bytes: number; modified_at: string; state: ImportFileState; existing: ImportExisting[] };
export type ImportListing = { root: number; path: string; parent: string | null; recursive: boolean; folders: {name: string; path: string}[]; files: ImportFile[]; truncated: boolean };
export type ImportItem = { path: string; outcome: 'imported' | 'reused' | 'failed'; document?: LiveDoc | null; reason?: string | null };
const IMPORT_URL = '/api/live/import';

export async function getImportRoots(signal?: AbortSignal): Promise<ImportRoots> {
 const body = await readResponse<ImportRoots>(await fetch(`${IMPORT_URL}/roots`, {signal}));
 if (!Array.isArray(body.roots)) throw new Error('허용 폴더 응답 형식을 확인할 수 없습니다.');
 return body;
}

export async function listImportEntries(root: number, path: string, recursive: boolean, signal?: AbortSignal): Promise<ImportListing> {
 const params = new URLSearchParams({root: String(root), path, recursive: String(recursive)});
 const body = await readResponse<ImportListing>(await fetch(`${IMPORT_URL}/entries?${params}`, {signal}));
 if (!Array.isArray(body.files) || !Array.isArray(body.folders)) throw new Error('폴더 목록 응답 형식을 확인할 수 없습니다.');
 return body;
}

export async function importFromFolder(root: number, paths: string[]): Promise<ImportItem[]> {
 const body = await readResponse<{items: ImportItem[]}>(await fetch(IMPORT_URL, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({root, paths})}));
 if (!Array.isArray(body.items)) throw new Error('가져오기 응답 형식을 확인할 수 없습니다.');
 return body.items;
}

export type SampleMode = 'priority' | 'random';
export type QcSample = {
 mode: SampleMode; seed: number; population: number; high: number; rule_version: string;
 items: Array<{ id: string; seq: number; name: string; format: string; run_id: string; check: string | null;
   severity: 'high' | 'medium' | 'low' | null; kind: string; group_size: number }>;
};

export async function getQcSample(mode: SampleMode, limit: number, seed: number, signal: AbortSignal) {
 const query = new URLSearchParams({ mode, limit: String(limit), seed: String(seed) });
 return readResponse<QcSample>(await fetch('/api/live/qc-sample?' + query, { signal }));
}

type QcExample = {id: string; seq: number; run_id: string; check: string};
export type QcVerdict = 'open' | 'wrong' | 'correct' | 'unclear';
export type QcPattern = Record<QcVerdict, number> & {
 format: string; severity: 'high' | 'medium' | 'low'; kind: string;
 documents: number; open_documents: number; examples: Partial<Record<QcVerdict, QcExample[]>>;
};
export type QcPatterns = {documents: number; affected: number; spots: number; omitted: number; rule_version: string; groups: QcPattern[]};

export async function getQcPatterns(seed: number, signal: AbortSignal) {
 return readResponse<QcPatterns>(await fetch('/api/live/qc-patterns?seed=' + seed, {signal}));
}
