import type { LiveDoc, OcrCounts, ParseRun } from './api/live';

export function displaySize(bytes: number) {
  if (!Number.isFinite(bytes) || bytes < 0) return '크기 미확인';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}

export function duration(ms: number) {
  if (ms < 1000) return `${ms} ms`;
  const tenths = Math.round(ms / 100);
  return tenths < 600 ? `${tenths / 10}초` : `${Math.floor(tenths / 600)}분 ${(tenths % 600) / 10}초`;
}

export function originalSize(doc: LiveDoc) {
  return displaySize(doc.size_bytes) + (doc.pdf_pages ? ` · ${doc.pdf_pages.toLocaleString('ko-KR')}쪽` : '');
}

export function ocrMetrics({ocr_calls, ocr_descriptions, ocr_retries}: OcrCounts) {
  if (ocr_calls == null) return 'OCR 기록 없음';
  const parts = [`OCR ${ocr_calls.toLocaleString('ko-KR')}건`];
  if (ocr_descriptions) parts.push(`그림 설명 ${ocr_descriptions.toLocaleString('ko-KR')}건`);
  if (ocr_retries) parts.push(`재시도 ${ocr_retries.toLocaleString('ko-KR')}회`);
  return parts.join(' · ');
}

export function documentMetrics(doc: LiveDoc, run?: ParseRun) {
  if (!run && doc.status !== 'completed') return originalSize(doc);
  const ms = run ? run.duration_ms : doc.last_duration_ms;
  const parts = [originalSize(doc)];
  if (ms != null) parts.push(`파싱 ${duration(ms)}`);
  if (doc.format === 'PDF') parts.push(ocrMetrics(run ?? doc));
  return parts.join(' · ');
}
