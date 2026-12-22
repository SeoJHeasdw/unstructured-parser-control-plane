# Unstructured Data Console 문서 안내

현재 코드와 실행 환경이 최종 근거다. 다른 세션에서 이어갈 때는 [인수인계와 실행 안내](HANDOFF_AND_RUNBOOK.md)부터 읽는다.

| 문서 | 읽을 때 |
|---|---|
| [인수인계와 실행 안내](HANDOFF_AND_RUNBOOK.md) | 현재 상태를 빠르게 파악하고 로컬 환경을 실행·점검할 때 |
| [아키텍처](ARCHITECTURE.md) | 화면, 로컬 API, 저장소와 향후 목표 구조를 한눈에 볼 때 |
| [API·데이터 계약](API_AND_DATA_CONTRACT.md) | 실제 엔드포인트, 상태 전이, 결과·오류와 저장 경계를 변경하거나 연동할 때 |
| [프론트·화면 계약](FRONTEND_AND_INTERACTION_CONTRACT.md) | 탭, 드래그·접기, 화면 상태, 파일 조작을 변경할 때 |
| [파이프라인·검색 설계](PIPELINE_AND_SEARCH_DESIGN.md) | 새 형식, 파서·OCR, XLSX 참조, 품질 검증과 검색 경계를 설계할 때 |
| [작업 에이전트 도구](AGENT_TOOLS.md) | OpenCode용 MCP·CLI 설치, 도구 목록, 중형 모델용 설계, 실패·경고 코드표를 볼 때 |
| [모델 안내](MODEL_GUIDE.md) | 어떤 모델을 어디에 쓰고, 무엇을 재 봤고, 게이트웨이에 무엇을 요청할지 볼 때 |
| [결정과 미결 사항](DECISIONS.md) | 무엇을 왜 정했는지, 무엇이 아직 정해지지 않았는지 볼 때 |
| [작업 이력](HISTORY.md) | 지난 세션의 작업 경위를 찾아볼 때만. 현재 동작의 근거로 쓰지 않는다 |
| [문서 중복과 document set 연계](reports/document-set-deduplication.md) | 원천 장부의 중복·이동·파싱 재사용 기준, JSONL 계약과 IBM 연계 점검, 합성 성능 비교 |
| [watsonx.data 최소 연계안](reports/watsonx-minimal-plan/watsonx-minimal-plan.html) (2026-11-19, 제안) | 제품 연계 범위와 교체 지점, 임베딩 후보를 볼 때(제안이며 확정이 아님). 브라우저로 연다 |
| [프로젝트 README](../README.md) / [백엔드 README](../backend/README.md) | 빠른 실행법과 설치·제한을 확인할 때 |
| [작업 안내](../AGENTS.md) | 다른 코딩 에이전트가 프로젝트에서 작업할 때 |

문서 간 범위는 의도적으로 다르다. 한 문서의 향후 제안이나 미확정 항목을 현재 API·기능의 계약으로 취급하지 않는다. 코드, 테스트, 문서에 차이가 있으면 수정 전에 차이와 근거를 확인한다.
