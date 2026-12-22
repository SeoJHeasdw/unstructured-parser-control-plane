import type { OcrTiming } from './api/live';
import { duration, ocrMetrics } from './documentMetrics';

export function OcrTimingDetails({ timing, total }: { timing?: OcrTiming | null; total?: number | null }) {
  if (!timing) return null;
  if (!('request_ms' in timing)) return <p className="ocr-timing">OCR 모델 호출 0회 · {timing.reused
    ? `쪽·그림 ${timing.reused}장은 같은 그림을 전에 읽은 결과를 다시 썼습니다.`
    : '이 실행에서 모델에 보낸 쪽이나 그림이 없습니다.'}</p>;
  const t = timing;
  const counts = ocrMetrics({ocr_calls:t.page_calls + t.picture_calls + (t.table_calls ?? 0), ocr_descriptions:t.description_calls, ocr_retries:t.retries});
  return <details className="ocr-timing">
    <summary>OCR 처리 시간{total != null && ` · 파싱 ${duration(total)}`} · {counts} · 요청 중 {duration(t.request_ms)}</summary>
    <dl>
      <div><dt>모델 호출 {t.calls}회</dt><dd>쪽 {t.page_calls}회 · 그림 {t.picture_calls}회 · 설명 {t.description_calls}회{!!t.table_calls && ` · 표 칸 나누기 ${t.table_calls}회`}</dd></div>
      {!!t.reused && <div><dt>다시 쓴 결과 {t.reused}장</dt><dd>같은 그림을 전에 읽은 결과라 모델을 부르지 않음</dd></div>}
      <div><dt>총 요청 {t.calls + t.retries}회</dt><dd>재시도 {t.retries}회 포함</dd></div>
      <div><dt>동시 요청</dt><dd>최대 {t.peak}건 · 설정 {t.concurrency}건</dd></div>
      <div><dt>호출당 중앙값</dt><dd>{duration(t.median_ms)}</dd></div>
      <div><dt>가장 긴 호출</dt><dd>{t.slowest_page}쪽 · {duration(t.slowest_ms)}</dd></div>
      <div><dt>재시도 대기 포함</dt><dd>{duration(t.active_ms)}</dd></div>
      <div><dt>요청 오류</dt><dd>시간 초과 {t.timeouts}회 · 429 응답 {t.rate_limited}회 · 5xx 응답 {t.server_errors}회</dd></div>
    </dl>
    {t.thoughts > 0 && <p>응답 {t.thoughts}건에 모델의 추론 내용이 포함됐습니다. 추론이 켜져 있으면 응답이 길어질 수 있습니다.</p>}
    <p>동시 요청 설정은 함께 도는 파서 전체가 나눠 씁니다. 다른 문서의 요청이 끝나기를 기다린 시간은 요청 시간에 넣지 않습니다.</p>
    <p>파싱 시간에서 접수 후 대기와 자동 대조는 제외합니다. 요청 시간은 연결과 전송, 응답 대기를 포함하며 겹친 구간은 한 번만 셉니다. 호출별 시간에는 재시도 대기도 들어갑니다.</p>
  </details>;
}
