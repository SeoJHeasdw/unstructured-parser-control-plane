# Unstructured Data Console 문서 안내

이 문서들은 2026-11-12 기준으로 작성한 인수인계 자료다. 현재 코드와 실행 환경이 최종 근거이며, 다른 세션에서 이어갈 때는 [인수인계와 실행 안내](HANDOFF_AND_RUNBOOK.md)의 확인 순서부터 시작한다.

| 문서 | 읽을 때 |
|---|---|
| [인수인계와 실행 안내](HANDOFF_AND_RUNBOOK.md) | 현재 상태를 빠르게 파악하고 로컬 환경을 실행·점검할 때 |
| [아키텍처](ARCHITECTURE.md) | 화면, Mock·실제 API, 저장소와 향후 목표 구조를 한눈에 볼 때 |
| [API·데이터 계약](API_AND_DATA_CONTRACT.md) | 실제 엔드포인트, 상태 전이, 결과·오류와 저장 경계를 변경하거나 연동할 때 |
| [프론트·화면 계약](FRONTEND_AND_INTERACTION_CONTRACT.md) | 탭, 드래그·접기, 화면 상태, Mock과 실제 파일 조작을 변경할 때 |
| [파이프라인·검색 설계](PIPELINE_AND_SEARCH_DESIGN.md) | 새 형식, 파서·OCR, XLSX 참조, 품질 검증과 검색 경계를 설계할 때 |
| [작업 에이전트 도구](AGENT_TOOLS.md) (2026-11-24) | OpenCode용 MCP·CLI 설치, 도구 목록, 중형 모델용 설계, 사람이 옮겨 적는 보고서 코드표를 볼 때 |
| [모델 안내](MODEL_GUIDE.md) (2026-12-02) | 어떤 모델을 어디에 쓰고, 무엇을 재 봤고, 게이트웨이에 무엇을 요청할지 볼 때 |
| [결정과 미결 사항](DECISIONS.md) | 사용자 의도, 현재 구현 선택과 아직 정해지지 않은 결정을 구분할 때 |
| [작업 이력](HISTORY.md) | 지난 세션의 작업 경위를 찾아볼 때만. 현재 동작의 근거로 쓰지 않는다 |
| [watsonx.data 최소 연계안](reports/watsonx-minimal-plan/watsonx-minimal-plan.html) (2026-11-19, 제안) | 제품 연계 범위, 평가 중심 진행 방식, SI 단계별 평가 회차·산출물, 차원·메모리, A/B 분기와 3월 31일 오픈까지의 판단 시점을 볼 때. 브라우저로 연다 |
| [프로젝트 README](../README.md) / [백엔드 README](../backend/README.md) | 빠른 실행법과 설치·제한을 확인할 때 |
| [작업 안내](../AGENTS.md) | 다른 코딩 에이전트가 프로젝트에서 작업할 때 |

문서 간 범위는 의도적으로 다르다. 한 문서의 향후 제안이나 미확정 항목을 현재 API·기능의 계약으로 취급하지 않는다. 코드, 테스트, 문서에 차이가 있으면 수정 전에 차이와 근거를 확인한다.
