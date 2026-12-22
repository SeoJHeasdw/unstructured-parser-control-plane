import { useId } from 'react';
import { CheckCircle2, Trash2, TriangleAlert } from 'lucide-react';
import { Modal } from './ui';

export const RESET_REMOVED: [string, string][] = [
  ['documents.sqlite3', '문서 목록·파싱 이력·대조 원장·검수 요청(V번호)·원천 장부'],
  ['uploads', '올리거나 가져온 원본의 사본'],
  ['results', '파싱 결과'],
  ['structure', '구조 분석 결과'],
  ['ocr-readings.sqlite3', 'OCR 모델이 읽은 글(같은 그림을 다시 묻지 않으려고 남긴 것)'],
  ['work', '처리 중 임시 파일'],
  ['agent', '에이전트 호출 기록·묶음(B번호)·원본 경로 대응'],
  ['retrieval', '청킹·임베딩 평가 결과·평가 질문·임베딩 캐시'],
];
const KEPT = [
  '모델 연결·파싱 설정과 .env',
  '데이터 표준 사전',
  '허용 폴더·samples의 원래 파일',
  'OpenCode 작업 폴더 설정',
  '설치(.venv·화면 빌드·PDF 모델)',
  '이 브라우저에 저장한 화면 설정',
];

export function ResetGuide({ onClose }: { onClose: () => void }) {
  const id = useId();
  return <Modal open onClose={onClose} title="데이터 초기화"
    subtitle="콘솔을 종료한 뒤 설치 폴더에서 직접 실행합니다."
    footer={<button className="button-secondary" onClick={onClose}>닫기</button>}>
    <div className="reset-notice" role="note">
      <TriangleAlert size={18} aria-hidden="true"/>
      <span><strong>초기화하면 되돌릴 수 없습니다.</strong> 실행 전에 아래 목록을 확인하세요.</span>
    </div>
    <ol className="reset-steps">
      <li>실행 창에서 <kbd>Ctrl</kbd> + <kbd>C</kbd>로 콘솔을 종료하고 OpenCode도 닫습니다.</li>
      <li>설치 폴더에서 <code>reset.cmd</code>를 실행합니다. <small>macOS·Linux·Git Bash는 <code>./reset.sh</code></small></li>
      <li>삭제할 목록과 건수를 확인한 뒤 <code>yes</code>를 입력합니다.</li>
      <li><code>run.cmd</code>로 콘솔을 다시 시작합니다. <small>macOS·Linux·Git Bash는 <code>./run.sh</code></small>
        <small>문서·묶음·검수 요청 번호(D·B·V)가 1부터 다시 시작하므로 OpenCode는 새 세션을 엽니다.</small></li>
    </ol>
    <div className="reset-scope">
      <section aria-labelledby={`${id}-removed`}>
        <h3 id={`${id}-removed`}><Trash2 size={15} aria-hidden="true"/>삭제되는 데이터</h3>
        <p>위치 <code>runtime</code> 또는 <code>DOCOPS_RUNTIME_DIR</code></p>
        <ul>{RESET_REMOVED.map(([name, label]) => <li key={name}><span>{label}</span><code>{name}</code></li>)}</ul>
      </section>
      <section aria-labelledby={`${id}-kept`}>
        <h3 id={`${id}-kept`}><CheckCircle2 size={15} aria-hidden="true"/>유지되는 파일과 설정</h3>
        <ul>{KEPT.map(item => <li key={item}><span>{item}</span></li>)}</ul>
      </section>
    </div>
    <details className="reset-dictionaries">
      <summary>표준 사전 한 종류만 초기화하기</summary>
      <p>사전 PC에서 승인 대기 건을 처리하고 콘솔을 종료한 뒤, 설치 폴더에서 아래 명령 중 하나만 실행합니다.
        대상과 건수를 확인하고 <code>yes</code>를 입력합니다.</p>
      <div>{['단어', '용어', '도메인'].map(kind => <code key={kind}>gov_reset.cmd --{kind}</code>)}</div>
      <p>macOS·Linux에서는 <code>./gov_reset.sh</code>에 같은 옵션을 붙입니다.
        일반 사전의 삭제 상태 항목까지 비우며 복원할 수 없습니다. 다른 사전과 승인 이력, 원천 매핑, 업무 자료는 유지됩니다.</p>
    </details>
  </Modal>;
}
