# 대량 용어 추천 구현 작업표

**현재 위치 · 1단계 대량 대상 고정 완료, 다음은 2단계 서버 실행과 복구**

원천 매핑 현황의 ‘대량 추천 준비’에서 페이지별 누적 또는 필터 전체와 제외 행으로 범위를 정하고 문서·지시를 확인해 초안으로 저장한다. ‘대량 추천 초안’에서 최근 20건과 저장한 행을 조회한다. [API 계약](API_AND_DATA_CONTRACT.md#대량-용어-추천-초안-2026-12-20)과 [합성 시험](../backend/tests/test_recommendations.py)을 기준으로 한다. 대량 작업은 `draft`까지만 구현했고 미리보기·생성은 모델 호출 0회다. 기존 등록 도우미는 계속 한 번에 100행, 브라우저에서 두 행씩 실행한다.

**마지막 검증 · 2026-12-20** 개발 PC에서 루프백 허용 후 백엔드 전체 1,122개 통과(경고 11건), 프론트 `npm run typecheck`, `npm test` 404개, `npm run build` 통과. 남은 실패 없음. 합성 5만 행에서 시스템·열 조건으로 327행을 골라 84행을 유지하고 243행을 한 초안에 저장했다. Chrome에서도 검색 결과 328행에서 1행 직접 제외 → 기존 매핑 84행 유지 → 지시 변경·재계산 → 저장 → 100·100·43행 조회를 확인했다. 실제 게이트웨이·고객 데이터는 쓰지 않았고 Windows 동작은 미확인이다.

## 다음 세션에 그대로 쓸 요청

> docs/STANDARDS_AGENT_PLAN.md의 현재 위치에서 2단계 서버 실행과 복구를 이어가 줘. 기존 초안과 100행 등록 작업을 보존하고, 합성 자료와 전송 대역으로 동시 시작·탭 종료·강제 종료·일시 정지·재개·예산 초과를 검증해 줘. 실제 게이트웨이와 고객 데이터는 사용하지 마. 마칠 때 작업표의 현재 위치와 다음 시작점을 갱신해 줘.

## 2단계 · 다음 시작점

1. `git status --short --branch`와 [설계 §6~8](STANDARDS_AGENT_DESIGN.md)을 확인한다. [recommendations.create·_snapshot](../backend/app/standards/recommendations.py)과 [store.py](../backend/app/standards/store.py)의 `recommend_jobs`·`recommend_groups`·`recommend_rows`부터 연다. 기존 초안 DB에 필요한 열과 단계·전송·이벤트 표를 추가한다. 예산은 현재 선택값으로 저장만 하며 화면에서 만든 초안은 빈 객체다.
2. 첫 입력은 [1단계 시험의 seed](../backend/tests/test_recommendations.py) 5만 행과 시스템 A·테이블 ORDER_LOG에 맞는 243행(3묶음)이다. 같은 식별자가 있는 합성 문서 1개와 문서 없는 경우를 비교한다. 계획 3회와 전수 검토 가정의 예상 논리 호출은 각각 732회와 489회다. 실제 전송 수는 [0단계 대역과 합성 기준표](STANDARDS_AGENT_DESIGN.md#현행-합성-기준표)처럼 별도 집계한다.
3. [표준 라우터](../backend/app/routers/standards.py)에 명시적 시작·일시 정지·재개와 판 검사를, [main.py의 lifespan](../backend/main.py)에 표준 전용 실행기를 연결한다. 초안은 자동 시작하지 않는다. 두 요청이 동시에 시작해도 실행권은 하나여야 한다. 탭을 닫아도 서버에서 진행하고, 실습 사전의 모델 호출 금지는 유지한다.
4. [register.suggest](../backend/app/standards/register.py)를 단계별로 나누고 [registration_metrics.attempt_observer](../backend/app/standards/registration_metrics.py)와 [전송 대역](../backend/tests/test_registration_metrics.py)을 확인한다. 호출 전 예산 예약·입력 판 확인, 전송 전후 종료, 늦은 응답, 정지 후 재개를 시험한다. 전송 여부가 불명확하면 `unknown_delivery`로 남기고 자동 재전송하지 않는다. 기존 등록과 대량 초안의 생성·조회 회귀 시험도 유지한다.

## 이어서 할 작업

| 완료 | 단계와 설계 절 | 변경 중심 | 끝났다고 판단할 근거 |
|---|---|---|---|
| [x] | 0 · 측정 §1·6 | 등록 요청별 계측, 합성 시험과 기준표 | 요청·응답 호환, 전송별 집계, 누락과 추정 구분 |
| [x] | 1 · 대량 대상 고정 §3·7·8 | `designs.where`, `store.py`, 표준 라우터, `StandardsMapping.tsx` | 5만 행 중 327행 선택, 중복·제외·잠김·빈 시스템·목록 변경 시험. 생성만으로 모델 호출 0회. 기존 100행 작업 호환 |
| [ ] | 2 · 서버 실행과 복구 §6·7 | `main.py` lifespan, 표준 전용 작업 관리자와 DB, `register.suggest` 단계 분리 | 탭 종료 후 계속 실행, 동시 시작 중복 0건, 전송 전후 강제 종료·일시 정지·재개·예산 초과 시험 |
| [ ] | 3 · 격리 및 검색 §2~5 | `registration_agent.py`, `library.py`, `evidence.py`, 제한된 도구 | 서로 다른 묶음에 같은 약어와 상충 문서를 배치해 미선택 자료 유입 0건. 자료 교체 시 이전 인용 적용 차단 |
| [ ] | 4 · 통합 검토와 신청 §5·8 | 후보 판·충돌 조회, `designs.grouped_changes`, `workflow.enqueue` | 다른 테이블의 동명 이의어를 자동 병합하지 않음. 페이지 경계를 넘는 동일 용어는 한 요청. 중복 신청과 판 충돌 시험 |
| [ ] | 5 · 대화와 작업표 §8 | `RegistrationAgent.tsx`, `StandardsRegister.tsx`, `TermReview.tsx` | 실제 두 탭에서 이벤트 재연결, 진행 중 검토, 행별 재추천, 중복 조회, 중단·재개, 키보드 조작 확인 |
| [ ] | 6 · 부하와 현장 확인 §6·9 | 합성 300·500행, 1·2·4 동시성 비교, Windows 점검표 | 총전송, 첫 결과 시간, 전체 시간, 지연 분포, 오류·누락·충돌, 사람 채택률을 같은 입력으로 비교 |
| [ ] | 조건부 · 추출 보강 §4 | 기존 색인에서 읽히지 않는 자료를 형식별로 집계 | 실제 근거 손실이 확인된 형식만 별도 설계. 문서 처리 경계와 명시적 파싱 원칙을 먼저 검토 |

## 세션을 마칠 때

- 이번 단계의 합성 시험과 관련 회귀 시험을 먼저 실행한다. 백엔드는 `backend/`에서 `.venv/bin/python -m pytest -q -p no:cacheprovider`, 화면은 `frontend/`에서 `npm run typecheck`, `npm test`, `npm run build`로 검증한다. 루프백 서버 시험에 필요한 실행 환경을 확인한다.
- 소스 파일을 추가·삭제하면 저장소 루트에서 `python3 scripts/console.py manifest`로 배포 목록을 맞춘다. 현재 구현으로 넘어온 부분만 API·화면 계약과 실행 안내로 옮긴다.
- 완료 칸과 맨 위 현재 위치를 갱신한다. **마지막으로 통과한 시험, 남은 실패, 다음에 열 파일·함수, 다음 합성 입력**을 짧게 남긴다. 과거 기록은 [작업 이력](HISTORY.md)에 둔다.
- 이미 끝난 단계의 설계를 다시 시작하지 않는다. 코드와 문서가 다르면 현재 구현을 먼저 확인한다. 푸시는 그 작업에서 사용자가 요청한 경우에만 한다.
