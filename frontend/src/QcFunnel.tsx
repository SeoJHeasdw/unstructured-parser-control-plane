import { useEffect, useState } from 'react';
import { ChevronRight, X, ListFilter } from 'lucide-react';
import { getQcSummary } from './api/live';
import type { QcFilter, QcSummary } from './api/live';
import { qcStateText } from './compare/QcGate';

const notParsedLabels: Record<string, string> = {
  uploaded: '실행 전', unsupported_format: '미지원', unsupported: '미지원', parser_unavailable: '파서·모델 없음', no_text: '본문 없음',
  encrypted: '암호', drm_protected: '문서 보안', drm_suspected: '보안 의심', format_mismatch: '형식 불일치', format_unrecognized: '형식 인식 실패',
  encoding_unknown: '인코딩 모름', limit_exceeded: '한도 초과', interrupted: '중단됨', internal_error: '내부 오류', parse_failed: '파싱 실패',
  failed: '실패', queue_full: '대기열 가득', worker_crashed: '파서 종료', parse_stalled: '진행 없음',
};

export const qcFilters: QcFilter[] = ['needs_review', 'undetermined', 'no_findings', 'pass_candidate'];

type Props = { revision: number; active: boolean; selected?: QcFilter; onSelect: (state?: QcFilter) => void };

export function QcFunnel({ revision, active, selected, onSelect }: Props) {
  const [summary, setSummary] = useState<QcSummary | null>(null);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    getQcSummary(controller.signal).then(body => { if (!controller.signal.aborted) setSummary(body); }).catch(() => { if (!controller.signal.aborted) setSummary(null); });
    return () => controller.abort();
  }, [revision, active]);
  if (!summary || !summary.documents || !summary.states) return selected ?
    <button className="lw-reset" onClick={() => onSelect()}>{qcStateText[selected].label} 필터 해제 <X size={14}/></button> : null;
  const notParsed = Object.entries(summary.not_parsed ?? {}).sort((a, b) => b[1] - a[1]);
  const notParsedTotal = notParsed.reduce((sum, [, count]) => sum + count, 0);
  const previousTotal = Object.values(summary.previous_results ?? {}).reduce((sum, count) => sum + count, 0);
  const steps = [
    { label: '반입 전체', value: summary.documents, note: summary.taken_out ? `첨부·ZIP에서 ${summary.taken_out.toLocaleString('ko-KR')}` : undefined,
      tip: summary.taken_out ? '메일 첨부와 ZIP 속 파일은 꺼내서 별도 문서로 셉니다.' : undefined },
    { label: '파싱 완료', value: summary.parsed, note: [notParsedTotal ? `못 함 ${notParsedTotal}` : '', previousTotal ? `이전 성공본만 ${previousTotal}` : ''].filter(Boolean).join(' · ') || undefined,
      tip: [notParsed.map(([key, count]) => `${notParsedLabels[key] ?? key} ${count}`).join(' · '),
        previousTotal ? `이전 성공본만 있는 문서 ${previousTotal}개(지금 처리 중·실패)는 이전 판정을 보존하되 현재 수에 넣지 않습니다.` : ''].filter(Boolean).join(' / ') },
    { label: '자동 대조', value: summary.qc_done,
      note: summary.reverify?.state === 'running' ? `규칙 변경 · 다시 대조 ${summary.reverify.done}/${summary.reverify.total}`
        : summary.qc_stale ? `규칙 변경 ${summary.qc_stale}` : summary.qc_pending ? `미평가 ${summary.qc_pending}` : summary.qc_unavailable ? `대조 불가 ${summary.qc_unavailable}` : undefined,
      tip: '최신 성공 실행을 원본 글자와 대조한 문서. 대조 규칙이 바뀌면 서버가 시작할 때 기존 실행을 다시 대조합니다(이전 판정은 그대로). 미평가는 원문 대조를 열면 계산합니다.' },
  ];
  return <section className="qc-funnel" aria-label="처리 깔때기">
    <div className="qc-funnel-states" role="group" aria-label="전체 문서 검수 판정 필터">
      {qcFilters.map(state => {
        const count = summary.states[state] ?? 0;
        const value = count.toLocaleString('ko-KR') + '건';
        const current = selected === state;
        const {label, tip} = qcStateText[state];
        return <button key={state} className={'qc-funnel-state is-' + state} aria-pressed={current} aria-label={`${label} ${value}`}
          disabled={!count && !current} data-tip={tip + (current ? ' 다시 누르면 필터를 해제합니다.' : '')}
          onClick={() => onSelect(current ? undefined : state)}>
          {current ? <X size={14} aria-hidden="true"/> : state === 'needs_review' && <ListFilter size={15} aria-hidden="true"/>}
          <span>{label}</span><b className="ui-num">{value}</b>
        </button>;
      })}
    </div>
    <ol aria-label="전체 문서 처리 현황">
      {steps.map((step, index) => <li key={step.label} data-tip={step.tip || undefined}>
        {index > 0 && <ChevronRight size={14} aria-hidden="true" className="qc-funnel-arrow" />}
        <span className="qc-funnel-step"><small>{step.label}</small><b className="ui-num">{step.value.toLocaleString('ko-KR')}</b>{step.note && <em>{step.note}</em>}</span>
      </li>)}
    </ol>
    <p>전체 문서 기준입니다. 통과 후보도 사람이 최종 확인합니다.{summary.human_decided ? ` 사람 판정이 있는 문서 ${summary.human_decided}개.` : ''}</p>
  </section>;
}
