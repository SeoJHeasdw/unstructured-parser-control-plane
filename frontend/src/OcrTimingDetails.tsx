import type { OcrTiming } from './api/live';
import { duration } from './documentMetrics';

export function OcrTimingDetails({ timing, total }: { timing?: OcrTiming | null; total?: number | null }) {
  if (!timing) return null;
  if (!('request_ms' in timing)) return <p className="ocr-timing">OCR 모델 호출 0회 · 이 실행에서 모델에 보낸 쪽이나 그림이 없습니다.</p>;
  const t = timing;
  return <details className="ocr-timing">
    <summary>OCR 처리 시간{total != null && ` · 파싱 ${duration(total)}`} · 요청 중 {duration(t.request_ms)} · 재시도 {t.retries}회</summary>
    <dl>
      <div><dt>모델 호출 {t.calls}회</dt><dd>쪽 {t.page_calls}회 · 그림 {t.picture_calls}회 · 설명 {t.description_calls}회</dd></div>
      <div><dt>동시 요청</dt><dd>최대 {t.peak}건 · 설정 {t.concurrency}건</dd></div>
      <div><dt>호출당 중앙값</dt><dd>{duration(t.median_ms)}</dd></div>
      <div><dt>가장 긴 호출</dt><dd>{t.slowest_page}쪽 · {duration(t.slowest_ms)}</dd></div>
      <div><dt>재시도 대기 포함</dt><dd>{duration(t.active_ms)}</dd></div>
      <div><dt>요청 오류</dt><dd>시간 초과 {t.timeouts}회 · 429 응답 {t.rate_limited}회 · 5xx 응답 {t.server_errors}회</dd></div>
    </dl>
    {t.thoughts > 0 && <p>응답 {t.thoughts}건에 모델의 추론 내용이 포함됐습니다. 추론이 켜져 있으면 응답이 길어질 수 있습니다.</p>}
    <p>파싱 시간에서 접수 후 대기와 자동 대조는 제외합니다. 요청 시간은 연결과 전송, 응답 대기를 포함하며 겹친 구간은 한 번만 셉니다. 호출별 시간에는 재시도 대기도 들어갑니다.</p>
  </details>;
}
