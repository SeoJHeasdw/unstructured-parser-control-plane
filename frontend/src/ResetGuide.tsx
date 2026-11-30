import { useId } from 'react';
import { CheckCircle2, Trash2 } from 'lucide-react';
import { Modal } from './ui';

export const RESET_REMOVED: [string, string][] = [
  ['documents.sqlite3', '문서 목록·파싱 이력·대조 원장·검수 요청(V번호)'],
  ['uploads', '올리거나 가져온 원본의 사본'],
  ['results', '파싱 결과'],
  ['structure', '구조 분석 결과'],
  ['work', '처리 중 임시 파일'],
  ['agent', '에이전트 호출 기록·묶음(B번호)·원본 경로 대응'],
  ['retrieval', '청킹·임베딩 평가 결과·평가 질문·임베딩 캐시'],
];
const KEPT = [
  '모델 연결 설정(settings)과 .env',
  '허용 폴더·samples의 원래 파일',
  'OpenCode 작업 폴더 설정',
  '설치(.venv·화면 빌드·PDF 모델)',
  '이 브라우저의 예시 화면 설정',
];

export function ResetGuide({ onClose }: { onClose: () => void }) {
  const id = useId();
  return <Modal open onClose={onClose} title="데이터 초기화"
    subtitle="콘솔이 켜져 있는 동안에는 지울 수 없어서, 이 화면은 방법만 안내합니다. 지우는 일은 콘솔을 끈 뒤 설치 폴더의 초기화 명령이 합니다."
    footer={<button className="button-secondary" onClick={onClose}>닫기</button>}>
    <ol className="reset-steps">
      <li>콘솔 실행 창에서 <kbd>Ctrl</kbd>+<kbd>C</kbd>로 끄고, OpenCode도 닫습니다.</li>
      <li>설치 폴더의 <code>reset.cmd</code>를 실행합니다. <small>macOS·Linux·Git Bash는 <code>./reset.sh</code></small></li>
      <li>지울 목록과 건수를 확인하고 <code>yes</code>를 입력합니다. <strong>되돌릴 수 없습니다.</strong></li>
      <li><code>run.cmd</code>로 다시 띄웁니다. 문서·묶음·검수 요청 번호(D·B·V)는 1부터 다시 매기므로 OpenCode는 새 세션으로 시작합니다.</li>
    </ol>
    <div className="reset-scope">
      <section aria-labelledby={`${id}-removed`}>
        <h3 id={`${id}-removed`}><Trash2 size={15} aria-hidden="true"/>지우는 것 <small>runtime 또는 DOCOPS_RUNTIME_DIR 안</small></h3>
        <ul>{RESET_REMOVED.map(([name, label]) => <li key={name}><span>{label}</span><code>{name}</code></li>)}</ul>
      </section>
      <section aria-labelledby={`${id}-kept`}>
        <h3 id={`${id}-kept`}><CheckCircle2 size={15} aria-hidden="true"/>남기는 것</h3>
        <ul>{KEPT.map(item => <li key={item}><span>{item}</span></li>)}</ul>
      </section>
    </div>
  </Modal>;
}
