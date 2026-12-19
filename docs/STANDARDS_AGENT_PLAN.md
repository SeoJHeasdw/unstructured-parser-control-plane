# 대량 용어 추천 구현 작업표

**현재 위치 · 0단계 측정 완료, 다음은 1단계 대량 대상 고정**

등록 작업은 여전히 한 번에 100행이고 브라우저가 두 행씩 실행한다. 모델 요청 본문·추천 응답·신청 절차는 유지했다. [상세 설계 §6.1의 합성 기준표](STANDARDS_AGENT_DESIGN.md#현행-합성-기준표)와 [재현 시험](../backend/tests/test_registration_metrics.py)을 다음 비교에도 쓴다. 300행에서 논리 903회, 전송 903회, 첫 옵션 거절 시 전송 904회를 확인했다. 현장 게이트웨이와 고객 데이터는 사용하지 않았다.

**마지막 검증** · 개발 PC에서 새 합성 시험 14개를 포함해 백엔드 전체 1,115개가 통과했다(경고 11건). 루프백 서버 시험은 로컬 포트 바인딩이 허용된 환경에서 실행했다. 프론트 `npm run typecheck`, `npm test` 401개, `npm run build`가 통과했다. 남은 실패는 없다. 실제 모델 처리량과 Windows 동작은 미확인이다.

## 다음 세션에 그대로 쓸 요청

> docs/STANDARDS_AGENT_PLAN.md에서 현재 위치를 확인하고 1단계 대량 대상 고정부터 이어가 줘. 합성 원천 5만 행에서 327행을 골라 미리보기와 작업 생성까지 검증하고, 기존 100행 등록 작업은 유지해 줘. 실제 게이트웨이와 고객 데이터는 사용하지 마. 세션을 마칠 때 이 작업표의 현재 위치와 다음 시작점을 갱신해 줘.

## 1단계 · 다음 시작점

1. `git status --short --branch`로 진행 중인 변경을 확인하고 [설계 §3.1·§7.1·§8](STANDARDS_AGENT_DESIGN.md)을 읽는다. [등록 한도 시험](../backend/tests/test_standards_register.py)과 [시스템 필터 시험](../backend/tests/test_standards_mapping_list.py)을 먼저 확인한다.
2. [designs.where·metadata](../backend/app/standards/designs.py), [register.start·OPEN](../backend/app/standards/register.py)부터 연다. 합성 원천 50,000행에 시스템·열 조건으로 327행이 맞도록 한다. 이 중 84행을 기존 매핑 유지로 제외하면 243행이 남는다. 중복 지정, 잠긴 행, 미지정 시스템, 목록 판 변경을 별도 시험한다.
3. [store.py](../backend/app/standards/store.py)와 [표준 라우터](../backend/app/routers/standards.py)에 대량 작업 미리보기와 초안 생성을 추가한다. 목록 판과 범위 지문이 바뀌면 재확인을 요구하고 같은 요청 키의 중복 생성을 막는다. 기존 `registrations`와 `registration_rows`를 보존한다. 미리보기와 생성만으로는 모델을 호출하지 않는다.
4. [StandardsMapping.tsx](../frontend/src/standards/StandardsMapping.tsx)의 `selection`, `change`, `handover`에서 현재 페이지와 누적 선택, 필터 전체와 제외 행을 구분한다. 자료·지시와 대상 수를 확인한 뒤 초안으로 고정한다. 서버 실행·재개는 2단계다.

## 이어서 할 작업

| 완료 | 단계와 설계 절 | 변경 중심 | 끝났다고 판단할 근거 |
|---|---|---|---|
| [x] | 0 · 측정 §1·6 | 등록 요청별 계측, 합성 시험과 기준표 | 요청·응답 호환, 전송별 집계, 누락과 추정 구분 |
| [ ] | 1 · 대량 대상 고정 §3·7·8 | `designs.where`, `store.py`, 표준 라우터, `StandardsMapping.tsx` | 5만 행 중 327행 선택, 중복·제외·잠김·빈 시스템·목록 변경 시험. 생성만으로 모델 호출 0회. 기존 100행 작업 호환 |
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
