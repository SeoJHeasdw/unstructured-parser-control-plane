import type { LiveDoc } from './api/live';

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

export function documentMetrics(doc: LiveDoc) {
  return originalSize(doc) + (doc.status === 'completed' && doc.last_duration_ms != null ? ` · 파싱 ${duration(doc.last_duration_ms)}` : '');
}
