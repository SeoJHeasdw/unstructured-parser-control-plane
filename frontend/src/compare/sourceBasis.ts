import type { SourceBasis } from '../api/live';

/** 원본 글자를 읽은 조건 한 줄(실행의 파싱 설정인지, 기록이 없어 그 전 동작으로 읽은 항목). */
export function sourceBasisNote(basis?: SourceBasis): string {
  if (!basis) return '';
  if (!basis.run_id) return '문서 기본 보기(추천 파싱 설정)';
  const legacy = basis.legacy.length ? ` · 기록이 없는 ${basis.legacy.join(', ')}는 그 항목이 생기기 전 동작으로 읽음` : '';
  return `실행 ${basis.run_id.slice(0, 6)}의 파싱 설정으로 읽음${legacy}`;
}
