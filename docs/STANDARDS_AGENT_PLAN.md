# 대량 용어 추천 구현 작업표

**현재 위치 · 4단계 통합 검토와 신청 API 완료, 다음은 5단계 대화와 작업표**

원천 매핑 현황에서 저장한 대량 초안은 일반 사전 [실행 API](API_AND_DATA_CONTRACT.md#대량-추천-실행과-복구)로 명시적으로 시작한다. [묶음별 격리와 검색](API_AND_DATA_CONTRACT.md#묶음별-자료와-검색), [통합 검토·원천 반영·신청](API_AND_DATA_CONTRACT.md#대량-후보-통합-검토와-신청)까지 구현했다. 실행·검토 화면과 대량 대화는 아직 없다. 기존 초안과 브라우저에서 두 행씩 실행하는 100행 등록은 유지했다.

**검증 · 2026-12-20** 백엔드 전체 회귀 시험은 2단계 1,134개, 3단계 1,142개, 4단계 1,160개 통과(각 경고 11건). 매 단계 프론트 타입 검사·404개 시험·빌드 통과. 남은 실패 없음. 실제 게이트웨이·고객 자료는 쓰지 않았다. Windows와 현장 비용·속도·품질은 미확인이다.

- [실행 시험](../backend/tests/test_recommendation_runner.py)에서 합성 5만 행 중 243행·3묶음, 자료 1건 732회와 자료 없음 489회 전송을 확인했다. 전송 여부 미확인은 자동 재전송하지 않는다. 루프백 서버에서 응답 전 클라이언트를 닫아도 10행 작업 두 건이 각각 21회 전송으로 완료됐다. 최대 동시 전송은 2건이었다.
- [격리 시험](../backend/tests/test_recommendation_context.py)에서 같은 약어의 서로 다른 테이블을 8회 전송했고 미선택 자료와 다른 묶음의 파일명·폴더 설명·본문 유입은 0건이었다. 1단계 커밋 `7133f3a`의 임시 DB에서도 초안 복원과 명시적 시작을 확인했다.
- [통합 검토 시험](../backend/tests/test_recommendation_review.py)에서 185·186행의 한 용어와 101행 전체의 한 용어를 각각 한 건으로 신청했다. 동명 이의·스키마·기존 승인본 충돌, 직접 편집값 교체, 추가 검토 예산, 자료·사전·후보·원천 판 변경, 동시 신청·저장 실패 롤백과 승인 키 경계를 확인했다.

## 다음 세션에 그대로 쓸 요청

> docs/STANDARDS_AGENT_PLAN.md의 현재 위치에서 5단계 대화와 작업표를 진행해 줘. 4단계까지의 서버 API와 기존 100행 등록을 유지하고, 합성 자료·전송 대역과 실제 두 탭으로 진행 복원, 대화와 행별 재추천, 충돌 검토, 선택 적용·신청, 키보드 조작을 검증해 줘. 실제 게이트웨이와 고객 데이터는 사용하지 말고 전체 회귀 시험 후 작업표와 인수인계를 갱신해 줘.

## 다음 시작점 · 5단계

1. `git status -sb`, [설계 §7~8](STANDARDS_AGENT_DESIGN.md), [실제 API 계약](API_AND_DATA_CONTRACT.md#대량-추천-실행과-복구)을 대조한다. [RecommendationDialog.tsx](../frontend/src/standards/RecommendationDialog.tsx)와 [recommendations.ts](../frontend/src/standards/recommendations.ts)는 초안까지 연결돼 있다. 최근 목록에서 작업 ID로 요약·행을 복원하고, 실행 중 `events?after=`의 다음 번호를 이용한다. `revision`은 원천 목록 판이고 실행 제어는 `job_revision`을 쓴다.
2. [RegistrationAgent.tsx](../frontend/src/standards/RegistrationAgent.tsx)의 `useRegistrationAgent`는 기존 100행 등록 전용이다. [StandardsRegister.tsx](../frontend/src/standards/StandardsRegister.tsx)·[TermReview.tsx](../frontend/src/standards/TermReview.tsx)의 후보 표시와 신청 검토를 참고한다. 대량 실행·중지·재개는 서버가 맡는다. `unknown_delivery`의 중복 전송 확인과 직접 편집값·테이블 간 합치기·기존 승인본 변경 확인을 자동으로 넘기지 않는다.
3. [라우터](../backend/app/routers/standards.py)의 동적 `POST /recommendations/{job}/{action}` 앞에 대화 경로를 둔다. 아직 `messages`와 행별 재추천은 없다. [recommendation_runner.execute](../backend/app/standards/recommendation_runner.py)의 선행 단계 조회와 [recommendation_jobs.detail](../backend/app/standards/recommendation_jobs.py), [recommendation_review.collect](../backend/app/standards/recommendation_review.py)를 함께 확인한다. 현재 행의 세대는 1이다. 재추천할 때 원래 판과 새 세대의 추천을 섞지 않고 이미 채택한 값은 보존한다. 충돌 검토의 `reconcile`은 0행의 별도 단계다.
4. 첫 합성 입력은 [격리 시험의 prepare](../backend/tests/test_recommendation_context.py) 86·87행의 동명 후보와 [실행 시험의 create](../backend/tests/test_recommendation_runner.py) 243행이다. 두 탭 중 하나를 닫고 다른 탭에서 중지·재개, 완료 행 확인, 185·186행을 페이지를 넘겨 선택한 뒤 신청 한 건·원천 두 개를 검증한다. 일시 정지는 이미 보낸 전송의 응답을 기다린다. 승인 신청은 `choose` 응답의 `applied_version`을 모아 전체를 한 번에 보낸다.

## 이어서 할 작업

| 완료 | 단계와 설계 절 | 변경 중심 | 끝났다고 판단할 근거 |
|---|---|---|---|
| [x] | 0 · 측정 §1·6 | 등록 요청별 계측, 합성 시험과 기준표 | 요청·응답 호환, 전송별 집계, 누락과 추정 구분 |
| [x] | 1 · 대량 대상 고정 §3·7·8 | `designs.where`, `store.py`, 표준 라우터, `StandardsMapping.tsx` | 5만 행 중 327행 선택, 중복·제외·잠김·빈 시스템·목록 변경 시험. 생성만으로 모델 호출 0회. 기존 100행 작업 호환 |
| [x] | 2 · 서버 실행과 복구 §6·7 | `main.py` lifespan, 표준 전용 작업 관리자와 DB, `register.suggest` 단계 분리 | 탭 종료 후 계속 실행, 동시 시작 중복 0건, 전송 전후 강제 종료·일시 정지·재개·예산 초과 시험 |
| [x] | 3 · 격리 및 검색 §2~5 | `registration_agent.py`, `library.py`, `evidence.py`, 제한된 도구 | 서로 다른 묶음에 같은 약어와 상충 문서를 배치해 미선택 자료 유입 0건. 자료 교체 시 이전 인용 적용 차단 |
| [x] | 4 · 통합 검토와 신청 §5·8 | 후보 판·충돌 조회, `designs.grouped_changes`, `workflow.enqueue` | 다른 테이블의 동명 이의어를 자동 병합하지 않음. 페이지 경계를 넘는 동일 용어는 한 요청. 중복 신청과 판 충돌 시험 |
| [ ] | 5 · 대화와 작업표 §8 | `RegistrationAgent.tsx`, `StandardsRegister.tsx`, `TermReview.tsx` | 실제 두 탭에서 이벤트 재연결, 진행 중 검토, 행별 재추천, 중복 조회, 중단·재개, 키보드 조작 확인 |
| [ ] | 6 · 부하와 현장 확인 §6·9 | 합성 300·500행, 1·2·4 동시성 비교, Windows 점검표 | 총전송, 첫 결과 시간, 전체 시간, 지연 분포, 오류·누락·충돌, 사람 채택률을 같은 입력으로 비교 |
| [ ] | 조건부 · 추출 보강 §4 | 기존 색인에서 읽히지 않는 자료를 형식별로 집계 | 실제 근거 손실이 확인된 형식만 별도 설계. 문서 처리 경계와 명시적 파싱 원칙을 먼저 검토 |

## 세션을 마칠 때

- 이번 단계의 합성 시험과 관련 회귀 시험을 먼저 실행한다. 백엔드는 `backend/`에서 `.venv/bin/python -m pytest -q -p no:cacheprovider`, 화면은 `frontend/`에서 `npm run typecheck`, `npm test`, `npm run build`로 검증한다. 루프백 서버 시험에 필요한 실행 환경을 확인한다.
- 소스 파일을 추가·삭제하면 저장소 루트에서 `python3 scripts/console.py manifest`로 배포 목록을 맞춘다. 현재 구현으로 넘어온 부분만 API·화면 계약과 실행 안내로 옮긴다.
- 완료 칸과 맨 위 현재 위치를 갱신한다. **마지막으로 통과한 시험, 남은 실패, 다음에 열 파일·함수, 다음 합성 입력**을 짧게 남긴다. 과거 기록은 [작업 이력](HISTORY.md)에 둔다.
- 이미 끝난 단계의 설계를 다시 시작하지 않는다. 코드와 문서가 다르면 현재 구현을 먼저 확인한다. 푸시는 그 작업에서 사용자가 요청한 경우에만 한다.
