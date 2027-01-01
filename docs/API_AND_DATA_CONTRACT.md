# API·데이터 계약: 현재 로컬 프로토타입

> **기준: 2026-11-19 현재 코드.** 이 문서는 합의된 고객사 운영 계약이나 향후 시스템 규격이 아니라, 다른 세션에서 현재 코드를 안전하게 이어가기 위한 관찰 기록이다. 구현이 바뀌면 코드·테스트와 이 문서를 함께 갱신한다. 미래에 필요한 계약은 마지막 절에 별도로 둔다.

## 1. 경계와 용어

- 프론트엔드 개발 서버는 기본 `http://127.0.0.1:5173`이고 `/api`를 로컬 FastAPI의 `http://127.0.0.1:8000`으로 프록시한다. 직접 호출할 때 주소만 다르고 경로는 아래와 같다.
- **실제 로컬 경로:** `POST /api/live/documents`로 선택한 파일 바이트가 서버로 전송되어 로컬에 저장된다. 파싱은 업로드와 별개인 `POST .../{id}/process` 요청을 받은 후에만 시작된다. 예시 데이터 API(`GET /api/data`)와 예시 계보는 2026-12-11에 지웠다. 남은 예시는 청킹 비교의 합성 원문(`/api/retrieval/sample*`)과 Milvus 미연결 때의 벡터 DB 예시(`/api/vectordb/example/*`)다.
- **허용 폴더 경로(2026-11-25):** `POST /api/live/import`는 파일 바이트를 받지 않는다. 화면은 허용 폴더 기준 상대 경로만 보내고, 서버가 그 파일을 직접 읽어 업로드와 같은 규칙으로 저장한다. 브라우저 파일 첨부·전송이 보안 프로그램으로 막힌 PC용이다. 허용 폴더는 `DOCOPS_AGENT_ROOTS`(작업 도구와 같은 이름, 서버는 `.env`·환경 변수에서 읽음)로만 정하고 API로 바꿀 수 없다. 비우면 저장소의 `samples/`. 저장만 하고 파싱은 시작하지 않는다.
- 다음 표의 **문서**는 실제 로컬 경로의 `LiveDocument`다. 파일에서 확인한 확장자에 따른 처리 후보일 뿐, 파일 내용·품질·문서 업무 분류가 검증됐다는 뜻은 아니다.
- 문서 처리는 PC별 로컬 서버에서 운영한다. 같은 망에서 접근할 수 있으며, 사용자 인증과 문서별 접근 제어는 구현하지 않았다.
- **청킹과 검색**은 `/api/retrieval`에서 분할·저장·임베딩·벡터 상태·의미 검색·순위 비교·평가를 처리한다. 전체 키워드 검색과 그 평가는 `/api/search`에서 처리한다. Milvus 쓰기는 사용자가 확정한 청크 적재와 명시적인 컬렉션 관리 동작에서 수행한다. `/api/vectordb`에 호스트 연결 설정, 컬렉션 관리와 읽기 전용 탐색을 둔다. 문서 계보(`/api/lineage`)는 업로드 목록과 저장된 구조 분석 결과로 계산만 한다(화면은 지웠고, 판·중복 관계를 보일 때 쓴다).

- **저장소 표식(2026-11-24):** 모든 응답에 `x-docops-runtime` 헤더가 붙는다. 값은 서버 저장소 경로(`DOCOPS_RUNTIME_DIR`)의 정규화 경로 SHA-256이다. 실행기(`launch_local.py`)와 작업 에이전트 도구가 포트를 찾을 때 같은 저장소의 서버인지 비교한다. 이전에는 `run.sh` 실행기만 붙였다. 작업 에이전트 도구(MCP·CLI)는 이 API를 그대로 부르는 클라이언트이며 새 엔드포인트는 없다([작업 에이전트 도구](AGENT_TOOLS.md)).

## 2. 경로 요약

| 요청 | 입력 / 효과 | 성공 | 주요 오류 |
|---|---|---:|---|
| `GET /api/health` | API 기능 제공 상태와 서버 시작 시점의 백엔드 코드 지문 `code` | `200` | 실행기는 같은 저장소의 서버와 지문이 일치할 때만 재사용한다. Docling 설치·모델 또는 실제 문서의 파싱 성공은 확인하지 않는다. |
| `GET /api/live/edge-cases` (2026-12-09) | 엣지 케이스 목록(`app/edge_cases.py`) `{cases:[{id, group, title, trap, failure, handling, kind: rule\|setting\|person, check, tests:["파일::함수"], samples:[저장소 경로], policy: null \| {key, label, default, value, choices}}], groups, kinds}`. `policy.value`는 지금 파싱 설정 값. 읽기 전용 | `200` | — |
| `GET /api/live/parser-flow` (2026-12-27) | 파서 플로우 화면의 목록(`app/parser_flow.py`) `{flows:[{id, label, formats, summary, stages, checks:[{level, note}]}], jobs:[{id, title, short, when, guard, document, general, policy, on}], questions, levels, measures:[{label, found, total}], model:{configured, kind}, pdf_layout_model}`. 단계는 `{id, title, headline, does, limit, phase: read\|check, basis, looks:[확인 단계가 찾는 것의 이름], jobs:[모델이 맡는 일의 id], formats, absent, branch: null \| {to: model\|person, title, when, then}, scene: null \| {source, naive, result, note, box, hidden: null \| [글, 자리], sample, test}, policies:[{key, label, value}], cases, code}`. `formats`는 그 단계를 지나는 형식이다. 독립 검증 단계는 `looks` 순서대로 `examples:[{label, checks, question, method, original, parsed, finding, review, limit, test}]`를 준다. `checks`는 §11의 항목 ID 목록이고 `original`·`parsed`는 합성 시험의 원본 근거와 비교할 결과를 줄별로 담는다. 최상위 `outcomes:[{label, detail}]`에 일치·어긋남·확인 못 함·제외의 뜻을 둔다. 모델은 설정만 보고 호출하지 않는다. `tests/test_parser_flow.py`가 실제 호출 순서, 장면의 결과 글, 다시 확인하는 형식, 엣지 케이스·파싱 설정이 빠짐없이 놓였는지를 코드와 대조한다. |
| `GET /api/live/documents/{id}/contained` (2026-12-27) | 메일 첨부·ZIP 속 파일 `files:[{address, name, size_bytes, note, reason, unread, unread_inside, document:{id, seq, name, format, status, error_code, qc} 또는 null}]`, 읽지 않은 수 `unread`(안쪽 단계 포함), 그중 파싱 중 `working`, 이 문서가 든 메일·ZIP `inside:[{id, seq, name, format}]`. 읽기만 한다. 목록(`GET /api/live/documents?…`)의 문서에는 `inside:{id, seq, name, format, count}`가 붙는다 |
| `GET /api/live/parse-settings`, `PUT /api/live/parse-settings` (2026-12-08) | 파싱 설정 항목 목록 `{policies:[{key, label, group, formats, choices:[{value, label}], default, reason, value, origin: saved\|env\|default, checked_by_source, edge_cases:[{id, title}]}]}`(`edge_cases`는 그 항목이 왜 갈리는지 적은 엣지 케이스, 2026-12-11). `PUT` 바디 `{values: {항목: 값 \| null}}`(null은 저장값 지우기). 저장은 `<runtime>/settings/parsing.json`(reset이 남김). 새 파싱부터 쓰이고 이미 만든 결과는 다시 파싱해야 바뀐다. 항목과 뜻은 §11 '파싱 설정' | `200` 갱신된 목록 | `422` 모르는 항목·값 |
| `GET /api/live/parsers` | `routes`는 지금 실제로 쓰는 확장자 → 파서 ID 매핑(이미지는 `ocr-model`). PDF는 필수 모델 파일이 갖춰지면 `docling`, 아니면 `pdf-text`(2026-11-25). `docling_installed`, `pdf_model_directory`는 패키지·폴더 확인값. `pdf_models_ready`는 필수 레이아웃·표 파일 5개가 존재하고 0바이트보다 큰지 확인한 값이며, `pdf_missing_files`는 누락·빈 파일의 모델 폴더 기준 상대 경로 목록. `ocr_models_found`는 OCR 모델 연결이 **설정됐는지**(2026-11-24부터, 호출해 보지 않음), `ocr_model`은 `{label, model_id, model_kind, mode, configured}`(`mode`는 지금 쓰는 방식 `region`·`page`)로 글자를 읽는 모델이고, `vision_model`은 문서 OCR 모델을 따로 연결했을 때의 비전 모델 `{label, model_id, model_kind, configured}`(아니면 `null`, 2026-12-28). 조회는 모델 로딩·호출이나 파싱을 실행하지 않는다. | `200` | |
| `GET /api/live/changes` (2026-12-09) | 문서 변경 표식 `{documents: "문서 수:최대 번호:최근 변경 시각:최근 대조 시각:최근 검수 변경 시각"}`. 문서가 올라오거나 상태·결과·대조·검수 요청이 바뀌면 달라진다. 문서함은 창이 보일 때 이 값만 묻고(3초부터, 바뀐 것이 없으면 1.5배씩 15초까지 늘리고 바뀌었거나 창으로 돌아오면 바로 묻고 3초로, 2026-12-10), 앞서 받은 쪽의 `stamp`와 다를 때만 목록을 다시 읽는다(작업 에이전트·다른 창이 올린 문서). 실행 창의 접속 기록에는 찍히지 않는다(아래 '실행 창 접속 기록') | `200` | — |
| `GET /api/live/documents` | 조건이 없으면 예전처럼 전체 목록 `{ "documents": [...] }`(파서 화면·에이전트·구조 분석이 쓴다). 조건(`q`·`status`·`qc`·`format`·`sort`·`cursor`·`limit` 중 하나)이 있으면 **한 쪽**(2026-11-27): `{documents, total, next_cursor, facets:{formats, statuses}}`. `q`는 이름·확장자·ID 글자 포함 또는 D번호(`D12`·`#12`·`12`), `status`는 `all`·`attention`(실패+미지원)·`uploaded`·`processing`·`completed`·`failed`·`unsupported`·`no_text`(글자 없는 이미지), `format`은 확장자 목록(쉼표, 확장자 없음은 `-`, `XLSM`과 `XLSX`는 다른 값), `sort`는 `recent`(올린 순, 기본)·`updated`·`name`, `limit` 1~500(기본 50), `cursor`는 앞 응답의 `next_cursor`(정렬 열 + 바뀌지 않는 문서 번호의 키라 읽는 사이에 문서가 올라와도 같은 행이 두 번 나오지 않는다). `qc`는 `needs_review`·`undetermined`·`no_findings`·`pass_candidate` 중 하나다. 현재 완료 문서의 최신 성공 실행에 사람 판정을 합친다. 이전 성공본만 있는 문서는 제외한다. 검색·처리 상태·확장자와 함께 전체 목록을 거른 뒤 집계하고 페이지를 나눈다. `ids`가 있으면 ID 조회가 우선이다. `facets.formats`는 검색·판정·상태 조건을 적용한 전체 집합의 확장자별 수(확장자 조건은 뺌), `facets.statuses`는 검색·판정·확장자 조건 기준의 화면 상태별 수. 쪽 응답의 문서에는 최신 성공 실행의 자동 대조 판정 `qc:{state, label, unresolved, wrong, previous}`가 붙는다. `ids=<ID,…>`(최대 200)는 그 문서들만(쪽 밖에서 처리 중인 작업의 완료 확인, 작업 에이전트의 대기도 이것으로 2초마다). 쪽 응답에는 읽기 직전의 변경 표식 `stamp`(`GET /api/live/changes`와 같은 값, 2026-12-09) | `200` | `400` 상태 값 오류, `422` 판정 값 오류, `403` 허용되지 않은 Origin |
| `POST /api/live/documents?filename=<파일 이름>` (2026-12-15) | 본문은 파일 바이트 그대로이고 `Content-Type: application/octet-stream`이다(multipart는 받지 않는다). 파일 **1개**, 크기 제한 없음. 저장만 수행 | `201`, `LiveDocument` | `400` 파일명 오류, `403` 다른 사이트의 Origin, `415` 다른 Content-Type, `422` `filename` 누락 |
| `GET /api/live/import/roots` | 허용 폴더 `{roots:[{index,path,name}], notes, default, setting}`. `notes`는 없거나 열 수 없는 설정 항목, `default`는 `samples/` 기본값 사용 여부 | `200` | `403` 허용되지 않은 Origin |
| `GET /api/live/import/entries?root=&path=&recursive=` | 허용 폴더 안 한 폴더의 하위 폴더와 파일. `recursive=true`면 하위 폴더 파일까지 평평하게(최대 5,000개, 넘으면 `truncated`). 파일마다 `state`(`ready` 파서 있음, `no_parser` 저장만, `empty`)와 이름·크기가 같은 기존 문서 `existing:[{id,seq,status}]` | `200`, `ImportListing` | `400` 허용 폴더 밖·숨김·없는 경로, `404` 허용 폴더 번호 없음 |
| `POST /api/live/import` | JSON `{root, paths:[상대 경로 1~1000개]}`. 파일마다 복사해 저장하고, 이름·크기·SHA-256이 같은 원본이 있으면 그 문서를 돌려준다. 파싱하지 않음 | `200`, `{items:[{path, outcome:"imported"\|"reused"\|"failed", document?, reason?}]}` | 파일별 실패는 `failed`와 `reason`(밖·숨김·빈 파일·크기 초과·읽기 실패). `404` 허용 폴더 번호 없음, `422` 경로 목록 형식 |
| `GET /api/live/documents/{id}` | 해당 문서 상태 | `200`, `LiveDocument` | `404` ID 형식이 틀렸거나 없는 문서 |
| `POST /api/live/documents/{id}/process` | 기존 원본에 대한 처리 요청. 바디는 선택(2026-11-27): 텍스트·CSV의 **원천 계약** `{csv_delimiter?: "," \| ";" \| "\t" \| "\|", encoding?: "utf-8" \| "utf-8-sig" \| "cp949" \| "utf-16" \| "utf-16-le" \| "utf-16-be" \| "utf-32"}`. 지정하면 파서가 고르지 않고 그 값으로 읽고, 실행의 `options`와 `evidence`(근거 `declared`)에 남는다. 파싱 옵션: 파싱 설정 항목(§11 '파싱 설정'의 15개, 예 `xlsx_hidden`·`pptx_notes`·`docx_changes`)을 이 문서만 다르게 고른다. 비우면 파싱 설정 화면의 저장값 > `.env` > 추천 기본값이고, 이 값은 접수할 때 정해진다(대기 중 설정을 바꿔도 이 실행은 그대로). 실행의 `options`에는 고른 값만, `evidence.policies`에는 실제로 쓴 값이 남는다. 형식에 맞지 않는 옵션은 `409` | `202`, 접수 시 `status: "processing"` | `404` 문서 없음, `409` 이미 처리/대기 중·텍스트·CSV가 아닌 문서에 계약 지정, `422` 지원하지 않는 값, `503` 대기열 만석 또는 작업자 사용 불가 |
| `GET /api/live/documents/{id}/result` | 마지막 성공 결과 | `200`, `ParseResult` | `404` 문서 없음, `409` 성공 결과 없음 **또는 결과 포인터·파일·메타데이터 오류** |
| `GET /api/live/documents/{id}/chunks` (2026-12-11) | 저장 청크(§13). `{state: none\|pending\|failed\|ready, strategy, strategy_label, run_id, is_stale, chunks:[...], error, created_at, qc}`. 청크마다 글·결과 구간(`source_spans`)·결과 줄(`line`·`line_end`)·쪽/시트(`regions`)·제목 경로·종류·추정 토큰·표시(`flags`), 걸린 검수 지점(`qc`·`qc_total`·`qc_counts`, 읽을 때 원장과 사람 판정으로 붙임) | `200` | `404` 문서 없음 |
| `POST /api/live/documents/{id}/chunks` (2026-12-11) | 최신 성공 실행을 지금 전략으로 다시 나눈다(파싱은 다시 하지 않는다). 나누지 못하면 `state: failed`와 이유 | `200`, 위와 같은 모양 | `404` 문서 없음, `409` 성공한 파싱 없음 |
| `GET /api/live/chunk-settings`, `PUT /api/live/chunk-settings` (2026-12-11) | 저장 청크 전략 `{strategy:{kind, name, params}, label, origin: saved\|default, key, default, default_label, indexing:{state, total, done, failed}}`. `PUT` 바디 `{strategy: {kind, params} \| null}`(null은 기본 전략). 바꾸면 모든 문서를 새 전략으로 다시 나눈다 | `200` | `422` 쓸 수 없는 전략(의미 기반 등)·`strategy` 없음 |
| `GET /api/search?q=&limit=` (2026-12-11) | 저장 청크의 키워드 검색(§14). `{query, marks, terms, engine: fts5\|scan, results:[{doc_id, name, seq, format, index, line, regions, run_id, is_stale, chunk, score, exact, exact_total, matched, same:[{doc_id, name, seq, format, index, line, regions, run_id, same_file}]}]}`. `chunk`은 저장 청크 모양에 걸린 검수 지점(`qc`·`flags`)을 읽을 때 붙인 것. `limit` 1~50(기본 10) | `200` | `400` 빈 질문, `422` `limit` 범위 밖 |
| `GET /api/standards/dictionary` (2026-12-14) | 넣은 표준 사전 요약 `{words, terms, domains, fields, labels, issue_labels}`. 사전마다 `{kind, label, saved_at, saved_by, saved_from, count, fingerprint, headers, columns, issue_counts, issue_labels, issues}` 또는 `null`(§15) | `200` | 없음 |
| `GET /api/standards/dictionary/{kind}/entries?q=&offset=&limit=&column_filter=&facet=&value_q=&deleted=` (2026-12-14) | `kind`는 `words`·`terms`·`domains`. `{total, matched, deleted, entries}`(단어는 `sync`도). `q`는 낱말마다 이름·약어·영문명 등에 모두 들어 있어야 맞는다. `deleted`는 비우면 삭제 제외, `include`·`only`(§15 '삭제와 복원'). `column_filter`·`facet`·`value_q`는 아래 '열 필터' | `200` | `404` 모르는 사전, `422` 열 필터 오류 |
| `GET·POST /api/standards/dictionary/sync?by=` (2026-12-18) | 동기화 상태 `{synced, by, stale}` 조회·실행. 실행 응답에는 원천 마스터에서 바꾼 행 수 `master {linked, unlinked, filled, changed}`가 붙는다(§15 '동기화') | `200` | 없음 |
| `POST /api/standards/dictionary/{kind}/restore` (2026-12-18) | `X-Standards-Key`와 `{lines, reviewer, note}`. 삭제(DEL_YN=Y)한 항목을 되살려 새 판을 내고 이력에 `restore`로 남긴다 | `200` `{count, fingerprint}` | `403` 키 불일치, `409` 삭제 항목이 아님·단어 중복 |
| `GET /api/standards/designs/master`, `POST …/designs/{id}/rows?apply=`, `POST …/rows/remove?apply=&author=&preview=`, `POST …/designs/{id}/remove`, `POST …/designs/{id}/restore` (2026-12-18) | 원천 마스터 목록 번호(처음이면 만들고 기존 작업표를 모음), 원천 행 더하기·Excel 목록으로 지우기(`apply` 없으면 수만 셈), 고른 행·필터 결과 지우기(DEL_YN=Y), 관리자 복원(§15 '원천 마스터') | `200` | `403` 키 불일치, `409` 판·행 충돌·승인 대기 행, `422` 더할·지울 행 없음 |
| `GET /api/standards/recommendations/{job}/board`, `GET …/metrics`, `POST …/messages`, `POST …/resuggest` | 작업표·집계·근거 질문·추가 지시 미리보기와 확인 후 재추천 | 조회·대화 `200`, 재추천 `202` | `404` 작업 없음, `409` 판·상태·근거 불일치, `422` 입력 오류 |
| `GET /api/standards/recommendations/{job}/conflicts`, `POST …/conflicts/{conflict}/review`, `PATCH …/registrations/{rid}/rows/{line}`, `POST …/rows/{line}/choose`, `POST …/submit` | 대량 후보 대조·추가 검토·원천 반영·신청(§15) | `200`, 추가 검토 접수 `202` | `404` 작업·행 없음, `409` 충돌·확인 필요, `422` 입력 오류 |
| `POST /api/standards/recommendations/{job}/start·pause·resume·cancel·retry`, `GET …/events`, `GET …/rows/{line}` | 대량 실행 제어·진행·결과(§15) | `202` / `200` | `404` 작업·행 없음, `409` 상태·판 충돌, `422` 입력 오류 |
| `POST /api/standards/designs/{id}/requests/check` (2026-12-27) | 신청 전 검사. `requests`와 같은 `revision`과 `lines` 또는 `filters`·`count`를 받아 함께 신청할 수 없는 행을 모두 찾는다. 저장하지 않는다(§15 '원천 마스터의 편집과 신청') | `200` | `409` 판·행 충돌, `422` 입력 오류 |
| `POST /api/standards/designs/{id}/recommendations/preview`, `POST·GET …/designs/{id}/recommendations`, `GET·PATCH·DELETE …/recommendations/{job}`, `POST …/recommendations/{job}/restore`, `GET …/recommendations/{job}/rows` | 대량 용어 추천 범위 계산·초안 저장·최근 목록·상세·고정 행 조회(§15) | `200` | `404` 목록·초안 없음, `409` 입력 판·요청 키 충돌, `422` 잘못된 범위·빈 대상 저장 |
| `POST /api/standards/designs/{id}/registrations`, `GET …/designs/{id}/registrations`, `GET·PUT·PATCH·DELETE /api/standards/registrations/{rid}`, `POST …/registrations/{rid}/restore`, `POST …/registrations/{rid}/agent`, `POST …/registrations/{rid}/rows/{line}/suggest`, `POST …/rows/{line}/choose`, `POST …/rows/{line}/finalize`, `POST …/registrations/{rid}/submit` (2026-12-18) | 용어 등록 신청: 행 넘기기(100행까지)·최근 목록·조회와 맥락(문서·지시) 저장·대화·한 행 AI 추천·후보 고르기·확정 용어의 영문명·약어·설명 만들기·신청(§15 '용어 등록 신청') | `200` | `404` 없는 신청·행, `409` 모델 미연결·행 판 충돌·인용 불일치·비표준 단어가 든 용어, `422` 100행 초과·넘길 행 없음·신청할 행 없음 |
| `GET /api/standards/rules` | 표준 규칙 `{groups, keeps, issues, states, rules, formats, classifiers, domain_groups}`. 규칙은 `{id, group, title, meaning, keep, how, examples, issues, states, tests, steps, checks}`다. `steps`는 순서대로 적용할 판단 기준, `checks`는 이름 변환·용어 점검에서 가져온 `{scope, code, label}` 목록이다. 같은 코드도 화면별로 구분한다. 사전 점검은 `issues`, 원천 상태는 `states`로 연결한다. 분류어·도메인 그룹은 현재 승인본에서 뽑는다. | `200` | 없음 |
| `GET /api/standards/designs/template?mode=add\|remove` (2026-12-18) | 원천 행 추가·삭제 Excel 양식(머리글 한 줄과 '작성 안내' 시트). 열은 §15 '원천 마스터' | `200` xlsx | `422` 모르는 mode |
| `POST /api/standards/ai/similar` (2026-12-18) | `{lines}`(단어 1~5개). 단어마다 뜻이 가까운 다른 표준 단어(§15 '유의어 추천') | `200` `{pairs, skipped, fingerprint}` | `409` 모델 미연결·사전 변경, `422` 단어 수 |
| `POST /api/standards/dictionary/{kind}/preview` | 표와 선택한 열을 점검 | `200` 요약과 앞 20개 | `422` 잘못된 표 |
| `POST /api/standards/dictionary/{kind}/proposals` | 변경 요청. 직접 저장 PUT 제거 | `200` batch, count, counts | `409` 판 충돌, `422` 변경 없음 등 |
| `POST /api/standards/undo/preview`, `POST /api/standards/undo` (2026-12-29) | 승인된 변경 되돌리기. 미리보기는 `{change, whole}`(이력 ID, 같은 요청 전체 여부), 반영은 `X-Standards-Key`와 `{change, whole, version, replacements, reviewer, note}`. 자세한 것은 아래 '승인한 변경 되돌리기' | `200` 미리보기 / `{batch, count, held, terms, domains}` | `403` 키 불일치, `409` 승인된 변경이 아님·이미 되돌림·함께 바뀐 항목·미리 본 뒤 바뀜·되돌릴 항목 없음, `422` 이름 없음 |
| `GET /api/standards/batches`, `GET /api/standards/changes` | 대기 묶음, 후보 및 이력. `changes`는 `status`·`batch`·`q`·`action`·`kind`와 `column_filter`·`facet`·`value_q`(열 필터) | `200` | `422` 잘못된 필터 |
| `GET /api/standards/dictionary/compose?name=&words=` | 조합 또는 용어명으로 승인 단어와 규격 조회 | `200` 이름, 단어 조합, 약어, 영문명, 미등록 단어, 분류어 여부와 규격 | `422` 입력 길이 초과 |
| `POST /api/standards/dictionary/{kind}/inspect?offset=` | 사용자가 선택한 정의 10행씩 AI 검토 | `200` cleanups, next | `409` 모델 미설정, `422` 형식 오류 |
| `POST /api/standards/review/impact` | 승인과 같은 batch 및 ids 또는 all_pending으로 영향 조회. 선택 건은 corrections 가능 | `200` version, terms, domains, choices, versions(현재 사전별 지문) | `409` 기존 행·참조 충돌 |
| `POST /api/standards/review` | 관리자 승인·반려 | `200` count, fingerprint | `403` 키 불일치, `409` 동시 변경 |
| `GET /api/standards/relations` | `kind`(words, domains, terms, origin, source), `line`(사전 행 또는 자료 번호), `path`(원천 경로), `version`(현재 사전 또는 자료 지문) | `200` focus, nodes, hits | `404` 항목 없음, `409` 판본 변경 |
| `POST /api/standards/relations/evidence` | 용어 행과 지문, 자료의 인용 위치와 문장을 확인하고 직접 연결·해제 | `200` enabled | `409` 사전·문서 변경 또는 인용 불일치 |
| `GET /api/standards/sources?retry_errors=true`, `POST /api/standards/sources/file`, `POST /api/standards/sources/note`, `GET /api/standards/evidence` | 기준 폴더를 다시 읽은 자료 목록(`sources`)·폴더와 설명(`folders`)·업무자료 경로(`root`)·모델 연결 여부, 파일·메모를 기준 폴더에 저장, 업무 영역 검색 | `200` | `415` 본문 형식, `422` 자료 오류 |
| `POST /api/standards/folders`, `DELETE /api/standards/folders?domain=&path=` (2026-12-15) | 기준 폴더에 폴더 만들기·설명 저장(`{domain, path, note}`, 있으면 설명만 바꿈), 파일이 없는 폴더 지우기(하위 폴더 포함) | `200` `{domain, path, note}` / `{removed}` | `404` 없는 폴더, `409` 파일이 든 폴더, `422` 경로 형식 |
| `POST /api/standards/folders/trash` | 확인한 폴더와 하위 자료를 휴지통으로 이동 | `200` `{removed, trash}` | `404` 없는 폴더, `409` 내용 불일치·이동 불가, `422` 잘못된 경로 |
| `GET /api/standards/sources?scan=false`, `GET /api/standards/sources/progress` (2026-12-23) | 자료 목록은 폴더 확인을 0.7초까지만 기다린다. 더 걸리면 지금 색인의 목록과 `sync: {running: true, stage, done, total}`을 먼저 주고 나머지는 뒤에서 읽는다. 열지 못한 폴더가 있으면 `unread`(앞 20곳)·`unread_count`를, 파일이 상한을 넘으면 `full: true`를 준다. 이때 확인하지 못한 자리의 자료는 지우지 않고 그대로 둔다(2026-12-27). 같은 때 여러 화면이 물어도 작업은 하나다. `progress`는 같은 `sync` 값만 주고 폴더나 DB를 읽지 않는다. `scan=false`는 폴더를 훑지 않고 색인만 읽는다(진행이 끝난 뒤와 다른 PC의 변경을 알았을 때). 관계 탐색(`GET /api/standards/relations`)과 근거 고정은 색인이 끝날 때까지 기다린다 |
| `POST /api/standards/sources/{id}/move`, `POST …/copy`, `DELETE /api/standards/sources/{id}?digest=`, `POST /api/standards/folders/move` (2026-12-15) | 자료 파일을 다른 폴더·영역으로 옮기기(`{domain, folder}` → `{id, path, moved}`, 이미 그 폴더면 `moved: false`)·복사하기(같은 본문을 새 자료 번호로, → `{id, path}`)·지우기(`{removed}`), 폴더·업무 영역을 새 경로로 옮기거나 이름 바꾸기(`{domain, path, to_domain, to_path}` → `{domain, path, moved}`) | `200` | `404` 없는 자료·파일·폴더·대상 위치, `409` 대상에 같은 이름의 파일·폴더이거나 다른 프로그램이 쓰는 중, `422` 영역 이름 오류·기준 폴더 밖·폴더를 자기 아래로·12단계 초과 |
| `GET /api/standards/batches/{batch}/pending` | 묶음 전체 AI 검토 대상 | `200` 대기 중인 항목의 ID와 이름 | `422` 번호 형식 오류 |
| `GET /api/standards/updates`, `GET /api/standards/designs` | 자료·신청·사전의 변경 번호, 공유 작업표 목록과 판 번호 | `200` | 없음 |
| `POST /api/standards/dictionary/terms/check` | 용어 단건이나 셀 수정의 사전 판과 승인·대기 중복을 검증한다. | `200` conflict, notice | `422` 행 형식 |
| `POST /api/standards/dictionary/words/check` | 단어 한 건은 original_line을 제외한 승인본과 대조한다. 셀 수정은 base와 edits를 받아 여러 행을 적용했을 때의 중복을 함께 확인한다. | `200` conflict | `422` 행 형식 |
| `POST /api/standards/columns/shape` | 원천 목록의 앞부분으로 읽을 열을 확인한다. | `200` | `422` 열 선택 오류 |
| `GET /api/standards/designs/{id}`, `PATCH …/{id}`, `GET …/{id}/xlsx` | 필터(`column_filter`·`facet`·`value_q` 포함)와 페이지, 편집 행을 한 번에 저장, 전체 작업표 내보내기 | `200` | `404` 없는 표, `409` 동시 편집, `422` 입력 오류 |
| `GET /api/standards/designs/{id}/targets`, `POST …/{id}/suggest`, `POST …/{id}/requests` | AI 보완 대상, 개별 초안, 용어 일괄 신청 | `200` | `409` 변경 충돌·모델 미연결, `422` 근거·입력 오류, `502` 모델 오류 |
| `POST /api/standards/columns`, `POST /api/standards/advice`, `POST /api/standards/definition` | 컬럼 표, 후보와 근거, 정의 제안 | `200` | `409` 모델 미연결, `422` 자료·인용 오류, `502` 모델 호출 오류 |
| `GET /api/standards/ai/status`, `POST /api/standards/ai/question`, `POST /api/standards/sources/{id}/analysis?offset=`, `POST /api/standards/sources/{id}/relations?offset=`, `POST /api/standards/ai/word`, `POST /api/standards/ai/review` (2026-12-15) | 모델 설정 여부, 업무 자료 질문, 문서 요약·사전 후보, 문서 연결 추천, 영문명·약어 후보, 변경 후보 검토(아래 'AI 보조') | `200` | `409` 모델 미연결·후보 묶음 불일치, `422` 인용 확인 실패·형식 오류, `502` 모델 호출 오류·추론만 하다 끊김 |
| `POST /api/standards/abbreviate` (2026-12-14) | `{text, has_header?, columns?, max_length?(1~128, 기본 30), source?: paste\|terms}`. 한글명마다 단어 분해와 영문 약어. `terms`면 저장한 용어 사전 전체 | `200` `{headers, has_header, columns, fields, rows, counts, new_words, max_length, code_labels, needs_person, warnings, dictionary}` | `409` 단어 사전 없음(또는 `terms`인데 용어 사전 없음), `422` 표 오류 |
| `POST /api/standards/xlsx` (2026-12-14) | `{filename?, sheets:[{name, headers, rows}]}`(시트 1~10개, 행 합계 20만까지). 화면이 만든 표를 xlsx로 돌려준다. 저장하지 않는다 | `200` xlsx(`Content-Disposition`의 `filename*`) | `422` 시트 없음·행 초과 |
| `GET /api/standards/dictionary/xlsx` | 한 읽기 트랜잭션에서 승인본 전체를 용어사전·단어사전·도메인사전 순으로 담는다. 삭제 행은 DEL_YN=Y로 포함한다. 빈 사전도 머리글을 넣는다. | `200` 통합사전(용어,단어,도메인)_YYYYMMDD.xlsx | 날짜는 호스트의 내려받은 날이다. |
| `GET /api/standards/dictionary/{kind}/xlsx` | 통합 파일과 같은 사전별 본문에 용어 연결(단어)과 사전 자체 점검이 있으면 별도 시트를 더한다. | `200` xlsx. 파일명 끝은 호스트의 내려받은 날(YYYYMMDD) | `404` 모르는 사전·저장한 사전 없음 |
| `POST /api/standards/file?filename=<파일 이름>` (2026-12-14) | 본문은 파일 바이트 그대로이고 `Content-Type: application/octet-stream`이다(xlsx·xlsm·csv·tsv·txt). multipart·JSON이 아니다. 시트마다 붙여넣기와 같은 글로 바꿔 돌려준다. 저장하지 않는다(§15 '올린 파일') | `200` `{filename, sheets:[{name, hidden, lines, text}], selected}` | `415` `application/octet-stream`이 아님(multipart·JSON), `422` `filename` 없음·읽을 수 없는 형식(xls·xlsb 등)·ZIP이 아닌 xlsx(암호·DRM 안내와 앞 8바이트)·손상·크기 초과·DTD가 든 XML |
| `GET /api/standards/folder` (2026-12-14) | 가져올 폴더와 그 안의 표 파일 목록(§15 '가져올 폴더'). 기본 폴더(기준 폴더, `runtime/standards/inbox`)는 없으면 만든다 | `200` `{folders:[{index, path, exists}], files:[{folder, path, name, size, modified}], truncated}` | 없음 |
| `POST /api/standards/folder/read` (2026-12-14) | `{folder, path}`(폴더 번호와 그 안의 상대 경로). 그 파일을 `file`과 같은 모양으로 읽는다. 저장하지 않는다 | `200` `file`과 같음 | `404` 폴더 밖·없는 파일·표 파일이 아님, `409` 다른 프로그램이 파일을 잡고 있음(Excel에서 열린 채), `422` 읽을 수 없는 형식·크기 초과 |
| `POST /api/standards/terms/check`, `POST /api/standards/terms/check/xlsx` (2026-12-14) | `{text, has_header?, columns?, max_length?(1~128, 기본 30), filename?}`. 붙여 넣은 용어 사전 시트를 단어 사전과 맞춰 본다(§15 '용어 사전 점검'). `xlsx`는 같은 글을 다시 점검해 붙여 넣은 시트에 빈 칸만 채우고 점검 열을 더한 통합문서(신규 단어 후보 시트 포함) | `200` `{headers, has_header, columns, fields, rows, counts, new_words, code_labels, needs_person, warnings, fills, max_length, dictionary}` / xlsx | `409` 단어 사전 없음, `422` 표 오류 |
| `POST /api/standards/interpret` (2026-12-14) | `{text, has_header?, columns?}`. 컬럼명마다 약어 분해, 한글 후보, 표준 용어 | `200` `{headers, has_header, columns, fields, rows, counts, code_labels, dictionary}` | `409` 단어 사전 없음, `422` 표 오류 |
| `GET /api/search/status` (2026-12-11) | 색인 상태 `{documents, failed, chunks, pending, engine, indexing:{state, total, done, failed}}`. `documents`는 청크 묶음이 있는 문서, `pending`은 지금 전략으로 아직 나누지 않은 최신 성공 실행 | `200` | — |
| `POST /api/search/evaluate` (2026-12-11) | 임베딩 평가의 평가 질문(`runtime/retrieval/questions.json`)으로 키워드 검색을 잰다. 외부 호출 없음. `{total, questions:[{id, question, doc_id, answer, kind, doc, span, phrase_found, top}], skipped:{no_document, not_indexed}, span_questions, phrase_missing, doc, span, by_kind}`. `doc`·`span`은 임베딩 평가와 같은 지표(Hit@1·3·5·10, MRR@10, nDCG@10, 질문별은 `rank` 포함) | `200` | `409` 저장된 질문을 읽을 수 없음 |
| `GET /api/live/documents/{id}/runs` | 같은 원본의 성공 실행 이력. 실행마다 파서·버전·OCR 여부와 처리 시간 `duration_ms`(2026-11-17부터 기록, 이전 실행은 `null`) | `200`, `{ "runs": [...] }` | `404` 문서 없음 |
| `GET /api/live/documents/{id}/runs/{run_id}` | 선택한 성공 실행의 Markdown·경고·위치, 판정 근거 `evidence`와 사용자가 지정한 원천 계약 `options`(2026-11-27, 예전 실행은 `null`) | `200`, `StoredParseRun` | `404` 문서 또는 실행 없음, `409` 결과 읽기 오류 |
| `GET /api/live/documents/{id}/source` | 저장된 원본. `?view=display`(2026-12-08)는 원문 보기용: DOCX·DOCM이면 기호 글꼴(Symbol·Wingdings 등) 글자와 번호 매기기 글머리 기호를 결과와 같은 유니코드로 바꾸고, 브라우저가 그리지 않는 감싼 글·행·칸(콘텐츠 컨트롤 등)과 옛 양식 값을 편 사본(첨자·변경 추적은 원본 그대로, 바꿀 것이 없으면 원본). DOC·RTF·PPT는 새 형식 사본(DOCX·PPTX, 2026-12-22), 다른 형식은 원본. 내려받기는 `view` 없이 늘 원본 | `200`, PDF는 인라인, 나머지는 첨부 다운로드 | `404` 문서 없음, `409` 원본 오류, `422` 다른 `view` 값 |
| `GET /api/live/documents/{id}/source-media?part=xl/media/image1.png` (2026-12-09) | XLSX·XLSM 안 그림 한 장(원본 보기의 셀 위 그림·칸 안 그림, `source-preview`가 준 경로). `xl/` 아래 PNG·JPEG·GIF·BMP·WEBP·TIFF만(TIFF는 PNG로 바꿔 보냄), 32MB까지, 보관 원본의 압축 안전 검사 뒤에 읽는다. EMF·WMF는 브라우저가 그리지 못해 미리보기가 `drawable: false`로 자리만 둔다 | `200` 그림(`X-Content-Type-Options: nosniff`) | `404` 문서 없음, `409` 통합문서 아님·그림 형식 아님·없는 경로·크기 초과 |
| `GET /api/live/documents/{id}/source-image?frame=N` (2026-12-04) | 그림 원본의 N번째 프레임(1부터)을 PNG로(EXIF 방향 적용, 긴 변 2,400px까지). TIFF처럼 브라우저가 못 그리는 형식과 여러 쪽 그림의 원본 보기용. 헤더 `X-Frame-Count`에 전체 프레임 수. 요청한 한 장만 그린다. 3,200만 화소를 넘는 장은 줄여서 그린다 | `200` `image/png` | `404` 문서 없음, `409` 그림이 아님·프레임 범위 밖·손상 |
| `GET /api/live/documents/{id}/source-page?page=N` (2026-12-09) | PDF 원본 N쪽(1부터)을 PNG로(긴 변 2,200px, pdfium이 CropBox·/Rotate를 적용해 그린 화면, 양식에 입력한 값 포함). 헤더 `X-Page-Count`에 전체 쪽 수. 텍스트 찾기 중 원본 쪽 안을 칠하는 보기용 | `200` `image/png` | `404` 문서 없음, `409` PDF가 아님·쪽 범위 밖·암호·손상 |
| `GET /api/live/documents/{id}/source-page-find?page=N&find=&ignore_spaces=` (2026-12-09) | 그 쪽에서 찾은 자리 `{page, pages, hits:[[[왼쪽, 위, 오른쪽, 아래], …], …], more}`: 자리마다 pdfium이 줄마다 묶은 상자들, `source-page` 그림에 대한 0~1 비율(왼쪽 위 원점). 원본 찾기(`source-text?find=`)와 같은 기준이다: 글자 층에서 화면에 보이는 글자만(가린 글자·CropBox 밖 제외), 한 줄 안에서, 대소문자·특수 공백 같게, 띄어쓰기 무시 선택. 한 쪽 500곳까지(`more`). `app/pdf_find.py`(대조 규칙 아님) | `200` | `404` 문서 없음, `409` PDF가 아님·쪽 범위 밖·손상, `422` `find` 없음·200자 초과 |
| `GET /api/live/documents/{id}/source-page-locate?page=N&text=&near=&nth=&box=` (2026-12-23) | 결과의 칸·줄이나 자동 대조의 상자가 그 쪽 어디인지. 응답은 `source-page-find`와 같은 모양이고 `hits`는 0~1곳(줄이 바뀐 칸은 줄마다 상자). `text`(2,000자까지)는 띄어쓰기·줄바꿈을 무시하고 찾는다. 같은 글이 여러 곳이면 같은 행의 다른 칸 글 `near`(8개까지 되풀이)와 높이가 가장 가까운 자리를 고르고, 그 행에도 여럿이면 왼쪽부터 `nth`번째(0부터)다. `box`는 `table_layout` 지점의 `bbox`를 쉼표로 이은 값이고 있으면 `text` 대신 쓴다 | `200` | `404` 문서 없음, `409` PDF가 아님·쪽 범위 밖·손상·글과 상자가 모두 없음·상자 숫자 오류 |
| `GET /api/live/documents/{id}/source-preview` | 텍스트 첫 60,000자 또는 XLSX·XLSM의 `sheet` 전체(`cell`은 고른 칸). 창(2026-12-11): 시트 전체를 A1부터 값·채우기·테두리·병합·도형·메모가 끝나는 곳 조금 뒤(아래 2행·오른쪽 1열, 적어도 12행·6열)까지 준다. 행 끝 글이 빈 이웃 칸 위로 넘쳐 보이면 그 글이 들어갈 데까지 빈 열을 더 준다(40열까지, 글 폭은 전각 글자 = 글꼴 크기로 어림). 칸 수(행 × 열)가 40,000을 넘는 시트만 고른 칸이 위쪽 1/3에 오는 창(적어도 100행)으로, 열이 256개를 넘으면 고른 칸 둘레 256열로 나눠 주고, `extent: [내용 끝 행, 내용 끝 열]`·`first_col`로 나머지가 있음을 알린다(화면이 '시트가 커서 N~M행을 그렸습니다'와 위·아래·왼쪽·오른쪽 보기 단추를 보인다). `sheets`에는 차트 시트도 들어가고 `chart_sheets`가 그 이름이다. 차트 시트를 고르면 `chartsheet: {chart, width, height}`(px, 크기를 저장하지 않은 파일은 864×605)만 준다. 시트 칸 값은 Excel 한 칸 한도(32,767자)까지 그대로 주고, 넘은 칸은 앞부분만 주고 `cut`에 `[창 안 행, 창 안 열, 원본 글자 수]`로 밝힌다(2026-11-30, 전에는 500자에서 표시 없이 잘랐다). `widths`·`hidden`(2026-11-30): 창 안 열의 원본 너비(px, 저장된 열 너비 × 7, 숨긴 열은 펼쳤을 때의 폭)와 숨김. `hidden_rows`·`merges`(2026-12-04): 창 안 행의 숨김(직접 숨김·필터·그룹 접기)과 병합 범위 `[창 안 행, 창 안 열, 행 수, 열 수, 원래 범위 'A1:M1']`(원래 범위는 2026-12-08). 값이 있는 병합 첫 칸이 창 밖이면 그 값을 창 안 병합 부분의 첫 칸에 둔다. 칸 값은 저장된 계산값(data_only)이고 수식은 `formulas: [[창 안 행, 창 안 열, '=수식', 계산값 없음]]`(빈 글을 결과로 저장한 수식 `t="str"`·빈 `<v>`는 계산값 있음, 2026-12-08), 칸 안 그림(Excel 365 '셀에 배치', 저장값 `#VALUE!`)은 `[그림]`(2026-12-08), 숨긴 시트는 `hidden_sheets: {이름: 'hidden' | 'veryHidden'}`. 칸 글은 기호 글꼴 → 유니코드, 글자 단위 위·아래첨자 → 유니코드 첨자 `10⁶`·`CO₂`(2026-12-08, 사본 보정이 바꾼 공유·인라인 문자열을 쓰는 칸만, 같은 평문의 다른 칸은 그대로), 칸 안 체크박스 ☑·☐는 결과와 같은 규칙이고, 숫자·날짜·논리·글자 칸의 표시 형식은 Excel 화면 표기를 따른다(2026-12-11, 보기 전용 `app/xlsx_numfmt.py`: 구역과 조건 `[<60]`, 색 `[Red]`·`[ColorN]`, 지역 `[$-412]`·통화 `[$₩-412]`, 한자·한글 숫자 `[DBNum1~4]`(`一百二十三`·`일백이십삼`), 분수, 지수, 날짜·시간·요일(`aaaa` → `금요일`)·오전/오후·경과 `[h]`, 글자 구역 `@`, 빈칸 `_x`, 일반 서식 11자 규칙(SheetJS SSF와 같은 규칙), 참·거짓 `TRUE`·`FALSE`, 파일에 정의가 없는 동아시아 기본 서식 27~36·50~58은 한국어 뜻(31 = `yyyy"년" m"월" d"일"`), 시트 보기 설정 `showZeros=0`이면 0을 비운다, 지역 형식 기본 서식 14·22번은 한국어 간단한 날짜). 결과·원본 글자도 같은 해석기를 쓴다(2026-12-11, 일반 서식 숫자는 칸 폭에 따른 줄임 없이 15자리). 셀 위 글상자·그림·양식 컨트롤은 칸 값에 섞지 않고 `drawings`로 원래 자리에 준다(2026-12-09, 전에는 놓인 칸 값 끝에 `[그림 A1]`·글상자 글·`☑ Yes`를 붙였다; 파싱 결과와 원본 글자는 그대로 칸에 넣는다). `align`(2026-12-09): 칸 맞춤 `[[창 안 행, 창 안 열, 가로 'center'|'right'|'justify'|'centerContinuous'|'distributed'|'fill'|null, 세로 'top'|'middle'|'bottom'|null]]`, 왼쪽·기본값인 칸은 없다. 가로 '일반'은 Excel처럼 숫자·날짜 오른쪽, 참·거짓·오류 가운데, 병합 칸의 정하지 않은 세로는 아래. 화면은 선택 영역의 가운데를 같은 맞춤인 빈 이웃 칸까지 펴서, 균등 분할은 글자 사이를 고르게, 채우기는 칸 폭만큼 되풀이해, 셀에 맞춤은 글꼴을 줄여 그린다. `kinds`(2026-12-11): 행마다 열 한 자씩 `n` 숫자·날짜, `g` 일반 서식 숫자(옆 칸으로 넘치지 않고, 칸이 좁으면 화면이 글꼴 폭을 재서 `g`는 자릿수를 줄이고 그래도 안 되면 `####`). `fills`: 표시 형식의 채우기 `*x` `[창 안 행, 창 안 열, 앞 글, 채울 글자, 뒤 글]`(회계 서식의 통화 기호는 왼쪽, 숫자는 오른쪽). Excel 화면 재현(2026-12-09, `app/xlsx_view.py`, 보기 전용이라 파싱·대조 규칙과 별개): `heights` 창 안 행의 원본 높이(px, 숨긴 행은 펼쳤을 때), `fixed_rows`(2026-12-11) 높이를 고정한 행의 창 안 번호(`customHeight`, 또는 시트 기본 높이를 고정한 `sheetFormatPr customHeight`에서 높이를 적지 않은 행: Excel은 이 행만 저장된 높이로 그리고 넘치는 글을 자르며, 줄 바꿈 글은 첫 줄부터 보인다. 나머지 행은 Excel이 열 때 내용에 맞춰 다시 재므로 화면은 저장된 높이를 최소로 두고 내용에 맞춰 늘린다. 병합 칸은 Excel이 행 높이를 재지 않으므로 늘 병합 범위 높이에서 자른다), `line` 줄 바꿈 글의 줄 간격(글꼴 크기 배수: 기본 행 높이 ÷ 기본 글꼴 크기, 시트 기본 높이를 고정했거나 어긋나면 한국어 글꼴 1.5·그 밖 1.364), `font` 통합문서 기본 글꼴 `{name, size(pt)}`, `gridlines` 눈금선 표시(`sheetView showGridLines`), `styles`·`cell_styles` 칸 서식 목록(같은 서식은 한 번)과 `[창 안 행, 창 안 열, 서식 번호]`(서식: `bold`·`italic`·`underline` 'single'|'double'·`strike`·`size`(pt)·`font`·`color`·`fill` '#RRGGBB'·`border: {top|right|bottom|left: [px, 'solid'|'dashed'|'dotted'|'double', 색]}`·`wrap`·`shrink`·`indent`·`rotate`·`gradient {type 'linear', degree | 'path', center, stops: [[위치, 색]]}`·`diagonal [px, 선, 색, 위로, 아래로]`, 기본 글꼴과 같은 값은 빠짐; 테마 색·tint, 색 번호표, 무늬 채우기는 전경색 비율로 섞은 한 색; 병합 칸의 오른쪽·아래 테두리는 범위 끝 칸에서. 2026-12-11부터 칸 서식 아래에 Excel 표('표 서식', `xl/tables`)와 피벗 표(`xl/pivotTables`)의 스타일을 영역(머리글·줄무늬·합계 행·첫 열·마지막 열·소계·부분합 제목·페이지 필드)마다 깔고(기본 스타일 144가지는 `app/xlsx_table_styles.py`, 통합문서의 사용자 표 스타일 포함), 그 위에 조건부 서식의 덧칠(글꼴·채우기·테두리·표시 형식)·색조를 얹는다(`app/xlsx_tables.py`, `app/xlsx_conditional.py`)), `rich` 글자마다 서식이 다른 칸 `[창 안 행, 창 안 열, [{text, bold?, color?, script? 'sup'|'sub', …}]]`, `pictures` 칸 안 그림 `[창 안 행, 창 안 열, 그림 부분 경로, 브라우저가 그리는 형식]`, `notes` 칸 메모 `[창 안 행, 창 안 열, 글(1,000자까지)]`, `drawings` 셀 위 개체(쌓인 순서, 400개까지, 창과 겹치는 것만): 공통 `kind`·`name`·`alt`·`at`(파서가 그 글을 넣는 칸: 왼쪽 위 칸, 병합이면 범위 첫 칸)·`from`과 `to`(두 칸 고정) 또는 `ext` `[너비, 높이]`(px, 크기 고정)·`rotate`·`flip_h`·`flip_v`. 자리는 `[창 안 행, 창 안 열, 그 행 위에서 px, 그 열 왼쪽에서 px]`(Excel px·숨긴 칸 0, 창 밖이면 가장 가까운 창 끝 칸에서 잰 음수이거나 칸보다 큰 값). `shape`: `geom`(prstGeom, 사용자 정의 도형은 `custom`), `adjust`(2026-12-11, 저장된 조정값 `{adj: 30000}`), `custom`(2026-12-11, `a:custGeom`을 `{av, gd, rect, path:[{w, h, fill, stroke, c:[['M'|'L'|'Q'|'C', 점…] | ['A', wR, hR, stAng, swAng] | ['Z']]}]}`로, 화면 `compare/shapeGeometry.ts`가 기본 도형과 같이 계산), `fill`·`opacity`, `line {color, width(px), dash, head?, tail?}`, `text {anchor, inset[px×4], wrap, vertical, paragraphs: [{align, size, runs}]}`(도형 서식 `style`의 채우기·선·글자색 참조, 기호 글꼴 글자는 유니코드). `line`(연결선·선 도형), `picture`(`src` 그림 부분 경로·`format`·`drawable`·`crop` [왼, 위, 오른, 아래 비율]), `group`(`children`마다 `rel` [x, y, w, h] 그룹 안 비율), `frame`(차트·SmartArt·개체 자리: `label` '막대 차트' 등·`title`·`series`. 차트면 `chart`(2026-12-11, `app/xlsx_chart_view.py`): 종류 묶음 `groups`(막대 세로·가로·묶은·누적·100%, 꺾은선·부드러운 선·표식, 영역, 원형, 도넛, 분산형, 방사형, 거품형)마다 계열의 이름·범주·값(차트에 저장된 표시값, 없으면 참조 칸의 저장된 값)·색(없으면 테마 강조색 `auto`)·데이터 레이블, 축(삭제·역순·최솟값·최댓값·주 단위·표시 형식·눈금선·제목), 범례 자리, 제목, 둥근 모서리. 화면은 SVG로 그리고 축 범위는 Excel 자동 규칙(0 포함, 위로 5% 여유, 눈금 10칸 이하의 1·2·5 단위)을 쓴다), `control`(양식 체크박스·옵션 단추: `text` '☑ Yes', `state`). 숨긴 도형(`cNvPr hidden`)은 빠진다. 조건부 서식(2026-12-11): 규칙을 저장된 칸 값으로 계산한다(값 비교·수식(`app/xlsx_formula.py`, 상대 참조는 규칙 범위 첫 칸 기준, 모르는 함수·구조적 참조면 그 규칙만 칠하지 않음)·글자 포함·날짜 기간·상위/하위·평균·중복/고유·빈 칸·오류, 우선순위와 '참이면 중지'). `bars: [[창 안 행, 창 안 열, {start, end(칸 폭 비율), color, gradient, border, rtl, axis?, axis_color?}]]`(Excel 2007 막대는 10~90%, 2010 확장(x14)은 길이·단색·테두리·음수 색·축), `icons: [[창 안 행, 창 안 열, 아이콘 집합, 번호(0 = 가장 낮은 값)]]`(사용자 지정 아이콘 포함). '막대·아이콘만 보기'면 칸 글을 비운다. `buttons: [[창 안 행, 창 안 열]]`: 표·시트 자동 필터와 피벗 표의 드롭다운 단추 칸. 스파크라인·틀 고정·확대 비율은 그리지 않는다. 겉모양을 읽다 실패하면 그 항목만 비우고 칸 값은 그대로 준다. 배치를 읽지 못하면 `widths`·`hidden`·`hidden_rows`·`heights`가 `null` | `200`, `kind`가 `text` 또는 `sheet` | `404` 문서 없음, `409` 미지원 또는 원본 오류 |
| `GET /api/live/documents/{id}/history` | 상태 변경·접수 실패 이벤트 | `200`, `{ "id": ..., "history": [...] }` | `404` 문서 없음 |
| `POST /api/live/documents/{id}/structure` | 원본 구조 분석(하위 문서·링크·플래그). 원본·처리 상태는 바꾸지 않고 `runtime/structure/{id}.json`에 저장 | `200`, `{id,name,format,inspected_at,root,summary}` | `404` 문서 없음, `409` 저장 경로 확인 불가, `403` 허용되지 않은 Origin |
| `GET /api/live/documents/{id}/structure` | 마지막 구조 분석 결과 | `200` | `404` 문서 없음, `409` 분석 결과 없음·읽기 실패 |
| `GET /api/models`, `POST /api/models/{key}/test`, `POST /api/models/{key}/models` | 생성 모델(`connections`의 `primary`·`secondary`), `embedding`, `ocr`, `doc_ocr`, `reranker`, `decision` 상태(키 값 제외, `saved`는 화면 저장값 사용). 사용자가 요청할 때만 용도별 응답 시험·목록 조회를 한다. OCR 목록은 draft 경로를 쓴다. 생성 모델 확인은 선택한 추론 방식을 쓰고 최대 256토큰(낮음은 2,048)에서 빈 답·추론만 있는 답을 실패로 표시한다. | `200` | `404` 연결 없음, `409` 미설정, `403` 허용되지 않은 Origin |
| `GET /api/models`의 `check`·`checks` (2026-12-23) | 연결마다 마지막 확인 결과(시험 응답과 같은 모양 + `checked_at`). 임베딩은 `checks: {모델 ID: 결과}`. 저장 전 확인(`draft/test`)도 남긴다. 확인할 때와 주소·키·모델·추론 방식·API 형식·OCR 방식과 지시문이 모두 같을 때만 넣고, 아니면 뺀다. `<runtime>/settings/checks.json`에 두며 키 값은 담지 않는다(지문만). 조회할 때 게이트웨이를 부르지 않는다 | `200` | |
| `PUT /api/models/{primary\|secondary\|embedding\|reranker\|decision}`, `DELETE /api/models/{…}/saved` | 화면에서 연결 저장 `{label, base_url, model_id \| models[], api_key?, clear_api_key?, reasoning?}` · 저장값 지우고 `.env`로 되돌리기. `<runtime>/settings/connections.json`(0600)에 두고 `.env`보다 우선, 다음 요청부터 반영. `api_key`를 보내지 않으면 저장된 키 유지 | `200` 갱신된 목록 | `400` 주소·글자 형식 오류(계정 정보가 든 URL 거부), `404` 없는 자리 |
| `POST /api/models/draft/test`, `POST /api/models/draft/models`, `POST /api/models/embedding/test` | 저장하지 않고 입력 중인 값으로 확인 `{kind: chat\|embed\|ocr\|doc_ocr\|reranker\|decision, key?, base_url, model_id \| models, api_key?, protocol?, reasoning?}`(키를 비우면 저장된 키), 저장된 임베딩 연결로 짧은 문장 하나 임베딩(차원·지연) | `200` `{ok, status, latency_ms, …}` | `400` 입력 오류, `409` 미설정 |
| `POST /api/models/{reranker\|decision}/test` | 저장·시험 시 `protocol`을 고른다. `reranker`는 `rerank`(기본, `query/documents` → `results[].index/relevance_score`)·`ranking`(`query.text/passages[].text` → `rankings[].index/logit`) 중 하나다. 두 유한한 점수 중 관련 문장이 높아야 한다. `decision`은 `chat`(기본, YES 확인)·`classify`(`input` → `data[0].probs`가 비지 않고 모두 0~1) 중 하나다. 각 모델의 합성 입력만 보내며 실제 검색·분류에는 사용하지 않는다. | `200` 응답의 `ok`로 판정 | `400` 지원하지 않는 형식으로 저장, `409` 미설정 |
| `GET /api/models`의 `ocr`, `PUT /api/models/ocr`, `DELETE /api/models/ocr/saved`, `POST /api/models/ocr/test` (2026-11-24) | 문서 OCR 모델 연결 `{label, base_url, model_id, api_key?, clear_api_key?, mode: auto\|region\|page(비우면 `auto`), model_kind: document\|general, text_prompt, table_prompt, page_prompt, concurrency?}`(`concurrency`는 함께 처리하는 문서 전체가 동시에 보내는 OCR 요청 수의 합계 1~16: 보내지 않으면 저장값 유지, 빈 값이면 저장값을 지워 `.env`의 `OCR_CONCURRENCY`·기본 4, 범위 밖은 `400`. 응답의 `concurrency`는 지금 쓰는 값이고 다음 문서부터 적용, 2026-12-09)(지시문은 비우면 종류별 기본값. `document`는 `OCR:`·`Table Recognition:`·`document parsing.`, `general`은 `general_defaults`의 받아쓰기 지시문). 응답에 키 값 없음(`api_key_set`). `general`은 추론 끄기(`chat_template_kwargs.enable_thinking=false`, `reasoning.effort=none`, `reasoning_effort=none`)를 함께 보내고, 게이트웨이가 400·422·500·502로 거절하면 `chat_template_kwargs`만, 그다음 아무것도 없이 다시 보낸다(통한 방식을 프로세스 안에서 기억). 추론이 그래도 켜져 있으면 연결 확인의 `note`로 알린다. 출력 한도 4096(`general` 8192)토큰. `auto`는 서버가 고른다(`ocr_model.choose_method`): 범용 → 쪽, 이름으로 아는 쪽 단위 모델(Schift·Unlimited-OCR·DeepSeek-OCR) → 쪽, 이 PC에 레이아웃 모델이 있으면 → 영역, 없으면 → 쪽 전체를 글자 지시문으로 한 번. 응답의 `method:{mode, reason, prompt_field}`에 지금 쓰는 방식과 이유, 그림 전체를 읽을 때의 실제 지시문 필드가 있다. 연결 확인은 '시험성적서 판정: 적합'과 'OCR TEST 12.5 mg/mL'이 든 시험 그림을 실제로 읽혀 숫자 표기가 `12.5`와 일치하는지 보고, 한국어 줄을 못 읽었으면 `note`로 알린다. `model`은 게이트웨이가 응답에 적은 모델 이름(사용자가 누를 때만, **외부 모델 호출**). `POST /api/models/draft/test`에 `kind: ocr`로 저장 전 확인, `POST /api/models/draft/models`에 `kind: ocr`로 게이트웨이 모델 목록(모델 ID 없이도 됨, 키를 비우면 저장된 OCR 키) | `200` | `400` 입력 오류·방식 오류, `409` 연결 미설정 |
| `GET /api/models`의 `doc_ocr`, `PUT /api/models/doc_ocr`, `DELETE /api/models/doc_ocr/saved`, `POST /api/models/doc_ocr/test` (2026-12-28) | 선택 연결인 문서 OCR 모델. 본문은 `ocr`과 같되 `model_kind`는 늘 `document`다. `.env`는 `DOC_OCR_*`, 저장 위치는 `connections.json`의 `doc_ocr`. 설정하면 글자 읽기는 이 연결이, 도식의 연결·PDF 표의 칸·그림 설명·의심점 다시 읽기는 `ocr`(비전 모델) 연결이 맡는다. 실패해도 다른 쪽으로 바꿔 부르지 않는다. `ocr`이 미설정이면 `doc_ocr`이 모두 맡는다. 도식의 연결은 두 모델을 함께 쓸 때 그림마다 비전 모델 호출이 한 번 늘고, 문서 OCR 모델이 읽은 글자에 양 끝이 있는 연결만 넣는다. 동시 호출 수는 글자를 읽는 연결의 값을 두 모델이 함께 나눠 쓴다. 파싱 조건 지문은 둘을 함께 연결했을 때만 `vision` 항목이 더해진다 | `200` | `ocr`과 같음 |
| `GET /api/live/documents/{id}/source-text` (2026-11-26) | **파서와 별개로 원본에서 직접 읽은 글자**(`app/source_text.py`). 기본은 단위 목록 `{format, method, notes, truncated, units:[{key,label,page,sheet,kind,note,chars,lines}]}`. `?unit=<key>`면 그 단위의 줄 `{unit:{…, lines:[{text, ref, row?, cells?}]}}`, `?find=<글자>`면 찾은 줄 `{hits:[{unit,label,page,sheet,ref,row,text,count,cell?}], total, more, truncated, ignore_spaces, no_text_units, no_text_labels}`(2026-12-03 확장): `limit`(1~500, 기본 50)개까지 주고 `total`은 찾은 줄 수(10,000줄에서 세기를 멈추고 `more`), 줄마다 나온 횟수 `count`, 시트면 처음 나온 셀 `cell`(셀의 표기 후보 `alts`로도 찾음). 대소문자·특수 공백은 같게 보고, `ignore_spaces=true`면 띄어쓰기를 무시한다. `no_text_units`·`no_text_labels`(앞 10개)는 글자 층이 없거나 깨진 쪽(`scan`·`garbled`)으로, 찾기에 들지 않는다. 원문 대조의 텍스트 찾기가 쓴다. 찾기는 `app/source_find.py`에 두어 자동 대조 규칙 지문(`qc._RULE_MODULES`)에 들지 않는다(찾기를 고쳐도 업데이트 뒤 기존 문서를 다시 대조하지 않음, 테스트로 고정). 단위는 PDF 쪽(`p3`, 글자 층 없는 쪽은 `kind: scan`, 깨진 글자 층은 `garbled`)·PPTX 슬라이드(`p3`, 숨김은 `hidden`)·XLSX·XLSM 시트(`sheet:<이름>`, 셀 `{cell, value, alts}`, 칸 안 그림 칸은 넣지 않음(2026-12-08))·DOCX `body`·`headers`·`notes`·텍스트 `body`. 글자도 그림도 선도 없는 PDF 쪽은 `scan`이 아니라 `note: 그려진 것이 없는 빈 쪽`인 보통 쪽이다(2026-12-23). **`?run=<실행 ID>`(2026-12-10)**: 그 실행을 만든 조건(실행 `evidence`의 파싱 설정·인코딩·구분자·숨긴 칸, 자동 대조와 같은 `run_plan.source_dialect`)으로 읽는다. 예: Word `docx_changes=original`로 파싱한 실행이면 변경 전 글에서 찾는다. 없으면 문서 기본 보기(추천 파싱 설정)로 전과 같다. 단위 목록·단위·찾기 응답 모두 `basis:{run_id(없으면 null), policies(읽은 파싱 설정 값), legacy(그 실행에 기록이 없어 그 항목이 생기기 전 동작으로 읽은 항목), encoding?, delimiter?, hidden?}`가 있다. 원문 대조 화면·작업 도구(`source`)는 보는 실행을 늘 넘긴다. 읽은 원본 글자는 서버가 읽은 조건별로 3개까지 잠시 둔다(실행끼리 섞이지 않음) | `200` | `404` 문서·단위 없음, 이 문서의 성공 실행이 아닌 `run`, `409` 읽을 글자 층이 없는 형식(이미지·SVG 등)·손상·암호·구성 요소 없음(문장으로 사유) |
| `GET /api/live/documents/{id}/verify?run=&severity=&unit=&kind=&order=&offset=&limit=&unreviewed=` (2026-11-26, 2026-11-27 원장) | **자동 대조 원장**(`app/verify.py` → `qc_runs`·`qc_findings`): 파싱 결과(기본 최신 성공 실행)를 원본 글자와 비교한 의심 지점. 판정이 아니라 후보다. 성공 실행을 저장할 때 같은 트랜잭션에서 '미평가'로 등록하고 같은 작업자가 이어 계산하며, 없으면(예전 실행·규칙 버전 변경) 조회할 때 계산해 저장한다. 응답 `{id, run_id, is_latest, document_status, rule_version, qc_state, method, format, parser, source_layer, summary:{…}, units:[…], spots:[…한 쪽], spots_total, spots_matched, page:{offset, limit, order, next}, top, top_spots, notes, reasons, checks, contract, gate, verdicts}`. **`spots`는 우선순위 순(높음 → 원본 단위 순서 → 결과 줄)으로 한 쪽**(기본 400, 최대 1,000)이고 `page.next`로 이어 받는다(예전에는 문서 순서 앞 400곳으로 잘라 우선순위 1위가 빠질 수 있었다). `order=document`면 S번호 순. `severity=high,medium`·`unit=p3`·`kind=changed,missing`으로 거른다. `unreviewed=true`면 사람이 판정(맞음·틀림·보류)한 지점을 뺀다. 지점마다 `id`(finding ID)·`rank`·`source_layer`(`pdf_text_layer`·`pdf_hidden_layer`·`ooxml_xml`·`xlsx_values`·`xlsx_chart_cache`·`csv_records`·`text`·`mime_parts`·`ocr_model`). PDF에서 자리를 아는 지점(`table_layout`·숨은 글자 층·독립 검증)에는 `bbox`(왼쪽, 위, 오른쪽, 아래)가 있다. 글이 놓인 방향을 기준으로 한 좌표이고 아래로 갈수록 작아진다. 화면에는 `source-page-locate`로 바꿔 그린다. `reading`은 그 지점을 OCR 모델로 다시 읽은 마지막 기록이다(없으면 없음). `top_spots`는 우선순위 앞 20곳의 상세. `gate`·`reasons`·`checks`는 §11. 이미지·SVG는 결과 전체를 `image_ocr` 지점 하나로 돌려준다 | `200` | `400` 심각도 값 오류, `404` 문서·실행 없음, `409` 성공 결과 없음·원본 글자를 읽을 수 없음 |
| `POST /api/live/documents/{id}/verify/spots/{ref}/reading?run=` (2026-12-27) | **의심점 재판독.** 그 자리를 PDF 원본에서 오려 OCR 모델에 보낸다(사람이 누를 때만). 원본 글자·파서의 값·의심한 까닭은 보내지 않는다. 응답 `{text, model, same_model, source_absent, result_absent, source_values, result_values, created_at}`: 모델의 답에 없는 원본 값과 결과 값. 어느 쪽이 맞는지 정하지 않고 결과·판정·심각도를 바꾸지 않는다. `same_model`은 그 지점이 OCR 모델이 읽은 글일 때 참(같은 모델이 다시 읽은 것은 독립 근거가 아니다). 부를 때마다 `spot_readings`에 쌓는다 | `201` | `404` 문서·실행·지점 없음, `409` 자리가 기록되지 않은 지점·PDF가 아님·OCR 모델 미연결·모델 실패 |
| `GET /api/live/documents/{id}/verify/spots/{ref}?run=` (2026-11-27) | 의심 지점 하나. `ref`는 S번호(`S441`) 또는 finding ID(`F` + 16진수 12자). 받은 쪽에 없는 지점(주소의 `check=S441`)을 바로 연다 | `200`, 지점 + `{run_id, rule_version}` | `404` 문서·실행·지점 없음, `409` 형식 오류·원본을 읽을 수 없음 |
| `GET /api/live/qc-patterns` | 자동 대조 지점 전체 집계와 판정별 사례. `seed=0..4294967295`(기본 0, 사례 추출에만 적용). 문서함 필터와 무관하며 별도 실행을 만들지 않는다(§11). | `200` | `422` 잘못된 인자 |
| `GET /api/live/qc-sample` | 문서함 전체의 검수 표본. `mode=priority`(기본) 또는 `random`, `limit=1..100`(기본 20), `seed=0..4294967295`(기본 0). 원본·추출 결과·모델 호출 없이 최신 원장을 읽는다(§11). | `200` | `422` 잘못된 인자 |
| `GET /api/live/qc-summary` (2026-11-27) | **처리 깔때기**: 반입 전체 `documents`(메일·ZIP에서 꺼낸 `taken_out` 포함) → 파싱 완료 `parsed` → 자동 대조 `qc_done`(나머지 `qc_pending` 미평가·`qc_unavailable` 대조 불가) → 판정 상태 `states:{needs_review, undetermined, no_findings, pass_candidate}`(최신 성공 실행, 사람 판정 합침). `not_parsed`는 파싱하지 못한 사유(오류 코드·상태)별 수, `human_decided`는 사람 판정이 있는 문서 수. 마지막 단계만 보고 처리율을 말하지 않도록 분모를 차례로 준다 | `200` | `403` 허용되지 않은 Origin |
| `GET /api/live/reviews?status=&doc=&limit=` (2026-11-26) | **검수 요청(V번호)** 목록, 최신 먼저. `status`는 `open`(확인 전)·`correct`(맞음)·`wrong`(틀림)·`unclear`(보류)·`all`, `doc`은 문서 ID. `counts`는 상태별 전체 수(거른 목록과 별개) | `200`, `{reviews:[Review], counts}` | `400` 상태 값 오류, `403` 허용되지 않은 Origin |
| `POST /api/live/reviews` (2026-11-26) | 검수 요청 만들기 `ReviewCreate`. 작업 에이전트(`origin: agent`, 기본)는 `flag` 도구로, 화면(`origin: console`)은 원문 대조의 자동 대조 지점에 판정을 누를 때 만든다. `spot`(S번호 또는 finding ID)이나 `finding_id`를 주면 서버가 그 실행의 **원장 전체**에서 지점을 찾아(화면이 받은 한 쪽 밖도 된다) 위치·원본/결과 글자·종류·심각도와 기본 `note`, `finding_id`·`rule_version`을 채우고, **같은 문서·실행·finding ID는 하나만** 둔다(기존 것을 `created:false`로 돌려줌. finding ID가 없던 예전 요청은 S번호로). `run_id`를 생략하면 최신 성공 실행. 지점이 없으면 `note`가 필요하다 | `201`, `Review + {created}` | `404` 문서·실행 없음, `409` note 없음·없는 지점·성공 결과 없음, `422` 형식 오류 |
| `PATCH /api/live/reviews/{n}` (2026-11-26) | 사람의 판정과 메모 `{status?, comment?}`. 상태를 바꾸면 `decided_at`을 남기고, `open`으로 되돌리면 지운다 | `200`, `Review` | `400` 바꿀 값 없음, `404` 없는 번호 |
| `GET /api/agent/activity?limit=` (2026-11-24, 2026-11-26·2026-11-30 바뀜) | 작업 에이전트(MCP·CLI)의 묶음·호출 기록과 **에이전트가 다룬 문서**. `runtime/agent/`와 문서·검수 요청을 읽기만 한다. 묶음·호출의 문서는 `seq`(D번호)로 준다. `documents`: 묶음·도구 호출·에이전트 검수 요청에 나온 문서 `{id, seq, name, format, status, error_code, updated_at, last_agent_at, last_action, waiting_batch, batches, calls, reviews:{open,correct,wrong,unclear}}`(최근 순). `last_agent_at`·`last_action`은 **그 문서에** 한 마지막 작업이다: 묶음이면 그 묶음 동안 서버가 그 문서의 처리를 끝낸 시각(`document_events`의 completed·failed·unsupported → `parsed`·`parse-failed`·`unsupported`), 다시 파싱하지 않고 묶음에 넣기만 한 문서는 묶음 시작(`linked`), 등록·접수 오류는 `batch-error`, 문서 하나를 다룬 도구 호출은 그 호출 시각과 도구 이름(`verify` 등), 에이전트 검수 요청은 `flag`. `parse`·`wait`의 묶음 요약은 묶음 문서 전체를 `docs`에 적지만 문서별 마지막 작업과 `calls`(문서별 도구 호출 수)에는 세지 않는다. 진행 중인 묶음에서 아직 처리 전이면 `waiting_batch`(B번호), 그때 시각이 없을 수 있다. 시각 비교는 문자열이 아니라 시각으로 한다(작업 도구는 PC 현지 시각, 서버는 UTC로 남긴다). `calls`: `{ts, tool, args, kind, repeat, ms, result, text(에이전트가 받은 결과 앞 12,000자), docs, session(연결 표식)}`. 예전의 `reports`(타이핑용 보고서)는 2026-11-26에 뺐다. 작업 도구는 Origin 없이 부르고, 브라우저는 로컬 화면 Origin만 허용 | `200`, `{available, batches, documents, calls}` | `403` 허용되지 않은 Origin |
| `GET /api/lineage` | 문서 계보(판 묶음·최신 판단·포함·참조 연결 상태). 업로드 목록과 **이미 실행해 둔** 구조 분석 결과만 읽고 분석·파싱을 새로 시작하지 않는다(2026-12-11 예시 출처 `source=example` 제거, 인자는 무시) | `200`, `LineageData` | — |
| `GET /api/retrieval/config` | 임베딩 연결(`EMBED_*`와 주소가 있는 `MODEL_*`·`MODEL2_*`, 키 값 제외), 모델 사양, 청킹 전략 설명, 요청 한도, 벡터 캐시 크기 | `200` | `403` 허용되지 않은 Origin(이하 `/api/retrieval`, `/api/vectordb` 공통) |
| `GET /api/retrieval/documents`, `GET /api/retrieval/samples` | 청킹 원문 후보: 성공 결과가 있는 실제 문서 / 합성 예시 3종(`sop` 절차서, `report` 그림 많은 점검 보고서, `coa` 표 많은 시험 성적서)과 요소 구성 | `200` | |
| `POST /api/retrieval/chunk` | `{source: {doc_id, run_id?} · {sample} · {text,name}, strategies(1~6개), limit_tokens, parallelism?, embed?, generate?, summary_only?}`(`run_id`, 2026-12-10: 그 문서의 성공 실행 하나를 골라 나눈다. 없으면 문서가 지금 가리키는 결과. 다른 문서·없는 실행은 `404`. 고른 실행이 최신이 아니면 `source.is_stale`) → 원문 요소 목록(제목·본문·목록·표·그림·캡션·코드·반복 머리말, 쪽)과 전략별 청크·통계·요소별 결과(`outcomes`, `by_kind`). 실제 문서(2026-11-27)는 `source`에 나눈 본문의 성공 실행 `run_id`·`text_sha256`과 그 실행의 판정 `qc:{state, label, unresolved, rule_version}`를 주고, 청크마다 청크 글을 만든 구간(`source_spans`, 아래)이 덮는 원본 영역 `regions:[{page}\|{sheet}]`와 **그 구간과 겹치는, 사람이 아직 판정하지 않은 의심점** `qc:[{key, id, severity, kind, message, page, sheet, cell, line, line_end, source_hit, result_hit, source_layer}]`(최대 12)·`qc_total`, 표시 `unverified`를 붙인다(청킹을 막지는 않는다). 전략은 기준선 4종(고정·재귀·문장·제목 구조)과 요소 인지·부모-자식·페이지 단위, 의미 기반(`semantic`), 문맥 기반(`context`), 문맥 + 의미(`hybrid`)다. 의미 기반은 캐시에 있는 문장 임베딩만 쓰고, 없으면 그 전략만 `pending {missing,total,model}`으로 돌려준다. 사용자가 '나누기'를 누른 요청(`embed: true`)에서만 임베딩 연결을 호출하고 결과를 캐시에 넣는다. 문맥 경계는 `generate:true`일 때만 생성한다. 세부 계약은 §13 참고 | `200` | `400` 원문·전략 오류, `404` 문서 없음, `409` 성공 결과 없음, `413` 원문·청크 수 한도 초과 |
| `GET /api/retrieval/collections` | 현재 성공 실행에 연결된 벡터 컬렉션과 문서 메타데이터. 예시 제외 | `200` | |
| `GET /api/retrieval/inventory` | 파싱 성공 이력이 있는 문서의 벡터 관리 목록. `state` 상태, `q` 이름 일부·D번호, `offset` 0부터, `limit` 1~200(기본 50). 전체 상태별 수와 컬렉션 요약, 필터 결과 수와 문서 한 쪽을 반환한다. 모델과 Milvus 호출 없음 | `200` | `422` 범위 밖 |
| `POST /api/retrieval/compare-search` | `{collection, doc_id?, question, limit?, allow_model:true}` 같은 범위의 키워드·의미·결합 검색. 결과 수는 방식별 1~50(기본 10). §13 | `200` | `400` 질문·모델·개수 오류, `409` 대상 변경, Milvus 오류 |
| `POST /api/retrieval/search` | `{collection, doc_id?, question, allow_model:true}`으로 선택 범위의 청크 검색 | `200` | `400` 질문·모델 오류, `409` 대상 변경, `502` 등 Milvus 오류 |
| `POST /api/retrieval/tokens` | 고른 연결·모델로 표본 텍스트(최대 16개)를 임베딩해 실제 토큰 수·차원을 잰다. **외부 모델 호출** | `200` | `400` 표본 오류, `409` 연결 미설정 |
| `GET`·`PUT /api/retrieval/questions`, `POST .../questions/parse`, `GET .../questions/export?format=csv\|jsonl` | 평가 질문 세트(질문·정답 문서·정답 구절). `runtime/retrieval/questions.json`에 저장 | `200` | `400` 형식 오류, `409` 저장 파일 읽기 실패 |
| `POST /api/retrieval/runs` | 문서(실제·`sample:<id>`)·청킹 프리셋·후보 모델·`top_k`로 검색 정확도 평가 시작. 결과는 질문 유형(본문·표·그림)별 지표 포함. 한 번에 하나만 실행: 실행 ID를 먼저 예약한 뒤(2026-12-10) 계획을 만든다. 문맥 경계 생성에는 `generate:true`가 필요하다. 의미 기반과 두 단계의 추가 분할에는 문장 임베딩을 쓴다. 다른 평가가 실행·준비 중이면 계획을 만들기 전에 `409`라 겹친 요청은 청킹·외부 호출을 하지 않는다. 계획 오류·예외·준비 중 취소는 예약을 풀어 다음 요청을 막지 않는다. **외부 모델 호출**, 청크 벡터는 `runtime/retrieval/embeddings.sqlite3`에 캐시 | `202`, `Run`(`id`로 아래 경로를 부른다) | `400` 요청 오류, `409` 다른 평가 실행·준비 중이거나 시작 전에 취소함 |
| `GET /api/retrieval/questions/example` | 합성 예시 문서에 맞춘 예시 질문(본문·표·그림 유형). 저장하지 않음 | `200` | |
| `POST /api/retrieval/plan` | `{doc_ids, preset, models}` → 고른 청킹으로 나눈 청크 수와 모델별 입력 한도 초과 청크·벡터 용량, 유형별 질문 수. 외부 호출 없음 | `200` | 알 수 없는 문서는 `errors`에 담음 |
| `GET /api/retrieval/runs/current` | 지금(또는 마지막) 평가. 화면이 처음 열릴 때 평가를 **찾는 데만** 쓴다 | `200`, `{run}`(없으면 `null`) | |
| `GET /api/retrieval/runs/{id}`, `POST .../runs/{id}/cancel`, `GET .../runs/{id}/questions/{index}?combo=` (2026-12-10) | 그 실행의 진행 상태와 결과, 그 실행만 취소(`{cancelled}`; 다른 평가는 취소하지 않음, 계획을 만드는 중이면 예약을 풀어 시작하지 않게 함), 질문별 검색 결과. 질문별 상세는 지금 평가만 메모리에 있다. 다른 평가로 바뀌었거나 서버를 다시 켜 상세가 없으면 **`410`**(다른 평가의 질문을 대신 주지 않는다). `…/runs/current/cancel`은 지금 평가를 취소하고, 계획을 만드는 중이면 그 준비를 취소한다. 화면은 시작 요청이 끝나야 실행 ID를 알므로 '준비 취소' 버튼이 이 경로를 쓰고, 시작 요청은 `409`(시작하기 전에 취소)로 끝난다. 예전 화면용 `…/runs/current/questions/{index}`는 지금 평가에 그대로 작용한다 | `200` | `404` 모르는 평가·질문, `410` 바뀐 평가의 상세(사유 문장) |
| `GET /api/vectordb/milvus/collections` | 설정한 서버·DB와 대상 지문, 컬렉션·필드 목록, 임베딩 모델 확인에서 측정한 차원. 미설정이면 `configured:false`와 빈 목록 | `200` | Milvus 오류 |
| `POST`, `PATCH`, `DELETE /api/vectordb/milvus/collections` | 생성 `{target,name,dims}`, 이름 변경 `{target,name,id,revision,new_name}`, 삭제 `{target,name,id,revision,confirm}`. §13 | `200` | `400` 입력, `409` 변경·중복·관리 범위 밖, `502` 등 외부 오류 |
| `GET /api/vectordb/milvus/settings`, `PUT /api/vectordb/milvus/settings` | `GET`은 공개 설정과 `origin`(env 또는 saved)·`revision`을 반환한다. `PUT`은 `{revision, uri, db, timeout, token?, clear_token?}` 저장 또는 `{revision, use_env:true}`로 서버 환경 설정 복원. 네트워크 호출 없음 | `200` | `400` 설정 오류, `409` 오래 열린 화면 |
| `GET /api/vectordb/sources`, `POST /api/vectordb/milvus/check` | 출처(예시 데이터·Milvus)와 연결 설정의 공개 정보(토큰 값 제외), Milvus 연결 확인. `sources`는 Milvus에 요청하지 않으며, 최근 연결 실패로 쉬는 중이면 `milvus.unreachable`(`retry_in`초, `error`)을 담고 기본 출처를 `example`로 돌려준다. `check`는 사용자가 누를 때만 실제로 요청하고 쉬는 상태를 풀어 다시 시도한다. 본문이 없으면 현재 연결, 저장과 같은 본문을 주면 저장 전 초안을 확인한다 | `200` | |
| `GET /api/vectordb/{source}/tree`, `GET .../collection?db=&name=` | 데이터베이스·컬렉션·파티션 트리, 컬렉션 스키마·인덱스·감지한 필드 역할(텍스트·문서·순서·쪽) | `200` | Milvus 오류의 상태 코드와 메시지를 그대로 전달. 연결 실패(연결 거부·시간 초과·인증서)와 `collections/list`의 HTTP 404(Milvus REST v2 주소가 아님)가 나면 같은 주소로 30초(`UNREACHABLE_COOLDOWN`) 동안 요청을 보내지 않고 `503`으로 바로 답한다. 첫 오류는 원래 메시지(`502`/`504`)를 보여 준다 |
| `POST /api/vectordb/{source}/browse`, `/chunk`, `/similar`, `/documents`, `/document` | 청크 조회(필터·파티션·페이지, `offset+limit` 16,384 미만), 청크 상세, 유사 청크, 문서 값 목록, 한 문서의 청크를 순서대로 다시 읽기. **읽기 전용**, 쓰기·삭제 요청 없음 | `200` | `422` 요청 값 오류, Milvus 오류 전달 |

청킹 비교의 `parallelism`은 동시에 실행할 전략 수다. 기본값은 1이고 현재 서버는 1~4의 정수를 받는다. 화면은 `GET /api/retrieval/config`의 `caps.max_parallel_strategies`로 한도를 확인한다. 요청마다 원문을 한 번 읽고, 서버 프로세스 전체에서 최대 네 전략을 동시에 실행한다. 결과 배열은 요청 순서를 유지하며 잘못된 전략의 오류는 해당 결과에 담긴다.

`202`는 요청이 **접수되었다는 뜻**이다. 반환된 스냅샷의 `processing`은 실행 중 **또는 대기열에서 대기 중**(게이트웨이 장애로 다시 시도를 기다리는 것 포함)을 뜻하며, 결과가 준비됐음을 의미하지 않는다. 아주 빠른 처리는 응답 후 조회 시 이미 끝나 있을 수 있다. 목록을 다시 조회하거나 상세 문서를 폴링해 최종 상태를 확인한다.

예시 health 응답:

```json
{"status":"ok","mode":"local","live_processing":"available","code":"123456789abc"}
```

브라우저 실제 업로드 예시의 형태는 다음과 같다. 아래는 요청 구조 예시이며 실행하면 지정 파일이 로컬 `runtime/uploads/`에 실제로 저장된다.

```http
POST /api/live/documents?filename=sample.txt HTTP/1.1
Content-Type: application/octet-stream

예시 내용
```

파일 하나당 요청 하나를 보낸다. 화면은 파일을 `FileReader.readAsArrayBuffer`로 읽어 그 바이트를 본문으로 보낸다(고객사 보안 프로그램이 multipart 전송을 막는다). 현재 프론트는 여러 파일을 고르면 순차적으로 개별 요청을 보낸다. 업로드 중 실제 처리 화면을 벗어나면 이미 요청한 파일은 서버에 저장됐을 수 있다. 진행 중 요청이 성공하면 이후 파일의 전송이 중단될 수 있고 실패 경로에서는 후속 요청이 계속될 수도 있다. 완료 여부는 실제 목록에서 다시 확인해야 하며 일괄 업로드 재개는 구현되지 않았다. 요청 본문에 경로·원본 ID·사용자 ID를 넘기는 방식은 없다.

## 3. 실제 문서와 결과의 응답 스키마

### `LiveDocument`

아래 값은 예시다. `id`는 서버에서 만든 소문자 16진수 32자이며 입력 시 같은 형식을 검사한다. 시각은 코드상 UTC ISO 8601, 초 단위다. 실제 저장 경로와 결과 경로는 응답하지 않는다.

```json
{
  "id": "0123456789abcdef0123456789abcdef",
  "name": "sample.txt",
  "format": "TXT",
  "size_bytes": 37,
  "pdf_pages": null,
  "last_duration_ms": null,
  "ocr_calls": null,
  "ocr_descriptions": null,
  "ocr_retries": null,
  "status": "uploaded",
  "created_at": "2026-11-12T05:00:00+00:00",
  "updated_at": "2026-11-12T05:00:00+00:00",
  "parser": null,
  "error": null,
  "error_code": null,
  "seq": 12
}
```

`seq`(2026-11-24)는 문서 번호다. 올린 순서로 1부터 매기며 바뀌지 않는다(유일 인덱스). 화면과 작업 에이전트가 `D12`처럼 같은 번호로 부른다. 번호 열이 없던 DB는 시작할 때 기존 문서에 올린 순서(`created_at`, 같으면 저장 순서)대로 매긴다.

| 필드 | 의미 및 제한 |
|---|---|
| `id` | 서버가 생성한 문서 ID. 원천 문서의 ID나 콘텐츠 해시가 아님 |
| `name` | 정리된 표시용 파일명. 경로 구분자 앞부분과 제어문자 제거, macOS 분해형 한글(NFD)은 조합형(NFC)으로 바꾸고 방향 제어·폭 없는 글자(U+202E 등)는 뺀다. `℃`·`±`·`−` 같은 기호는 그대로 둔다(2026-11-19). 저장 경로에는 파일명을 사용하지 않음 |
| `format` | 파일명 마지막 확장자의 대문자. 확장자가 없거나 ASCII 영숫자 1–20자 조건에 맞지 않으면 빈 문자열. 이 값 자체는 확장자다. 처리 때는 내용 서명으로 다시 확인해 맞지 않으면 실패시킨다(§4-1) |
| `size_bytes` | 업로드한 바이트 수 |
| `pdf_pages` | 성공한 파서가 원본에서 센 PDF 전체 쪽 수. 빈 쪽도 포함한다. 다른 형식이나 기록이 없을 때는 `null` |
| `ocr_calls`, `ocr_descriptions`, `ocr_retries` | 마지막 성공 PDF 실행의 글자 인식 건수(쪽·그림), 그림 설명 건수, 추가 요청 횟수. 측정한 0건과 기록이 없는 `null`을 구분한다. 실행 목록과 상세에도 해당 실행의 세 수치를 준다. |
| `last_duration_ms` | 마지막 성공 실행의 파싱 시간. 기록이 없으면 `null`. 대기 중이거나 실패한 현재 작업의 시간으로 쓰지 않는다 |
| `status` | `uploaded` / `processing` / `completed` / `failed` / `unsupported` 중 하나 |
| `created_at`, `updated_at` | 서버에서 기록한 UTC 시각. 초 단위이므로 같은 초에 여러 변화가 발생할 수 있음 |
| `parser` | 현재 또는 마지막 처리 요청에 선택된 파서명. `null`일 수 있음. **마지막 성공 결과의 파서와 동일하다고 가정하지 말 것** |
| `error` | 마지막 처리 실패 등에 대한 표시용 문자열 또는 `null`. 자동 분기용 안정 코드가 아님 |
| `error_code` | 마지막 실패·미지원의 안정 사유 코드 또는 `null`(2026-11-19 추가). 값은 §4-1. 처리 접수·성공 시 `null`로 비운다. 추가 전에 실패한 문서는 `null` |
| `chunks` | 문서함 쪽·ID 조회에만 붙는 저장 청크 상태(2026-12-11) `{state: ready\|failed\|pending, count, error?}`. 성공한 파싱이 없으면 `null`. 파싱 상태(`status`)와 따로 간다: 청킹이 실패해도 `status`는 `completed` |

조건 없는 목록은 `documents` 배열로 전체를 반환하고 생성 시각 내림차순, 같은 시각에는 내부 등록 순서의 역순으로 정렬한다. 조건을 주면 서버가 검색·상태·확장자·정렬·커서를 처리한 한 쪽을 준다(2026-11-27, §2). 사용자·원천·파일명별 접근권한, 변경분 조회는 없다.

`documents`에 전체 쪽 수, 파싱 시간과 OCR 집계 세 값을 둔다. 열을 추가할 때 기존 최신 성공 실행의 `evidence.pages`, `duration_ms`, `evidence.ocr_timing`으로 한 번 채운다. 글자 인식은 `calls - description_calls`이며 재시도까지 포함한 총 요청은 `calls + retries`다. 원본 파일을 다시 열거나 위치가 기록된 마지막 쪽으로 전체 쪽 수를 추정하지 않는다. 새로 성공하면 실행 포인터와 함께 갱신한다.

### `ParseResult`

```json
{
  "id": "0123456789abcdef0123456789abcdef",
  "markdown": "예시 문서 본문",
  "parser": "python-text",
  "parser_version": "stdlib-3.13.12",
  "is_stale": false,
  "duration_ms": 25,
  "ocr_timing": null,
  "warnings": [],
  "warning_codes": [],
  "fidelity": null
}
```

- `markdown`은 마지막으로 **성공해 현재 연결된** 결과 파일의 텍스트다. 구조화 페이지/시트/셀 위치의 완전 보존을 보장하지 않는다. DOCX·XLSX·XLSM·PPTX에서 파서 결과에 없던 글상자·SVG 글자를 찾으면 끝에 `<!-- docops:supplement -->`와 `## 보충 추출: 파서 결과에 없던 원본 글자` 구획을 덧붙인다. 각 줄은 `- [글상자 · 시트!B3:D5 도형] 글자` 형식이며 **원래 위치가 아니다**. 종류는 글상자·SVG 글자·도형 연결·도형 그림 글자(EMF·WMF)·그림 OCR·머리말·꼬리말·각주·미주(2026-11-25, 본문에서 참조한 순서로 `각주 N`)·수식 원문이다(수식 원문은 계산값이 저장되지 않은 수식만. Excel이 빈 글을 결과로 저장한 수식 `t="str"`·빈 `<v>`는 결과가 있는 수식이라 넣지 않는다, 2026-12-08). XLSX·XLSM 글상자 줄은 `locations`에 시트·행·열이 남는다. XLSX·XLSM 표 밖 한 줄 글(Docling이 표에서 꺼낸 맨 위 전체 너비 제목 등, 2026-11-30)도 Docling이 남긴 시트 칸 좌표로 `sheet`·`row`·`column`·`columns`를 단다(같은 시트 조각 안에서 글이 같은 줄과 짝지음).
- `duration_ms`는 이 결과를 만든 성공 실행에서 파서를 호출하고 임시 결과 파일을 쓰기까지의 시간이다. 대기열, 앞선 실패 시도, 자동 대조 및 청킹은 제외한다. 기록이 없으면 `null`이다.
- `ocr_timing`은 PDF 실행 상세의 `evidence.ocr_timing`과 같다. 모델 미연결, 다른 형식, 측정 전 실행은 결과 API에서 `null`이다. 모델이 연결됐지만 요청이 없으면 `{"calls": 0}`이다. 요청이 있으면 다음 정수만 남긴다.
  - `calls`는 `page_calls`(쪽), `picture_calls`(그림), `description_calls`(설명), `table_calls`(PDF 표의 줄과 칸 나누기, 2026-12-23)를 합한 모델 호출 수다. 영역 방식은 각각의 영역을 센다. `concurrency`는 설정 상한, `peak`는 실제 최대 동시 요청 수다.
  - `request_ms`는 PC에서 본 요청 구간(연결 준비, 전송, 응답 대기와 읽기)의 합집합 길이다. `active_ms`는 각 호출의 첫 요청부터 마지막 응답까지 재시도 사이의 대기도 넣어 같은 방식으로 센다. 병렬 구간은 한 번만 세고 두 값을 서로 더하지 않는다. 호출별 중앙값 `median_ms`, 최장 시간 `slowest_ms`와 그 쪽 번호 `slowest_page`도 재시도 대기를 포함한다.
  - `reused`(2026-12-22)는 전에 읽은 답을 다시 쓴 쪽·그림 수다. 있을 때만 나오고 `calls`에는 넣지 않는다. 문서함의 `ocr_calls`에는 글자를 얻은 쪽·그림이므로 더한다. OCR 자리를 기다린 시간은 어느 값에도 넣지 않는다.
  - `retries`는 추론 옵션을 줄여 다시 보낸 경우를 포함한 추가 요청 수다. `timeouts`(클라이언트 시간 초과), `rate_limited`(429), `server_errors`(5xx)는 시도별 횟수이고 `thoughts`는 추론 내용이 감지된 응답 수다. 일시 오류 후 성공한 실행에도 남긴다. 문서 자체를 뒤로 미뤄 다시 처리한 내역은 상태 이벤트에 남긴다.
- OCR 답변의 끝에 15~300자 구절이 5회 이상 이어지면 첫 구절만 남기고 경고한다. 끝에서 거꾸로 대조해 긴 공백이나 중간에 같은 행이 반복되는 표를 빠르게 처리한다.
- **도형 연결(2026-12-22, `app/format_readers/shape_links.py`, 모델 없음):** 상자와 화살표로 그린 도식은 `시료 채취 → 적합? / 적합? →(예) 출하 승인`처럼 연결을 한 줄로 덧붙인다. 화살촉이 양쪽이면 `↔`, 없으면 `–`. Office는 보충 추출에 `- [도형 연결 · 슬라이드 2 도형] …`(슬라이드·시트마다 한 줄, `locations`에 `page` 또는 시트·칸), PDF(`pdf-text`)는 쪽 끝에 `> [도형 연결] …`(`app/pdf_links.py`)이다. 연결선이 붙은 도형이 파일에 적혀 있으면 그대로 쓴다. 적혀 있지 않으면 화살촉이 있고 선 끝이 도형 테두리에서 0.15인치(블록 화살표는 0.35인치) 안일 때만 잇는다. 글 없는 아이콘·그림은 겹치거나 바로 아래 있는 글상자를, 큰 상자는 맨 위 제목 띠를 이름으로 쓴다. 이름을 모르거나 어느 도형인지 정할 수 없으면 적지 않는다. 이 줄은 본문에 있는 글을 다시 적은 것이라 자동 대조에서 뺀다. 구형 PPT·XLS·DOC, Word에서 캔버스나 그룹으로 묶지 않은 도형, Docling PDF 모델 경로와 `pdf_tables=lines`에서는 나오지 않는다.
- **EMF·WMF 그림(2026-12-22, `app/format_readers/metafile.py`):** 그림 파일의 글자 그리기 명령을 읽어 보충 추출에 `도형 그림 글자`로 넣는다. 사진을 감싼 메타파일은 그 사진을 OCR 모델로 보낸다. 글자가 선으로 바뀌어 읽을 것이 없으면 `metafiles_not_read`(경고 `img-skip`)로 센다. 수식 개체의 미리보기는 넣지 않는다.
- **저장하는 글의 표시(2026-12-23, `app/adapters/docling_markdown.py`):** 서식 조각마다 붙던 표시를 같은 서식이 이어지는 글에 한 번만 붙인다(`**2****nd**` → `**2nd**`). CommonMark에서 서식으로 읽히지 않는 자리의 표시와 표 머리글 전체의 굵게는 뺀다. 취소선은 `~~글~~`로 늘 남긴다. 표는 칸 앞뒤 공백 하나와 `| --- |`만 적고(열 너비를 맞춘 공백 없음) 칸 속 `|`는 `\|`다. 링크는 `[글](주소)`이고 글이 주소와 같거나 문서 안 책갈피면 글만 적는다. 각주로 단 위첨자 글자는 `98.5ᵃ`, `nd`·`th`·`®`·`™`는 평문이다. 보충 추출의 머리말·꼬리말은 `[머리말]`·`[꼬리말]`·`[각주 1]`로 적고 쪽 번호와 되풀이를 뺀다. 텍스트 메일의 인용 줄은 `> `로 둔다. 대조는 표시를 뺀 글로 하므로 예전 결과에 새 의심점이 생기지 않는다.
- **결과 보강(2026-11-25, Docling 결과에 콘솔이 더하는 줄):** 기존 줄의 글자는 바꾸지 않고 줄을 끼우며, `locations`의 줄 번호를 함께 민다(`app/adapters/markdown_edit.py`).
  - XLSX·XLSM: 시트마다 첫 내용 앞에 `## 시트: <이름>`(숨긴 시트는 Docling이 내용을 내지 않아 제목도 없다).
  - PPTX: `locations`에 `page` = 슬라이드 번호. 발표자 메모는 그 슬라이드 내용 끝에 `> 발표자 메모(슬라이드 N): …`(여러 줄은 `> …`)로 붙이고 `page` 위치를 단다. 경고 `발표자 메모 N개를 … 붙였습니다(파서 결과에는 없던 글자).`
  - 모든 Docling 형식: 글·목록 줄 바로 뒤의 표 앞에 빈 줄. 표 맨 위의 전체 너비 병합 행(제목·안내, 숫자·기호만 있는 행 제외)은 표 위 문단으로 옮기고 남은 첫 행을 머리글로 삼는다. 옮기는 행은 Docling 표에서 실제로 전체 너비를 덮는 병합 칸이 있고 그 글이 행의 모든 칸과 같을 때뿐이다(2026-12-08: 병합이 없는데 값이 우연히 같은 행 `Status | Status`·`PASS | PASS`는 표 행으로 둔다, `table_spans.leading_titles`). 시트에서는 병합하지 않고 첫 칸에만 적은 제목·안내 행도 다음에 여러 칸이 찬 머리글 행이 오면 옮긴다(2026-12-23). 경고 `표 맨 위의 제목·안내 행 N개를 표 위 문단으로 옮겼습니다…` 병합 칸(2026-11-30, `adapters/table_spans.py`, HTM·MHT 경로도 같음): Markdown 표는 병합을 못 나타내 Docling은 범위의 칸마다 같은 값을 쓴다. **가로 병합은 값을 맨 왼쪽 칸에만 남기고 나머지 칸은 비운다**(같은 행에 같은 값이 두 번 생겨 다른 값처럼 보이고 숫자가 두 번 세어지던 것). **세로 병합은 행마다 반복해 둔다**(각 행이 어느 구간인지 남도록, 가로·세로 병합이면 맨 왼쪽 열만 행마다). 표 맨 위의 전체 너비 행은 위 제목 옮기기 대상이라 나누지 않는다. 표 중간의 전체 너비 행(예: '■ 2구간')은 한 번만 남는다. 원문 위치(`row`·`column`·`columns`)는 바뀌지 않는다. OCR 모델이 낸 표(OTSL·HTML)도 같은 규칙이다(`ocr_model.grid_markdown`).
  - 화면에 보이는 대로 읽기(2026-12-04): XLSX 체크박스 위치는 실제 열 너비·행 높이로 잰다(`app/xlsx_layout.py`). 칸 안 체크박스(Microsoft 365, 값 TRUE/FALSE)는 `☑`·`☐`. 셀 위 글상자·도형 글은 도형 왼쪽 위 칸에 넣고(표 밖이면 그 행 자리에 `글상자 B8: …` 줄, 2026-12-23 전에는 시트 끝, 호환 묶음 `mc:AlternateContent` 안 도형 포함), 경고 `셀 위 글상자·도형 N개의 글을 …`. 셀 위 그림(2026-12-09)은 그림이 놓인 칸(병합이면 범위 첫 칸)에 `[그림 A1]`(그림 왼쪽 위 칸 주소)을 남기고, 한 칸에 놓인 글상자·그림은 위→아래, 왼쪽→오른쪽 순서로 잇는다(표 밖이면 시트 끝에 `[그림 E3]` 줄). 경고 `셀 위 그림 N개는 그림이 놓인 칸 …`. 그림 OCR을 적용하면 같은 시트 줄의 그 자리를 `[그림 OCR] 읽은 글`로 바꾸고(표 행이면 `|`를 `\|`로) 보충 추출에 다시 넣지 않는다(`fidelity.report.place_picture_text`). 자리를 찾지 못한 그림 OCR과 그림 설명은 전처럼 보충 추출. 자동 대조는 그림 자리가 붙은 칸을 원본 값이 들어 있으면 맞다고 보고(`cell_changed`·`cell_added`로 짚지 않음), 그 줄은 `image_ocr`(OCR 적용) 또는 `image_unread`로 사람이 본다. 숫자 표시 형식(앞자리 0, 따옴표 단위, 천 단위, 구역, 백분율, 쉼표 나눔 — 마지막 숫자 자리 뒤·소수점 바로 앞의 쉼표 하나에 1,000으로 나눔 `0.0,,"M"` → `2.5M`(2026-12-08))은 `app/xlsx_format.py`가 Docling 셀 표기보다 먼저 적용한다. 2026-12-11부터 조건·분수·지수·한자/한글 숫자(`[DBNum]`)·날짜·시간·요일도 원본 보기와 같은 해석기(`app/xlsx_numfmt.py`)로 한국어 Excel 화면 표기를 쓴다(`2026-12-11 금요일`·`1 1/4`·`一百二十三`). 지역 형식 기본 서식 14·22번은 한국어 간단한 날짜(`2026-12-11`·`2026-12-11 0:00`), 파일에 정의 없이 번호만 있는 동아시아 기본 서식(27~36·50~58)은 한국어 뜻(31 = `2026년 12월 11일`, 전에는 일련번호 `46367`). 일반 서식 숫자는 칸 폭과 상관없이 유효 숫자 15자리다. 원본 글자는 화면 표기를 먼저, 일련번호·ISO 날짜를 후보로 둔다(예전 결과도 같은 값). 콘솔이 만든 변환기의 처리기(`app/adapters/excel_display.py`)에서만 적용하고 Docling 모듈 함수는 바꾸지 않는다(2026-12-10, 같은 프로세스의 다른 Docling 호출은 Docling 그대로). 원문 보기·원본 글자도 같은 함수다. 기호 글꼴(Symbol·Wingdings·Wingdings 2·3·Webdings)은 셀 서식 글꼴과 글자 단위 글꼴 모두 유니코드로, 표에 없는 코드는 `[기호]`. 숨긴 행·열은 `xlsx_hidden`에 따라(빼면 경고 `숨긴 행·열을 결과에서 뺐습니다(…)`, 넣으면 `숨긴 행·열이 결과에 들어 있습니다(…)`), `evidence: {kind: "xlsx", hidden, hidden_sheets, hidden_dropped_cells}`. 자동 대조는 실행의 `evidence.hidden`으로 원본을 읽는다(이 값이 없는 이전 실행은 `include`). PDF 글자 층 파서는 양식 위젯 값을 쪽 끝 `[양식 입력값]`에 넣고, 가린 글자·CropBox 밖 글자는 빼고 `evidence.removed: {쪽: {covered?, outside?}}`와 경고에 남긴다. 가린 글자는 **글자 객체** 단위다(2026-12-08): 불투명 도형·그림보다 먼저 그린 글자 객체만 빼고, 덮개 뒤에 같은 자리에 쓴 새 값(`OLD: 71`을 흰 상자로 덮고 쓴 `NEW: 17`)은 남긴다. 원본 글자·원본 찾기도 같은 함수다. PDF 모델 경로(Docling)도 같은 가린 글자 객체의 글을 같은 쪽에서 상자가 겹치는 글 항목·표 칸에서 한 번 빼고 같은 경고·`evidence.removed`를 남긴다. PPTX 가린 도형(2026-12-08): 도형 위치 상자가 같은 Docling 항목만 지운다(같은 글의 보이는 도형은 남음, 위치로 못 찾으면 그 글이 슬라이드에 하나뿐일 때만). 그림은 겹친 부분의 불투명한 화소(알파 250 이상)가 80% 이상일 때만 덮개이고, 그림 전체 투명도(`alphaModFix`)를 준 그림은 덮개가 아니다. 그림 설명을 켜면 `> [그림 설명 · 모델 생성] …`(Office는 보충 추출의 `[그림 설명 · 모델 생성 · 위치]`), 숫자 대조에서 뺀다. EML: 본문 HTML이 `cid:`로 참조한 그림은 파일명이 있어도 '본문 그림'(연결 칸에 `· 이름 …`), 참조하지 않은 그림은 `· 본문에서 참조 안 함`. octet-stream 등으로 붙은 메일(.eml 이름 또는 메일 헤더로 시작)은 첨부 메일로 펼치고, 깊이 한도(3단계)에 걸린 첨부 메일은 그 위치와 제목을 본문에 남긴다.
  - 큰 PPTX 그림(`adapters/docling.py`, `fidelity/probe.py`, `fidelity/pictures.py`)은 Docling이 그림의 자리와 위치만 남기고, 별도 원문 점검에서 원본의 표시 영역을 OCR로 읽는다. PPTX 내부 래스터 그림에는 개별 32MiB 제한을 적용하지 않는다. 문서 누적 그림 점검 범위(256MiB·512회), SVG 자체 제한과 압축 안전 검사는 유지한다. 같은 원본 참조·같은 자르기 영역은 다시 풀지 않고 위치별로 결과를 기록한다. 처리 중인 그림 읽기·설명 요청은 OCR 연결의 동시 호출 수만큼만 대기열에 둔다. 원본을 읽을 수 없거나 점검 범위를 넘은 그림은 경고를 남긴다. OCR이 없고 추출 글자가 전혀 없으면 `no_text`로 끝난다. 원본 보기의 미디어 제공 범위는 별개다.
  - PPTX(2026-12-04, `app/pptx_layers.py`): 슬라이드 번호는 `presentation.xml`의 발표 순서(구조 분석의 링크 위치 포함). 뒤에 그린 불투명 도형·그림이 글자 상자의 80% 이상을 덮은 도형은 결과에서 빼고 경고 `뒤에 그린 도형·그림에 가려 화면에 보이지 않는 글자를 결과에서 뺐습니다: …`, `evidence: {kind: "pptx", covered: [{slide, text}]}`. 숨긴 슬라이드는 본문과 발표자 메모를 함께 뺀다(경고). 원본 글자(`source-text`)는 같은 도형을 빼고, 차트 캐시를 '계열 이름' 한 줄과 점마다 '범주 값' 줄로 넣는다. 그림 OCR은 `a:srcRect`로 자른 영역만 받는다(DOCX·XLSX·PPTX). Docling 슬라이드 한도 2,000장(넘으면 `limit_exceeded`).
  - XLSX·XLSM 체크박스·옵션 단추(2026-11-30, `app/xlsx_controls.py`): 셀 위에 떠 있는 양식 컨트롤은 셀만 읽는 Docling에서 통째로 빠졌다. VML 도형의 이름표·위치·상태를 읽어 놓인 칸(병합 범위면 범위의 첫 칸)의 글자 끝에 `☑ Yes ☐ No`처럼 붙인다(☑ 선택·☐ 선택 안 함·▣ 혼합, 옵션 단추 ◉·○; 한 칸에 여럿이면 위→아래, 왼쪽→오른쪽). 선택한 것만이 아니라 선택지 전체를 남긴다: 선택 없음과 빠짐을 구분하고, 여러 개를 고를 수 있는 묶음과 타이핑한 'Yes'를 구분하기 위해서다. 어느 표에도 들지 않은 칸이면 그 행 자리(2026-12-23 전에는 시트 내용 끝)에 `체크박스 F9: ☑ 확인` 줄(위치 `sheet`·`row`·`column`·`columns: 1`). 경고 `체크박스·옵션 단추 N개의 선택 상태를 칸 글자로 넣었습니다(…). 파서 결과에는 없던 글자입니다.` ActiveX 컨트롤(상태가 이진 파일)과 VML 도형 없는 컨트롤은 읽지 않고 `읽지 못한 체크박스·옵션 단추 N개(ActiveX 등): 선택 상태는 원본에서 확인하세요.` 원본 글자(`source-text`)도 같은 글자를 그 칸에 붙여, 자동 대조가 이 글자를 원본에 있는 것으로 본다. 원문 대조의 원본 보기(`source-preview`)는 칸 값에 붙이지 않고 컨트롤을 원래 자리에 그린다(2026-12-09, `drawings`의 `control`).
  - 취소선(2026-12-23): 취소선을 그은 글은 Word처럼 XLSX·XLSM 칸(칸 전체·글자 일부, `app/xlsx_strikes.py`)과 PPTX 글, PDF 글자 층(`pdf-text`: 글자 가운데를 지나는 선, 밑줄·표 선 제외)에서도 `~~글~~`로 적고 경고 `취소선을 그은 글 N곳을 …`을 붙인다. 자동 대조는 `~~`를 꾸밈으로 보고 뺀다.
  - 시트 제목(2026-12-23): 여러 행에 걸쳐 병합한 제목도 표 위 문단 한 번으로 적고, 칸이 하나뿐인 표는 문단으로 적는다.
- `fidelity`(2026-11-19 추가)는 DOCX·XLSX·XLSM·PPTX 성공 결과의 원문 충실도 보고서다. 다른 형식이나 이전 결과는 `null`이다. 아래 '원문 충실도 보고서'를 본다.
- `parser`, `parser_version`은 이 **성공 결과를 만든 파서와 버전**이다. 현재/최신 시도의 파서값인 `LiveDocument.parser`와 별도로 취급한다.
- `is_stale: false`는 문서의 현재 상태가 `completed`임을 뜻한다. `true`는 현재 상태가 완료가 아닌데도 **과거 성공 결과**가 있어서 반환했다는 뜻이다. 예를 들어 재처리 대기·실행 중이나 재처리 실패 후 이전 결과를 보여준다. `is_stale`은 결과 품질 평가나 원천 최신성 검증이 아니다.
- OCR 모델의 답이 출력 한도에서 끊기면(`finish_reason=length`) `OCR 모델의 답이 출력 한도에서 끊겨 …: PDF 쪽 N`(프레임·그림 위치) 경고를 남긴다. 끊긴 데다 글자가 하나도 없으면 빈 그림(`no_text`)이 아니라 `parse_failed`다. 범용 비전 모델로 읽은 결과에는 그 사실을 경고로 남긴다. 게이트웨이가 설정한 ID와 다른 모델 이름으로 답하면 PDF 경고와 이미지 결과의 `parser_version`에 `설정 ID → 응답 모델`로 남긴다.
- `warning_codes`(2026-12-10)는 `warnings`와 같은 순서의 안정 코드다(`ocr-off`, `empty-pg`, `attach-list` 등, 표는 [작업 도구 안내](AGENT_TOOLS.md)의 경고 코드). 경고를 내는 곳이 문구와 함께 정하므로(`app/notices.py`) 문구를 고쳐도 같다. 실행 상세(`…/runs/{run_id}`)에도 있다. 코드를 저장하기 전 실행은 `null`이고, 작업 도구는 그때만 문장 앞부분으로 코드를 정한다.
- `warnings`는 결과 관련 문자열 배열이다. OCR 없이 처리한 PDF는 미적용 경고를 유지한다. 본문·표가 추출되지 않은 PDF 페이지 번호를 별도로 기록한다. `ocr_enabled`는 PDF 변환 설정, 이미지·Office 그림은 OCR 적용 여부다.
- Word 글 흐름(2026-12-22, `app/format_readers/word_flow.py`): 파서 사본, 원본 글자, 충실도 점검, 원본 보기가 같은 함수로 편 XML을 읽는다. Docling은 서식 없는 한 문단 칸을 python-docx의 `cell.text`로만 읽어 감싼 글을 버리고, 표는 바로 아래 행만 읽는다.
  - 푸는 것: 변경 추적(글·문단 기호·행·칸, `docx_changes`를 따름), 콘텐츠 컨트롤·스마트 태그·사용자 XML·글 방향·단순 필드로 감싼 글·행·칸. 시작 칸이 없는 세로 병합은 그 칸을 시작으로 읽는다.
  - 글자로 넣는 것: 옛 양식 체크박스 `☒`·`☐`와 목록에서 고른 값, EQ 필드(`③`, `²⁻₄`, `1/2`), 윗주 `mAb(항체)`, 대체 표기 기호, 첨자만 쓰는 수식(`SO₄²⁻`). 표 칸의 자동 번호는 파서가 번호를 넣는다(`adapters/word_numbering.py`).
  - 첨자로 보는 것: 문자·문단 스타일의 첨자, 올리지 않은 글자에 붙어 있고 더 작거나 3pt 이상 옮긴 숫자·부호. 첨자 자리의 줄표는 음의 부호, 숫자와 `C`·`F` 사이 위첨자 `o`·`0`은 `°`다.
  - 읽지 못해 경고하는 것: `part-skip`(altChunk·하위 문서), `formula-obj`(수식·구조식 개체), `field-skip`(풀지 못한 EQ). 분수·근호 수식은 LaTeX로 두고 `equation`으로 알린다.
- DOCX·XLSX·XLSM·PPTX 결과의 `warnings`에는 원문 대조 경고가 붙는다: 특수기호 손실(`특수기호 N건이 결과에서 빠짐(원문 M건): ≥×2…`), 바꿀 수 없는 첨자·기호 글꼴, 흰색에 가까운 글자 포함, 숨김 글자 포함, 병합 셀 값 반복 가능, 보충 추출, OCR 없이 읽지 않은 래스터 그림 수, 글자를 꺼내지 못한 EMF·WMF 그림 수. 사본 보정이나 점검이 실패하면 그 사실도 경고로 남는다.
- 매크로(VBA 프로젝트 `vbaProject.bin`)가 든 통합문서 결과(2026-11-25, XLSM과 이름만 `.xlsx`로 바꾼 매크로 통합문서. 2026-11-28부터 DOCM·DOCX도 같고 끝 문장만 `본문은 파일에 마지막으로 저장된 내용입니다.`)의 `warnings`: 코드가 든 모듈이 있으면 `매크로 포함: VBA 모듈 N개(코드 M줄)는 실행하지 않았고 결과 본문에 넣지 않았습니다. 셀 값은 파일에 마지막으로 저장된 값입니다.`로 시작하는 한 줄. 열거나 닫을 때 자동 실행되는 프로시저(`Auto_Open`, `Workbook_Open`, `Document_Open` 등 이름 기준)가 있으면 같은 줄에 이름을 덧붙인다. 소스가 없는 모듈(실행 코드만 남았거나 손상)은 따로 한 줄, 프로젝트를 읽지 못하면 `매크로(VBA) 프로젝트가 있지만 읽지 못했습니다…` 한 줄. 빈 시트·통합문서 모듈만 있으면 경고가 없다. 매크로 코드는 `markdown`에 넣지 않는다.
- `run_id`(2026-11-27)는 이 결과를 만든 성공 실행이다(청크·검수 요청이 같은 실행을 가리키게 한다). `locations`도 함께 준다. 결과 생성 시각, 결과 원본 버전, 페이지별 품질이나 이전 결과 목록은 없다(실행 목록·실행별 조회는 `runs`). 여러 번 성공했을 때 이 경로는 마지막 성공 결과만 가리킨다.

### 원문 충실도 보고서 (`fidelity`)

`ParseResult.fidelity`와 `StoredParseRun.fidelity`(실행별, `parse_runs.fidelity`에 저장)의 형태다. 파서와 무관하게 **원본 OOXML을 직접 읽은 인벤토리**와 최종 Markdown을 대조한다.

```json
{
  "version": 1,
  "symbols": {"expected": 215, "found": 215, "lost": {}, "normalized": {}, "top": {"℃": 15, "±": 15}},
  "prepared": {"symbol_font_converted": 2, "symbol_font_unmapped": 0, "scripts_converted": 3, "scripts_kept": 0, "parts_changed": ["word/document.xml"]},
  "findings": [{"code": "merged_cells", "severity": "warning", "count": 2, "message": "병합 셀 2개: …", "examples": []}],
  "supplemented": 1,
  "notes": []
}
```

| 항목 | 뜻 |
|---|---|
| `symbols.expected` | 원문에서 보이는 글자의 특수기호 수(ASCII·한글·한자·공백 제외). 기호 글꼴 문자는 유니코드로, 서식 위·아래첨자는 바꿀 수 있으면 유니코드 첨자(`m²`)로 센다. 숨김 서식 글자·SVG 글자는 넣지 않는다 |
| `symbols.lost` / `normalized` | 결과에서 모자란 기호 수. `℃→°C`처럼 기호가 남는 호환 변환은 `normalized`, `²→2`처럼 ASCII로 내려앉으면 `lost` |
| `prepared` | 파서에 넣기 전 사본에서 바꾼 수. 보정을 끄거나 실패하면 `null` |
| `findings[].code` | `symbol_lost`, `symbol_normalized`, `symbol_font_converted`, `symbol_font_unmapped`, `script_converted`, `script_flattened`, `script_unconvertible`, `low_contrast_text`, `hidden_text`, `hidden_text_included`, `hidden_sheets`, `merged_cells`, `supplemented`, `images_not_read`, `metafiles_not_read`. `severity: warning`이면 `warnings`에도 문구가 들어간다 |

한계: 스타일·테마에서 상속한 글자색은 보지 않는다(직접 서식만), Word 본문에서 참조한 머리말·꼬리말은 점검하며 각주는 제외한다, PPTX는 배경색을 몰라 저대비를 판정하지 않는다, 병합 셀 값의 반복은 결과 표에서 지우지 않고 보고만 한다, 그림 속 글자는 OCR 없이는 알 수 없다.

### `DocumentHistory`

```json
{
  "id": "0123456789abcdef0123456789abcdef",
  "history": [
    {"created_at": "2026-11-12T05:00:00+00:00", "status": "uploaded", "message": "파일을 로컬에 저장했습니다. 아직 처리하지 않았습니다."},
    {"created_at": "2026-11-12T05:01:00+00:00", "status": "processing", "message": "로컬 처리 요청을 접수했습니다."},
    {"created_at": "2026-11-12T05:01:01+00:00", "status": "completed", "message": "파싱을 완료했습니다."}
  ]
}
```

`history`는 이벤트 삽입 순서다. 대기열 포화·워커 불가로 **접수되지 않은 요청**도 그때의 문서 `status`와 사유 메시지로 기록될 수 있다. 이력 문자열은 설명용이며 버전이 고정된 이벤트 코드가 아니다. 이력만으로 각 실행의 결과·시작/종료·원문 버전이 완전하게 재현되는 감사 추적을 보장하지 않는다.

### 구조 분석 결과 (`root` 노드)

| 필드 | 뜻 |
|---|---|
| `name`, `ext`, `size`, `location` | 표시 이름, 이름의 확장자, 바이트 수, 상위 문서 안 위치(압축 경로·`첨부: 이름`·내장 경로) |
| `kind` | `file`(원본) · `archive-entry` · `attachment` · `embedded` |
| `detected` | 파일 앞부분으로 판별한 실제 형식(`docx`, `xlsx`, `pptx`, `doc`, `xls`, `ppt`, `msg`, `mime`, `pdf`, `zip`, `hwp`, `hwpx`, `html`, `text`, `xml`, `image`, `encrypted-ooxml`, `ole`, `unknown`) |
| `flags` | `encrypted`, `drm-suspect`(Office·PDF 확장자인데 형식을 알 수 없음), `format-mismatch`, `macro`, `macro-autorun`(열거나 닫을 때 자동 실행되는 프로시저), `has-images`, `image-only`, `duplicate`(같은 내용이 이미 나옴), `unreadable`, `truncated`(한도 초과), `too-large` |
| `links[]` | `{kind, target, location, evidence}`. `kind`: `hyperlink`, `url`, `unc-path`, `file-path`, `doc-number`(후보), `external-workbook`, `field-link`, `linked-object`, `template`, `linked-image`, `subdocument`, `pdf-remote`, `external`. `location`은 `시트!셀`, `본문 문단 N`, `슬라이드 N`, `N행`, `매크로 <모듈> N행` 등 |
| `children[]`, `stats`, `hash`, `duplicate_of` | 하위 문서, 이미지·페이지·시트 수 등, 내용 해시 앞 16자, 중복일 때 처음 나온 위치. 매크로가 있는 Office 문서의 `stats.macro`는 `{modules, code_modules, code_lines, auto_run[], stripped_modules, items[{name, kind: standard\|document, code_lines, auto_run?}]}`(모듈 50개까지), 읽지 못하면 `stats.macro_error` |

한도(기본): 깊이 8, 노드 1,500, 메모리로 여는 하위 문서 합계 300MB·개당 100MB, 링크 3,000. 하위 문서는 메모리에서만 열고 디스크에 풀지 않는다. 문서번호 후보 정규식은 `DOCOPS_DOCNUMBER_PATTERN`으로 바꿀 수 있다. 구조 분석은 구형 DOC·XLS·PPT 본문의 형식을 해석하지 않고 UTF-16·CP949로 훑어 후보만 찾는다(`stats.crude_text`). PDF 본문 텍스트 안의 문서번호는 아직 찾지 않는다(링크 주석·실행 동작·첨부만). 매크로 코드는 [MS-OVBA] 압축을 풀어 읽기만 하고 실행하지 않는다. 경로·URL·문서번호 후보를 찾을 때 `Attribute VB_` 줄은 건너뛴다. 소스를 지우고 실행 코드(p-code)만 남긴 모듈은 내용을 보지 못한다(`stripped_modules`).

## 4. 결과가 없을 때와 오류 계약

일반 오류는 FastAPI `{"detail": "..."}` 형태다. 값은 사용자에게 보여 줄 수 있는 설명이며 향후 문구가 바뀔 수 있다. `422` 같은 FastAPI 검증 오류의 `detail`은 배열일 수 있다.

**결과 조회의 `409`는 한 가지 뜻이 아니다.** 현재 `frontend/src/api/live.ts`의 `getLiveResult`는 상세가 정확히 `"완료된 파싱 결과가 없습니다."`일 때만 `null`로 바꾸고, 나머지 `409`는 오류로 노출한다. 따라서 백엔드 문구만 바꾸면 정상적인 빈 상태가 프론트 오류로 바뀔 수 있다.

| `GET .../{id}/result`의 `409 detail` | 의미 |
|---|---|
| `완료된 파싱 결과가 없습니다.` | 연결된 성공 결과가 아직 없음. 업로드 직후, 최초 처리 중, 성공 이력이 없는 실패/미지원에서 발생 가능 |
| `저장된 결과를 확인할 수 없습니다.` | 결과 파일명/포인터 검증 실패 |
| `저장된 결과 정보를 확인할 수 없습니다.` | 성공 결과 파서 또는 버전 메타데이터가 없음 |
| `저장된 결과 파일을 찾을 수 없습니다.` | 결과 파일 읽기 실패 |

이 구분은 현재 **표시 문구에 결합된 임시 계약**이다. 다른 언어·클라이언트를 추가하거나 API를 운영용으로 다듬을 때는 안정적인 오류 코드와 별도 사용자 문구를 도입하고 프론트와 테스트를 함께 변경한다. 재처리 요청의 `409`는 `이미 처리 중인 문서입니다.`이며 결과 조회의 `409`와 의미가 다르다.

### 4-1. 처리 실패 사유 코드 (`LiveDocument.error_code`)

2026-11-19부터 처리 실패·미지원에 안정 코드를 남긴다. 결과 조회 `409`의 구분(위 표)은 아직 문구 기반이다.

| 코드 | 상태 | 뜻 |
|---|---|---|
| `drm_protected` | `failed` | 등록한 DRM 머리말(`DOCOPS_DRM_SIGNATURES`)과 일치하거나 Microsoft 권한 관리(IRM)로 보호됨. 파서를 호출하지 않는다 |
| `drm_suspected` | `failed` | Office·PDF·텍스트 확장자인데 문서 서명이 없고 본문 엔트로피가 7.5 bits/byte 이상(암호문처럼 보임). DRM 래핑으로 의심 |
| `encrypted` | `failed` | 암호가 걸린 Office 문서(CFB `EncryptionInfo`+`EncryptedPackage`, IRM 아님) |
| `format_mismatch` | `failed` | 확장자와 내용 서명이 다름. 예: `.xlsx`인데 DOCX·구형 XLS(OLE)·일반 ZIP·텍스트 |
| `format_unrecognized` | `failed` | 알려진 서명이 없거나 ZIP 목차를 읽을 수 없음 |
| `unsupported_format` | `unsupported` | 처리 경로가 없는 확장자 |
| `parser_unavailable`, `no_text`, `limit_exceeded`, `unsafe_archive`, `encoding_unknown`, `parse_failed` | `failed` | Docling·모델 미설치, 추출 글자 없음, 크기·행·압축 한도, 위험한 내부 경로, 인코딩 판별 실패, 그 밖의 파서 오류 |
| `interrupted`, `queue_full`, `internal_error` | `failed` | 대기열에 없는 처리 중 상태를 서버 시작 때 정리, 대기열 포화(2026-12-15 전의 기록), 예상하지 못한 오류 |
| `worker_crashed` | `failed` | 처리 중에 파서 프로세스나 서버가 두 번 종료됨(메모리 부족·손상). 나머지 문서는 계속 처리 |
| `parse_stalled` | `failed` | `DOCOPS_PARSE_STALL_MINUTES`(기본 60분) 동안 진행이 없어 파서 프로세스를 끝냄 |

DRM 판별은 **판별만** 한다. 복호화·우회는 하지 않으며 해제본은 DRM 제품의 공식 경로로 받는다. 제품 서명은 공개 자료로 확정할 수 없어 내장하지 않는다(NASCA 포함). 실제 파일의 머리말을 구조 분석(`stats.header`)으로 확인한 뒤 `.env`에 `DOCOPS_DRM_SIGNATURES=제품=ascii:문자열; 제품2=hex:0A0B0C`처럼 등록한다. `hex:`는 파일 맨 앞부터, `ascii:`는 앞 4 KiB 안 어디서든 일치하면 된다. 형식이 틀리면 서버 시작이 실패한다. 등록한 서명은 구조 분석에도 쓰여 `drm-suspect` 플래그와 `stats.drm_vendor`로 표시된다.

## 5. 상태와 처리 생명주기

```mermaid
stateDiagram-v2
    [*] --> uploaded: POST 파일 저장 201
    uploaded --> processing: POST process 202
    completed --> processing: 재처리 요청 202
    failed --> processing: 재처리 요청 202
    unsupported --> processing: 재처리 요청 202
    processing --> completed: 파싱 및 결과 기록 성공
    processing --> failed: 파서 오류 / 서버 중단 복구
    processing --> unsupported: 경로 없는 확장자
    processing --> processing: 실행 중 또는 대기 중
```

1. 업로드는 ID별 원본을 저장하고 SQLite에 `uploaded` 이벤트를 남긴다. 미지원 확장자여도 업로드는 가능하며, 실제 처리 요청 뒤 `unsupported`가 될 수 있다.
2. 처리 접수 시 중복 여부 확인과 `processing` 상태·run ID 기록을 거쳐 작업을 SQLite 대기열(`parse_jobs`, 접수 때 정한 실행 조건 포함)에 넣는다. 현재 상태 종류에는 별도 `queued`가 없다.
3. 작업자는 파서를 부르기 전에 내용 서명으로 형식을 확인한다(§4-1). DOCX·XLSX·PPTX는 압축 안전 검사 후 `runtime/work/docops-prep-*/`에 **사본**을 만들어 기호 글꼴(Word `w:sym` 등. Word 실행은 글자마다 글꼴 칸(0x00–0x7F ascii, 0x80–0xFF hAnsi, 사설 영역 hAnsi·eastAsia 힌트면 eastAsia)과 스타일 상속(직접 서식 → 문자 스타일 → 문단 스타일·기본 문단 스타일 → 문서 기본값, 같은 칸의 테마 글꼴 속성이 이름보다 앞섬)으로 글꼴을 정하고 번호 매기기 수준 글 `lvlText`도 바꾼다, 2026-12-08. 직접 서식·문자 스타일·기본이 아닌 문단 스타일 어디에도 글꼴이 없는 글자(표 스타일처럼 따라가지 않는 상속, Word 표 칸의 글머리 기호)의 사설 영역 기호 코드(U+F000–F0FF)는 문서가 쓰는 기호 글꼴(스타일 → 글꼴 표·번호 매기기)로 바꾸고, 그 글꼴들의 모양이 갈리면 그중 글머리·화살표·확인 표시인 글자 하나(`textnorm.MARKER_GLYPHS`, Symbol λ 대신 Wingdings ●), 그래도 갈리면 `[기호]`, 2026-12-09. Word SYMBOL 필드(`SYMBOL 224 \f "Wingdings"`)는 필드 코드의 글꼴·번호로 결과 글자를 바꾸고, 결과 없는 단순 필드에는 기호를 넣고, 단순 필드는 감싼 태그를 푼다(Docling은 표 칸 안 단순 필드의 결과를 읽지 않는다). 닫히지 않은 기호 필드는 문단 끝에서 끊는다)·바꿀 수 있는 위·아래첨자를 유니코드로 바꾸고, Word 변경 추적의 '이동'을 최종본처럼 받아들인 뒤(2026-12-08: 옛 자리 `w:moveFrom`은 지우고 새 자리 `w:moveTo`는 태그만 풂, 통계 `moves_accepted`. Docling은 `w:moveTo` 안 글을 읽지 않아 옮겨 온 문장이 빠졌다), 그 사본을 파싱한다. 사본은 처리 직후 지우고 원본은 바꾸지 않는다. 사본 파싱이 실패하면 원본으로 한 번 더 파싱하고 경고를 남긴다. DOCX·DOCM은 Docling Word 처리기를 상속한 처리기(`app/adapters/word_numbering.py`, 2026-12-08)로 읽는다: 한글 번호 형식(ganada·chosung·koreanCounting·koreanDigital·koreanDigital2·koreanLegal)이 있는 번호 수준과 `lvlText`에 점·공백 밖의 글자가 붙은 수준(`%1)`·`(%1)`·`제%1장`)은 `lvlText`대로 번호를 만들어 `- 가. 항목`·`- 1) 항목`·`## 제1장 총칙`으로 내고(번호 제목은 번호 목록·수준별로 셈), 나머지 번호는 Docling 처리 그대로다(`1.`, 하위 수준 `1.1.`, 번호 제목 `1 개요`). 글머리 기호는 모양 없이 `- `다. `DOCOPS_OOXML_PREPARE=0`이면 사본 보정을 끈다(대조 보고는 유지). 파싱 뒤 원본을 직접 읽어 대조·보충하고(`fidelity`), 처리 시간 `duration_ms`에는 이 단계까지 포함한다.
4. 작업자는 여럿이고(2026-12-22) 대기열에는 건수 제한이 없다(2026-12-15). 수는 `DOCOPS_PARSE_WORKERS`이고 비우면 코어 절반과 메모리(4GiB를 남기고 하나에 1.5GiB, PDF 모델이 있으면 4GiB)로 정하며 최대 4다. OCR 답을 기다리는 동안은 코어를 쓰지 않으므로, OCR 모델의 동시 호출 수가 더 크면 그 수에 맞춰 메모리 안에서 최대 8까지 늘린다(설정을 바꾸면 바로 따른다). 5분 동안 할 일이 없으면 파서 프로세스를 하나만 남긴다. 작업자는 대기열에서 한 트랜잭션으로 한 건씩 가져가 같은 문서를 둘이 처리하지 않는다. 30MiB가 넘는 파일, 2MiB가 넘는 통합문서, 파서를 한 번 죽인 파일은 그런 것끼리 한 번에 한 건만 돌고 그동안 나머지 작업자는 다른 파일을 이어 간다. 완료 순서는 접수 순서와 다를 수 있다. 같은 문서의 중복 처리 요청은 `409`다. 목록 조회가 대기 작업 수만큼 워커 스레드를 점유하는 방식은 아니다.
5. 결과는 임시 파일에 쓴 뒤 파일명을 바꾸고, 같은 문서·run ID가 아직 `processing`인 경우 SQLite에 성공 결과를 연결한다. 실패한 재처리는 마지막 성공 결과의 포인터·파서/버전·경고를 보존한다. 정상 성공한 재처리는 그 연결을 새 결과로 바꾼다.
6. 대기열은 재시작 뒤에도 남는다(2026-12-16). 정상 종료는 대기 작업을 그대로 두고, 하던 작업은 잠깐 기다린 뒤 대기로 돌린다. 다음 시작에서 이어서 처리한다. 처리 중에 서버가 죽은 작업은 한 번 더 하고, 두 번 죽이면 `failed`·`worker_crashed`로 남기고 넘어간다. 대기열에 없는 `processing`(직접 `begin`한 실행, 이전 버전의 기록)은 `failed`·`interrupted`로 정리한다.
7. 파싱과 그 뒤 자동 대조는 **파서 프로세스**에서 한다(`app/parse_worker.py`, `DOCOPS_PARSE_ISOLATE` 기본 켬). 그 프로세스가 죽으면 새로 띄우고 그 문서는 뒤에서 한 번 더 한다(다시 죽으면 `worker_crashed`). `DOCOPS_PARSE_STALL_MINUTES`(기본 60, 0이면 없음) 동안 진행이 없으면 끝내고 `parse_stalled`. OCR 호출이 오가거나 OCR 자리를 기다리면 진행으로 본다. 작업자마다 프로세스가 하나이고 300건마다 새 프로세스로 바꾼다. 파서 프로세스는 우선순위를 낮춰 화면과 다른 프로그램을 먼저 돌린다.
   - **OCR 자리:** 파서 프로세스들이 `runtime/work/ocr-slot-N.lock`을 나눠 잡아, 게이트웨이로 나가는 요청의 합계가 연결의 동시 호출 수를 넘지 않는다. 프로세스가 죽으면 OS가 잠금을 푼다.
   - **그림 하나의 실패:** 요청이 끝내 실패하면 작은 확인 그림을 한 번 보낸다(그 사이 다른 요청이 답을 받았으면 보내지 않는다). 답하면 그 그림만 건너뛰고 경고 `ocr-fail`에 쪽을 남긴다. 답하지 않으면 남은 그림을 묻지 않고 문서를 실패로 둔다. 이미지 파일처럼 읽을 것이 그 그림뿐이면 실패다. 묶음 작업이 미뤄 다시 하는 횟수는 게이트웨이 장애면 전과 같고, 그림만의 실패면 한 번이다. 시간 초과(408·504 포함)는 답 길이를 1/4로 줄여 한 번만 더 묻는다.
8. 대기 중인 문서가 있는 동안 Windows의 절전을 막는다(노트북 덮개를 닫는 절전은 막지 못한다). `run`으로 띄운 서버가 비정상 종료하면 실행기가 다시 띄운다(한 시간에 5번까지).
7. 잠금과 SQLite 트랜잭션은 **이 로컬 단일 서버 프로토타입**의 중복·상태 일관성을 위한 것이다. 분산 실행, 영속 큐, 자동 재시도, 정확히 한 번 실행, 백업/복구를 약속하지 않는다.

## 6. 저장과 데이터 무결성의 현재 범위

기본 경로는 프로젝트의 `runtime/`, 재정의는 `DOCOPS_RUNTIME_DIR`이다. 런타임 폴더는 Git 제외 대상이다.

| 저장물 | 현재 위치 / 의미 |
|---|---|
| 원본 파일 | `runtime/uploads/{id}.{소문자 확장자}`. 확장자 없으면 `{id}`. 업로드 중에는 `{id}.part`를 사용 |
| 문서·이벤트 | `runtime/documents.sqlite3`의 `documents`, `document_events` |
| 성공 결과 | `runtime/results/{id}-{run_id}.md`(실행마다 다른 이름). DB의 `latest_success_run_id`가 마지막 성공 실행을 가리키고(2026-12-10, 예전 코드와의 호환으로 `result_file`도 함께 씀), `parse_runs`는 성공 실행마다 메타데이터와 결과 저장 키 `result_key`를 보관 |
| 서버 잠금 | `runtime/server.lock`. 같은 런타임 디렉터리를 쓰는 중복 서버를 막음 |
| OCR 답 (2026-12-22) | `runtime/ocr-readings.sqlite3`. 게이트웨이 주소·모델 ID·지시문·출력 한도·보낸 PNG 바이트가 모두 같은 그림의 원답을 다시 쓴다(`app/ocr_reuse.py`, `DOCOPS_OCR_REUSE`). 출력 한도에서 끊긴 답과 실패는 남기지 않는다. 사람이 화면에서 다시 처리하면 새로 읽어 바꾼다. 게이트웨이가 같은 모델 ID 뒤의 모델을 바꿔도 알 수 없으므로 그때는 끄거나 화면에서 다시 처리한다. `reset`이 지운다 |
| 파싱용 사본 | `runtime/work/docops-prep-*/prepared.{확장자}`. 처리 중에만 존재하고, 비정상 종료로 남은 것은 다음 시작 때 잠금을 얻은 뒤 지운다 |
| 구조 분석·에이전트·청킹 평가 | `runtime/structure/{id}.json`, `runtime/agent/`(호출 기록·묶음·원본 경로 대응), `runtime/retrieval/`(평가 실행·질문·임베딩 캐시) |
| 모델 연결 설정 | `runtime/settings/connections.json`(0600). `reset`이 지우지 않는다. 그 runtime을 쓰는 앱만 읽는다(2026-12-10): 요청은 `app.state.connection_store`로, 파싱 작업의 OCR 세션과 소비자 계약의 조건 지문은 `connection_store.stored_environ(runtime)`으로 읽는다. 한 프로세스에 앱이 둘이어도 서로의 연결이 섞이지 않는다. 앱 없이 부르는 라이브러리(배포 묶음)는 그 runtime에 파일이 없으면 환경변수만 쓴다 |
| 파싱 설정 | `runtime/settings/parsing.json`(2026-12-08, 화면에서 저장한 기본값). `reset`이 지우지 않는다 |
| 저장 청크 | `runtime/documents.sqlite3`의 `chunk_sets`·`chunks`(2026-12-11, §13). 전략은 `runtime/settings/chunking.json`(`reset`이 지우지 않는다) |
| 검색 색인 | 같은 DB의 FTS5 가상 표 `chunk_fts`(행 번호 = `chunks` 행 번호, §14)와 `documents.source_sha256`(원본 파일 SHA-256, 청크를 만들 때 채움). SQLite에 FTS5가 없으면 표를 만들지 않고 전체를 훑는다 |

`documents`에는 현재 상태·선택 파서 외에 마지막 성공 결과용 `latest_success_run_id`, `result_file`, `result_parser`, `result_parser_version`, `result_warnings`와 실패 사유 `error_code`가 있다. `run_id`는 처리 중인 시도이고 끝나면 비운다. `parse_runs`에는 실행별 `fidelity`(JSON)와 `result_key`, 경고 코드 `warning_codes`(JSON, 경고와 같은 순서)가 있다. 기존 DB에 없는 컬럼은 시작 시 추가·보완한다.

**최신 성공 실행 포인터**(2026-12-10): 성공은 실행 소유권을 확인하는 한 트랜잭션에서 `result_file`·실행 이력(`result_key` 포함)·`latest_success_run_id`·자동 대조 대기를 함께 쓴다. 처리 중·실패·재시작·늦게 끝난 이전 실행은 포인터를 바꾸지 못한다. 포인터는 SQLite 트리거로 그 문서의 성공 실행(`parse_runs` 행)만 가리킨다. 서버를 시작할 때 포인터가 없거나 `result_file`과 어긋난 문서만 `result_file`이 가리키는 실행·성공 이력·실제 결과 파일과 대조해 채운다(`repository.reconcile_latest`). 완료 시각으로 추측하지 않고, 이미 맞는 행은 다시 쓰지 않는다. 확인하지 못한 문서는 포인터를 비우고 사유별로 센다: 파일 없음 `missing_file`, 예전 이름 `legacy_name`, 다른 문서의 실행 `foreign_run`, 실행 이력 없음 `no_run`. 이런 문서는 전처럼 결과 파일 이름으로 읽는다. 읽기는 포인터가 먼저이고, 없으면 확인된 이름 규칙(`repository.LATEST_RUN`)을 쓴다. 그래서 문서함 판정·본문·실행 이력·자동 대조·검수 요청의 최신 실행 여부가 이관 전과 같다. 예전 실행 파일로 돌아가도 같은 DB를 쓸 수 있다(예전 코드는 포인터를 쓰지 않아 트리거에 걸리지 않는다). 다시 올라오면 그 사이 예전 코드가 기록한 성공을 포인터로 옮긴다. `result_file` 열과 이름 규칙 읽기를 없애는 일은 따로 한다.

성공적인 재처리 후 이전 `.md` 파일이 디스크에 남을 수 있지만, 이전 버전 조회·복구 API나 보존 정책은 없다. 파일·DB·결과는 계속 남고 문서별 삭제 UI/API도 없다. 전체를 지우는 방법은 서버를 끈 상태에서 사용자가 실행하는 `reset`(`scripts/console.py`의 `RESET_ITEMS`)뿐이다. 지울 항목을 `runtime/.reset-*`로 먼저 옮기고, 하나라도 옮기지 못하면 모두 되돌린 뒤 멈춘다. 옮긴 뒤 다 지우지 못한 `.reset-*`는 다음 reset이 지운다. 서버는 이 폴더를 읽지 않는다. 직접 데이터를 지우거나 이동하면 DB 포인터가 가리키는 파일이 사라질 수 있다. 고객 문서와 결과는 민감할 수 있으므로 확인된 보관·삭제 정책이 마련되기 전까지 사용자가 선택한 로컬 프로토타입 데이터로 취급한다.

## 7. 형식별 실제 처리 및 제한

PDF 쪽의 글자를 OCR로 읽을 때는 전송할 그림의 긴 변을 최대 2,400화소로 맞춘 뒤 색을 확인한다. 빨강·초록·파랑 값이 모든 화소에서 같으면 밝기 한 채널로, 한 화소라도 다르면 RGB로 PNG를 만든다. 같은 그림을 RGB로 펼쳤을 때 크기와 모든 화소 값이 같다. 디지털 쪽의 큰 그림은 맞붙은 조각을 한 그림으로 합친 뒤 넓이를 재고 한 번만 보낸다(2026-12-22, `app/pdf_layers.picture_boxes`). 투명 배경에 흰 글자로 그린 그림은 글자가 보이는 배경색을 깔아 보낸다.

| 파일 형식 | 현재 실제 어댑터 | 한계·검증 상태 |
|---|---|---|
| `.txt`, `.md`, `.log` | Python 텍스트 | UTF-8(선택 BOM), CP949, BOM이 있는 UTF-16/32. 디코딩 실패·NUL은 `encoding_unknown`, 빈 본문은 `no_text` |
| `.csv` | Python CSV → Markdown | 파일 크기·행·열·셀 길이 제한은 없다. 큰 파일은 두 차례 순회하여 열 너비를 확인한 뒤 행 단위로 출력한다. |
| `.pdf` | Docling(글자 층·레이아웃·표) + OCR 모델(연결 시) | 글자 층 없는 쪽은 200 dpi로 렌더링해 OCR 모델로 읽고 쪽 순서 자리에 끼운다. 디지털 쪽의 큰 그림(쪽 면적 10% 이상, 개수 제한 없음)은 잘라 읽어 그 쪽 끝에 `[그림 속 글자]`로 붙인다. OCR로 읽은 쪽·그림은 경고로 남긴다. 쪽 수 제한은 없다. 200 dpi로 3,200만 화소를 넘는 쪽은 그 크기로 줄여 렌더링한다. Docling 안의 OCR은 쓰지 않는다. |
| `.pdf` (PDF 모델 없음, 2026-11-25) | `pdf-text`: pypdfium2 글자 층(모델 없음) + OCR 모델(연결 시) | 쪽마다 글자를 놓인 자리로 읽어 쪽 위치(`page`)를 남긴다(`app/pdf_page.py`). 괘선·칸 배경·점선으로 그린 표는 칸으로 읽고 병합한 세로 칸의 값은 행마다 반복한다(2026-12-22, `app/pdf_rulings.py`, `pdf_tables`를 따름). 선이 없거나 일부만 있는 표(2026-12-23, `app/pdf_aligned.py`, `pdf_aligned_tables`를 따름)는 여러 줄에 걸쳐 비어 있는 세로 띠와 맞춤선으로 열을, 가로선·줄 간격·줄바꿈으로 행을 정한다. 머리글은 왼쪽, 숫자는 오른쪽에 붙어 띠로 나뉘지 않으면 머리글의 왼쪽 끝을 열의 시작으로 본다. 정하지 못한 표는 OCR 모델이 연결되어 있으면 그 표만 그림으로 보내 **줄과 칸의 경계만** 받는다(`app/pdf_model_grid.py`). 글자는 글자 층의 것을 쓰고, 글이 든 칸과 빈 칸의 자리·열의 위치·칸의 글이 모두 맞을 때만 따르며 경고 `table-model`과 `evidence.model_tables`에 남긴다. 모델이 없거나 답이 맞지 않으면 줄 글자(또는 뭉친 행)로 두고 자동 대조가 `table_layout`으로 알린다. 쪽 너비 때문에 바뀐 줄은 한 문단으로 잇는다(`app/pdf_paragraphs.py`, 같은 `pdf_aligned_tables`를 따름): 오른쪽 끝까지 찬 줄만 잇고, 띄어쓰기는 줄 끝에 저장된 공백·조사와 어미·같은 쪽의 낱말로 정한다. 저장 순서가 화면과 다른 한 단짜리 쪽은 위에서 아래로 놓고, 나란한 글이 두 줄 이상인 쪽(여러 단·글상자)은 저장 순서를 둔다. 상자·화살표로 그린 흐름도와 쪽 테두리, 글머리·번호 목록, 빈 서식은 표로 보지 않는다. 칸 너비에서 접힌 글이 나란한 행은 줄마다 나누지 않고 한 행으로 두며, 항목·배점·설명이 같은 수로 차례로 놓인 행은 항목마다 나눈다. 맨 아래에 이어지는 쪽 번호 둘이 있는 '한 장에 두 쪽' PDF는 왼쪽과 오른쪽에서 표를 따로 찾는다. 반투명한 그림은 덮개로 보지 않고, 채운 도형은 실제로 칠한 자리만 덮개로 본다. 머리글에만 선이 있는 표는 본문의 왼쪽 끝을 머리글의 열에 맞춰 읽고(`app/pdf_lanes.py`), 세로선이 머리글에만 있는 통계표는 그 선을 본문까지 내려 나눈다. 도식과 그래프의 자리는 표로 읽지 않고(`app/pdf_sketch.py`), 화살표가 두 상자를 분명히 이으면 `A →(예) B`로 적는다(`app/pdf_links.py`). 표 위에 얹은 주석 상자의 글은 표 아래에 적는다. 칸 안에 든 표(한 줄짜리도)는 그 칸에 `[안쪽 표 N]`을 적고 같은 이름을 붙여 바로 아래에 둔다. 막대나 `=` 뒤의 밑줄로 그린 분수는 `(분자)/(분모)`, 근호는 `√(…)`, 위아래에 범위를 적은 ∑는 `∑_{k=1}^{N}`으로 한 줄에 적는다(`app/pdf_equation.py`). 값마다 밑줄을 그은 목록에서 밑줄 없이 행 간격으로 홀로 놓인 줄(`and`)은 제 행으로 둔다(2026-12-28). 읽는 방식의 판은 `evidence.reading`(지금 6)에 남기고, 값이 없는 앞선 실행은 1로 대조한다(2026-12-26). 숫자·영문이 작은 그림으로 그려졌거나 글줄 하나가 통째로 그림인 쪽은 깨진 쪽처럼 OCR 모델로 다시 읽고, 연결이 없으면 `text-drawn` 경고를 남긴다. 병합 칸이 쪽을 넘어 비어 보이면 `table-split` 경고. 글자 크기·높이로 첨자를 가리고(`10⁶`, `H₂O`) 줄 끝 붙임표를 남긴다. 여러 단은 순서가 섞일 수 있어 항상 `PDF 레이아웃·표 모델 없이 글자 층만 읽었습니다(pdf-text)…` 경고를 붙인다. 줄 머리의 `#`·`>`·`|`는 앞에 `\`를 붙여 글자로 남긴다. 글자 층 없는 쪽은 OCR 모델(영역 방식은 레이아웃 모델이 없으면 쪽 전체 1회)로 읽어 끼우고(그려진 것이 하나도 없는 빈 쪽은 보내지 않음, 2026-12-23), 글자 있는 쪽의 큰 그림(쪽 면적 10% 이상, 개수 제한 없음)은 잘라 읽어 쪽 끝에 `[그림 속 글자]`로 붙인다. 연결이 없으면 `큰 그림이 있는 PDF 쪽: …(OCR 모델 미연결)` 경고. 글꼴 대응표가 없어 사용자 정의 영역·대체 문자가 10%를 넘는 쪽은 `글자 층이 깨져 보이는 PDF 쪽` 경고. 쪽·픽셀 한도·암호는 Docling 경로와 같다. 합성 말뭉치 디지털 PDF 7건에서 정답 숫자+단위 63/63 |
| PNG·JPEG·BMP·TIFF·GIF·WebP | OCR 모델(`ocr-model`) | 다중 프레임·EXIF 회전·투명 배경을 처리한다. 화소·프레임 수 제한은 없다. 모델 미연결이면 `parser_unavailable`, 글자가 없으면 `no_text`(작업 에이전트 보고서에서는 `empty`로 따로 센다). |
| SVG | XML 텍스트 + OCR 모델(인라인 그림, 연결 시) | 크기 제한은 없다. 벡터 글자와 인라인 그림을 읽는다. 원격 참조는 가져오지 않는다. |
| `.docx` | 사본 보정 → 선택 설치 Docling → 원문 대조 | Docling 2.150.0의 합성 DOCX 검증. 엣지 케이스 실측(아래)은 합성 문서 기준이며 복잡한 실제 문서 품질은 별도 검증 필요 |
| `.xlsx`, `.pptx` | 사본 보정 → 선택 설치 Docling 경로 → 원문 대조 | XLSX는 합성 문서로 첨자·병합 셀·글상자·흰회색 글자를 실측. PPTX는 합성 그림 슬라이드에서 OCR을 확인했다. 캐시 값이 없는 보이는 시트의 셀은 수식 원문·셀 위치를, 인쇄용 머리글·바닥글(문서번호·개정)은 시트 이름과 함께 보충한다. PPTX는 수식 때문에 통째로 감싼 표·글상자와 SmartArt를 풀어 읽는다(2026-12-22, `app/format_readers/slide_flow.py`. SmartArt는 DOCX·XLSX도 같음). XLSX에서 빈 행이나 숨긴 행 때문에 갈라진 표는 머리글이 확인되면 한 표로 잇고, 줄마다 원본 시트 행을 남긴다(2026-12-26, `table_spans.drop_hidden`). 외부 문서 참조와 수식 재계산은 별도 범위 |
| `.xlsm` (2026-11-25) | XLSX와 같은 경로(사본 보정 → Docling 워크시트 → 원문 대조) + 매크로 목록 | 매크로는 실행하지 않는다. 셀 값은 파일에 저장된 값(Docling은 `data_only`로 읽음)이라 매크로가 열 때 채우는 값은 저장 시점 것만 있다. 매크로 경고는 위 `warnings` 절. 합성 XLSM(합성 `vbaProject.bin`, cp949 모듈 이름)으로 셀·시트 행 위치·원본 셀 미리보기·구조 분석을 확인했고, Excel이 실제로 저장한 XLSM과 고객 문서로는 아직 확인하지 않았다 |
| `.docm` (2026-11-28) | DOCX와 같은 경로(사본 보정 → Docling Word → 원문 대조) + 매크로 목록 | Docling의 Word 처리기(python-docx)는 매크로 사용 본문 형식(`…macroEnabled.main+xml`)을 받지 않아, 내용 형식만 DOCX로 바꾼 메모리 사본을 읽는다(이름만 `.docx`인 매크로 문서도 같음). 매크로는 실행하지 않고 경고는 `본문은 파일에 마지막으로 저장된 내용입니다.`로 끝난다. 합성 DOCM으로만 확인 |
| `.htm`, `.html`, `.mht`, `.mhtml` (2026-11-28) | Docling HTML 처리기(`convert_string`) | 인코딩은 BOM → (MHT) 부분의 charset → `meta` 선언 → UTF-8 → CP949 추정 순으로 정하고 실행 `evidence`(`encoding`·`encoding_basis`)에 남긴다. EUC-KR·`ks_c_5601-1987` 선언은 CP949, Latin-1 선언은 windows-1252로 읽는다. 선언 없이 CP949로 읽으면 `인코딩 선언이 없어 …` 경고. Docling 기본값은 **첫 제목 앞의 글을 장식으로 분류해 결과에서 뺀다** → `infer_furniture=False`로 본문에 두고, `<footer>` 글은 장식 층까지 내보내 남긴다. `<title>`은 넣지 않는다. 외부·로컬 자원(그림·스타일)은 가져오지 않는다(`fetch_images`·`enable_remote_fetch`·`enable_local_fetch` 끔). 넘기기 전에 화면에 보이는 글로 편다(2026-12-22, `app/format_readers/html_flow.py`, 메일의 HTML 본문도 같음): 태그·스타일·클래스로 올리고 내린 첨자, 기호 글꼴 글자(Symbol의 `m` → `µ`), 체크박스·선택 목록·입력칸의 값, 화면을 나누려고 쓴 바깥 표 풀기(안쪽 자료 표를 표로 남김). 그림 수·병합 칸 수는 경고로. MHT는 `multipart/related`의 `start` 부분(없으면 첫 `text/html`)을 대표 HTML로 읽고, 내용이 MIME인 `.htm`과 내용이 HTML인 `.mht`는 `format_mismatch`. 합성 Word식 HTML·MHT로만 확인 |
| `.eml` (2026-11-27) | 표준 라이브러리 `email`(`python-eml`) | 헤더 표·대표 본문·본문 그림·첨부 목록·첨부 메일(3단계). 대표 본문(2026-12-08): HTML 본문(`multipart/related` 안 포함)에 텍스트 본문에 없는 글이 있으면 HTML, 같은 글이면 텍스트 본문, 텍스트 본문이 없으면 HTML(`eml.choose_alternative`, 원본 읽기도 같은 규칙). HTML의 숨긴 요소(`hidden`·`display:none`)는 뺀다. 첨부 내용은 결과에 넣지 않고 첨부마다 별도 문서로 읽는다('안에 든 파일') |
| `.msg` (2026-11-28) | `app/msg.py`(CFB 속성 읽기, `python-msg`) | EML과 같은 결과 모양. 보낸 사람(SMTP 주소 우선)·받는 사람·참조(받는 사람 저장소, 없으면 표시 이름)·날짜(전송 헤더의 Date, 없으면 보낸 시각 UTC). 본문은 `PR_BODY`와 `PR_HTML` 중 EML과 같은 규칙(`mail_body`)으로 고른다. 압축 RTF로만 저장된 본문은 풀어서 읽고(2026-12-22, `format_readers/rtf_to_docx.message_html`. HTML에서 만든 RTF는 원래 HTML로 되돌림), 손상되어 읽지 못하면 경고와 자동 대조 `source_unread`(판정 불가)로 드러낸다. Content-ID가 있는 숨김·그림 첨부는 본문 그림, 첨부 메일(첨부 방식 5)은 3단계까지 펼친다. 코드 페이지가 없는 8비트 문자열은 CP949로 추정(경고). IRM 메일(`IPM.Note.rpmsg…`)은 `drm_protected`, 암호화 S/MIME는 `encrypted`, 서명 S/MIME는 경고. 원본 읽기도 같은 속성 스트림이라 대조 기준은 `same_layer`. 합성 MSG로만 확인(Outlook이 저장한 실제 MSG 미확인) |
| `.doc`, `.xls`, `.ppt`, `.rtf` (2026-12-22) | 새 형식 사본 → DOCX·XLSX·PPTX와 같은 경로 | `app/legacy_office.py`가 Word·Excel·PowerPoint 97~2003의 저장 구조를 직접 읽어(외부 프로그램 없음) 새 형식 사본을 만들고, 파서·원본 글자·원본 보기가 같은 사본을 읽는다. 실제로 읽은 형식은 `evidence.read_as`. 옮기는 것: 병합 표, 첨자·기호 글꼴, 변경 추적·숨김 글자, 메모·각주·머리글, 체크박스, 그림, 표시 형식, 숨긴 행·열·시트, 발표자 메모·댓글. 옮기지 못한 그림·개체와 손상된 부분은 `legacy-loss` 경고. 이름만 구형인 파일(HTML 표·탭 구분 글·XML 스프레드시트·RTF·새 형식)은 실제 내용의 경로로 읽고 `legacy-content` 경고. 암호는 `encrypted`, 더 옛 판(Word 95 이전 등)과 손상은 사유를 밝혀 실패. 공개 시험 파일과 합성 파일로 확인했고 고객 문서로는 확인하지 않았다 |
| `.zip` (2026-12-27) | `adapters/zip_list.py`(`python-zip`) | 결과는 안에 든 파일의 이름·크기 목록이다(2,000줄까지). 내용은 파일마다 별도 문서로 읽는다. UTF-8 표시가 없는 이름은 UTF-8, CP949 차례로 푼다. 숨김·시스템 파일(`__MACOSX`, `Thumbs.db` 등)은 뺀다. ZIP이 아니거나 내용이 Office 문서면 `format_mismatch`, 목차가 깨지면 `format_unrecognized` |
| HWP/HWPX, PPTM 및 그 밖의 형식 | 현재 미지원 | 업로드 후 처리 요청 시 `unsupported` |

**안에 든 파일(2026-12-27, `app/contained.py`):** EML·MSG·ZIP의 파싱이 끝나면 파서 프로세스가 첨부와 ZIP 속 파일을 꺼내고, 서비스가 하나씩 문서로 등록해 이어서 파싱한다(무인 작업으로 접수하므로 게이트웨이 장애는 나중에 다시 한다).

- **같은 파일:** SHA-256과 형식이 같은 문서가 이미 있으면 새로 만들지 않고 연결만 더한다. 성공본을 재사용한다. 다만 더 얕은 경로에서 다시 만난 문서에 깊이·중첩 ZIP 때문에 열지 못한 항목이 있고 새 경로에서는 열 수 있으면 그 실행의 설정으로 다시 접수한다. 실패한 첨부는 그 문서에서 다시 파싱한다.
- **끊는 자리:** ZIP은 한 겹만 푼다. ZIP 안의 ZIP, ZIP에서 나온 메일의 ZIP은 열지 않는다. 파일이 200개(`DOCOPS_ZIP_MAX_FILES`)를 넘거나 푼 크기가 300MB(`DOCOPS_ZIP_MAX_MB`)를 넘는 ZIP은 일부만 풀지 않고 통째로 남긴다. 올린 파일에서 3단계 안쪽까지만 꺼낸다. 첨부한 메일(EML 속 EML, MSG 속 MSG)은 전처럼 메일 결과에 3단계까지 편다.
- **저장:** `contained_files(parent_id, seq, address, name, size, child_id, note)`. 성공 실행·첨부 작업 접수와 같은 트랜잭션에서 최신 실행의 것으로 바꾼다. 이 표가 생기기 전 실행은 첨부가 있으면 `note='older'` 한 줄이고 다시 파싱하면 채워진다. `documents.level`·`zip_level`은 꺼낸 깊이와 지나온 ZIP 수다. 꺼내는 깊이에 상관없이 `contained_files`로 이어지는 모든 미열람 항목을 세며 같은 항목에 여러 길로 닿아도 한 번만 센다. 새 성공본으로 교체하는 시점에 직전 성공본의 미열람 내역을 `contained_history`에 보관한다. 이전 실행에서 첨부가 있었으나 내역이 없으면 `files_unknown`으로 판정을 보류한다. `newer_success`는 뒤에 성공한 실행이 있다는 안내다.
- **`note`(꺼내지 않은 이유):** `setting`·`unsupported`·`encrypted`·`nested-zip`·`too-many`·`too-big`·`too-deep`·`linked`·`broken`·`failed`·`no-space`·`older`·`empty`. `empty`(0바이트)만 판정을 막지 않는다.
- **판정:** 읽지 않은 파일이 안쪽 단계까지 하나라도 남으면 `undetermined`다. 꺼낸 문서가 `completed`이거나 글자 없는 그림(`no_text`)이면 읽은 것이다. 꺼낸 문서에 의심점이 있어도 메일의 판정은 바꾸지 않는다(그 문서가 따로 검수 대상이다).
- **아직 아님:** 원천 장부와 문서 집합 JSONL(§16.1)은 폴더의 파일만 센다. 꺼낸 문서는 그 목록에 들지 않는다. Office 문서에 끼워 넣은 파일(OLE)과 PDF 첨부는 꺼내지 않고 구조 분석에서만 보인다.

**Docling 2.150.0 엣지 케이스 실측(합성 DOCX·XLSX, `backend/tests/edge_case_files.py`):** 유니코드로 저장된 `℃ ≥ ± ∓ ≤ −`는 보존된다. Word '기호 삽입'(Symbol 글꼴 `w:sym`)은 글자가 빠지고(`압력 ≥ 10`→`압력  10`), 위·아래첨자 서식은 평탄화된다(`m²`→`m2`, `10⁻³`→`10-3`, `CO₂`→`CO2`). 병합 셀 값은 칸마다 반복되고, XLSX 도형 글상자와 SVG 안 글자는 빠지며, 흰색에 가까운 글자는 표시 없이 본문에 들어간다. 사본 보정 후에는 앞의 두 손실이 사라지고(특수기호 215건 문서 208→215건), 글상자·SVG 글자는 보충 추출로, 나머지는 경고로 드러난다.

파일 크기·쪽 수·슬라이드 수·행과 열 수·Office 내부 항목 수에는 제한이 없다(2026-12-15). Office 컨테이너는 내부 경로·암호화 여부·압축 비율(5 MB를 넘는 항목이 1,000배 이상)을 검사한다. 이 검사는 악성코드 검사나 모든 파일 안전성 보장이 아니다.

Docling 실행 시 `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`을 설정하며 PDF에서 원격 서비스·외부 플러그인을 비활성화한다. PDF 모델 경로 우선순위는 `DOCOPS_DOCLING_ARTIFACTS` → `DOCLING_ARTIFACTS_PATH` → 존재 시 프로젝트의 `offline/docling-models`(오프라인 ZIP) → 존재 시 `~/.cache/docling/models`다. 폴더가 있어도 필수 파일이 빠졌거나 비었으면 PDF는 `parser_unavailable`로 실패한다. Docling 패키지 설치는 선택 사항이며 미설치·모델 미준비는 명시적 실패로 처리한다. 모델 준비는 setup이 맡는다: `huggingface.co`(또는 `HF_ENDPOINT`)에 10초 안에 접속되는지 먼저 확인한 뒤 `docling-tools models download layout tableformer`로 받고, 막힌 PC는 `setup --models <ZIP|폴더>`로 다른 PC에서 만든 묶음(`prepare-offline.py --models-only`, `manifest.json`에 파일별 크기·SHA-256)을 검증해 위 우선순위의 폴더에 설치한다. 설치는 다른 내용의 기존 파일을 덮어쓰지 않는다(`app/model_bundle.py`).

## 8. 로컬 요청 보호와 한계

- 접속한 PC를 가리지 않는다(2026-12-15). `run`은 `0.0.0.0`에서 받고 같은 망의 다른 PC도 콘솔 전체를 쓴다. `/api/` 요청에 `Origin`이 있으면 hostname이 `localhost`·`127.0.0.1`·`::1`이거나 요청의 `Host`와 같을 때만 받고 아니면 `403`이다(다른 사이트가 브라우저를 빌려 부르는 것을 막는다, `app/middleware.py`의 `OriginGuard`). **Origin 헤더가 없는 요청은 통과**한다. 인증·인가는 없다.
- 업로드의 최종 경로는 서버 생성 ID 기반이고, 원본 파일명은 표시 메타데이터로만 사용한다. 임시/최종 파일은 서버 생성 이름을 사용한다. 예외 로그에는 원문·파일명·예외 상세를 출력하지 않도록 한다.
- `fcntl` 기반 잠금과 로컬 파일시스템·SQLite를 사용하는 현재 구현은 단일 프로세스 실행을 전제한다. 다중 서버, 공유 배포, Windows, 네트워크 파일시스템, 보안 격리 환경의 지원 여부는 별도로 검증해야 한다.
- 허용 폴더 가져오기(`/api/live/import`)도 `/api/live/` 아래라 같은 Origin 검사를 받는다. 경로는 허용 폴더 기준 상대 경로만 받고, `..`·절대 경로·드라이브 문자·`:`를 거부한다. 링크·정션은 실제 경로로 풀어 허용 폴더 밖이면 목록에서도 빼고 가져오지도 않는다. `.`·`$`·`~$`로 시작하는 이름과 `__MACOSX`, `thumbs.db`·`desktop.ini`는 숨긴다. 목록에는 파일 이름·크기·수정 시각만 나가고 내용은 가져올 때 서버가 읽는다. 호스트 헤더를 검사하지 않으므로 DNS 재바인딩에 대한 보호는 다른 `/api/live/` 경로와 같은 수준이다(인증 없음).
- 브라우저에서 실제 파일 업로드를 하면 이 컴퓨터의 백엔드 저장소에 실제 내용이 남는다. 모델 인증값·고객 문서·결과를 저장소 또는 외부 서비스로 임의 전송하지 않는다.
- **실행 창 접속 기록**(2026-12-10, `launch_local.QuietReads`): `run`으로 띄운 서버는 성공한 조회(`GET`·`HEAD`, 상태 400 미만)를 찍지 않고, 데이터를 바꾸는 요청과 실패한 요청(400 이상)만 찍는다. 화면이 몇 초마다 묻는 변경 표식(`GET /api/live/changes`)이 실행 창을 덮지 않게 하려는 것이다. `DOCOPS_ACCESS_LOG=all`이면 전부 찍는다. `uvicorn`을 직접 띄우면(개발) uvicorn 기본대로 전부 찍힌다.

## 9. 이어서 결정해야 할 계약 — 미구현

1. **원천·문서 식별:** 원천 커넥터, 원천 고유 ID, 파일 서명과 확장자 불일치, 원본 버전·해시·변경/삭제·권한을 어떻게 정의할지.
2. **품질과 근거:** 파서별 구조화 표, 페이지·좌표·시트·셀 위치, 품질 경고·사람의 검토 상태, OCR 실제 실행 여부, 한글·수치·단위 평가 기준을 어떻게 보존할지.
3. **참조·검색:** 명시적 링크·문서번호·추론 관계의 근거와 대상 버전, 미발견·다중 후보, 삭제/권한 변경을 검색·에이전트에 어떻게 전달할지.
4. **운영:** 내구성 있는 큐·재시도·부분 실패·중복 처리, 분산 작업, 용량·시간 제한, 이력 보존·삭제·백업·감사·접근 제어, 대량 목록 API를 어떻게 구성할지.
5. **게이트웨이/모델:** endpoint·인증·모델 ID, 텍스트·비전·임베딩·분류 모델별 API와 운영 자원·호환성은 환경 확인 후 별도 서버 어댑터로 정의한다. 키를 프론트나 저장소에 넣지 않는다.
6. **API 발전:** 처리 실패 사유는 `error_code`로 시작했다(§4-1). 결과 조회 `409`의 구분, 결과·원본의 버전과 시간, 페이지네이션·필터·정렬, 호환성 정책은 아직 정의하지 않았다.

## 10. 확인할 코드·테스트

- API 조립: `backend/main.py`, 실제 라우터: `backend/app/routers/live.py`, 허용 폴더 가져오기: `backend/app/routers/folder_import.py`·`backend/app/folder_import.py`(테스트 `backend/tests/test_folder_import.py`), 공개 모델: `backend/app/models.py`.
- 처리·오류·결과: `backend/app/service.py`, DB·마이그레이션: `backend/app/repository.py`, 보호: `backend/app/middleware.py`, 설정: `backend/app/config.py`.
- 형식별 선택·파싱: `backend/app/adapters/registry.py`, `text.py`, `docling.py`, 공통 결과 `base.py`.
- 파싱 전 형식·DRM 판별: `backend/app/format_gate.py`(내용 서명·DRM 머리말 판독은 `backend/app/format_readers/signature.py`). OOXML 압축 검사·부분·관계·본문 부분 판독: `backend/app/format_readers/ooxml.py`(2026-12-10, 전에는 `fidelity/probe.py`의 비공개 도구와 Docling 어댑터 메서드). Word 글 흐름 펴기: `backend/app/format_readers/word_flow.py`. 사본 보정·원문 대조: `backend/app/fidelity/`(`prepare.py`, `probe.py`, `report.py`). 문자 도우미(기호 글꼴 표·첨자·대비·파일명 키): `backend/app/textnorm.py`.
- 엣지 케이스 회귀: `backend/tests/test_edge_cases.py`(Docling 실측 테스트는 Docling이 설치된 환경에서만 실행), 합성 파일 `backend/tests/edge_case_files.py`.
- 프론트 실제 API 경계: `frontend/src/api/live.ts`. 실제 API와 실패 동작의 회귀: `backend/tests/test_live_api.py`, `frontend/src/__tests__/live.test.tsx`.
- 자동 대조 원장·판정(2026-11-27): 규칙·finding ID·판정 `backend/app/qc.py`(의심점 확정 단계 `finalize`), 대조 순서·판정 근거 `backend/app/verify.py`, 형식별 규칙 `backend/app/verify_rules/`(2026-12-10: 본문 글 `text.py`, 칸 `cells.py`, CSV `csv_grid.py`, 차트 `chart.py`, 메일 HTML 본문 `mail_alternative.py`, 그림 `pictures.py`, PDF 숨은 층 `hidden_layer.py`, 결과에만 있는 글 `result_only.py`, 공용 `normalize.py`·`severity.py`·`result.py`), 원장 저장 `backend/app/repository.py`(`qc_*`), 계산 시점 `backend/app/service.py`(`ensure_qc`·`verify`·`finding`·`qc_summary`·`documents_page`), PDF 숨은 층 `backend/app/pdf_layers.py`, 차트 `backend/app/xlsx_charts.py`, 청크 연결 `backend/app/chunk_qc.py`, 메일 `backend/app/adapters/eml.py`. 테스트 `backend/tests/test_qc_ledger.py`(S441·CSV 216종 축약·판정 순서), `test_verify_rules.py`(규칙 단독), `test_pdf_hidden_layer.py`, `test_xlsx_charts.py`, `test_document_page.py`(1만 건 커서), `test_eml.py`, 프론트 `frontend/src/__tests__/qc-ledger.test.tsx`.


### 작업 도구의 청킹 비교

`POST /api/retrieval/chunk`는 선택적으로 `summary_only: true`를 받는다. 이때 source는 문서 식별 정보와 이전 성공본 여부만 포함한다. 성공한 전략별 응답은 id·kind·stats만 포함한다. 생략하면 기존 벤치 화면용 전체 응답을 반환한다. 작업 도구 `chunk`는 `embed: false`로 로컬 분할을 요청한다. 길이는 추정 토큰 수다.

### 청크 위치(`start`·`end`·`text`)

- `start`·`end`는 응답 `source.text`의 문자 위치다(파이썬 문자열 인덱스, `end` 미포함). 원문 요소(`elements`)의 위치도 같은 기준이며 앞뒤 공백을 뺀 범위다.
- 기준선 전략(고정·재귀·문장·제목 구조)과 의미 기반 전략에서 `text`는 원문 `[start:end]`와 같고, 앞뒤 공백을 걷어 낸 만큼 위치도 옮긴다. 예외는 제목 구조·의미 기반 전략이 큰 표를 행 단위로 나눌 때 하나다. 이때 두 번째 조각부터 머리행(머리+구분선)을 앞에 다시 붙이며, `start`·`end`는 실제 행 범위이고 `flags`에 `table-split`이 붙는다.
- 문장 전략의 문장 끝(2026-12-08): 줄 머리의 목록 번호(`1.`·`가.`·`십일.`·`1.2.`, 앞의 `- `·`## ` 포함) 뒤 마침표는 문장 끝으로 보지 않는다.
- 요소 인식 전략(`element`·`parent_child`·`page`)은 요소를 이어 붙여 `text`를 만든다. 버린 반복 머리말·그림은 빠지고, 표는 머리행 반복이나 '열: 값' 문장으로 바뀔 수 있다. `start`·`end`는 청크가 덮는 원문 범위(하이라이트로 옮겨 갈 범위)다.
- **청크 출처 `source_spans`**(2026-12-10, 모든 전략): 청크 `text`를 만든 `source.text`(= 그 실행의 결과 Markdown, `source.run_id`)의 구간 `[{start, end, role}]`(반열린, 앞뒤 공백 뺌, 시작 순). `role`: `body`(그대로 들어감) · `header`(복사해 넣은 표 머리행, 청크 `start`보다 앞일 수 있음) · `caption` · `image`(그림 줄, 글은 '[그림] 캡션·대체 글') · `derived`(바꿔 쓴 글: '열: 값' 행 글과 그 칸 이름이 된 머리행). 이어 붙인 줄바꿈·'[그림] ' 같은 연결 글은 구간이 없다. 버린 그림·반복 머리말은 `start`~`end` 안에 있어도 구간에 들지 않는다. 문자 위치는 파이썬 코드포인트 기준이다(화면은 `start`·`end`만 쓴다). 확인: `tests/test_chunk_sources.py`(전략 7종 × 합성 예시에서 `body`·`header`·`caption` 구간의 글이 청크 글에 있음).
- **청크에 붙는 검수 항목**(2026-12-10): 의심점·검수 요청의 결과 줄 범위가 청크의 `source_spans` 중 하나와 겹치면 붙는다. 한 청크에서 같은 항목(finding ID, 없으면 S·V번호)은 여러 구간에 걸쳐도 한 번 센다. 그래서 머리행을 복사한 행 청크마다 머리행의 '틀림'이 붙고(전에는 첫 청크에만), 버린 그림 줄의 판정은 주변 본문 청크에 붙지 않는다. `source_spans`가 없는 예전 청크 결과는 `start`·`end`로 어림하고 `qc_approx: true`를 단다.
- 길이 단위는 글자(`chars`) 또는 추정 토큰(`est_tokens`)이다. 추정 토큰은 대상 PC에 토크나이저가 없어 문자별 가중치로 센 값이며, 화면에도 '추정'으로 표시한다.
- 확인: `backend/tests/test_chunking.py::test_every_strategy_covers_the_source_and_keeps_offsets`(기준선 4종), `test_elements.py`(요소 위치).

## 검수 요청(Review, 2026-11-26)

`GET /api/live/reviews`는 V번호 내림차순이다. `before`를 주면 그 번호보다 작은 요청을 준다. `counts`는 페이지 경계와 무관한 상태별 합계다. 원문 대조는 한 문서의 요청을 500건씩 끝까지 읽는다. 목록의 `cursor`는 4,096자까지 받으며 문서 변경 표식의 시각은 마이크로초까지 기록한다.

`runtime/documents.sqlite3`의 `review_requests` 테이블(서버 시작 때 없으면 만든다. 기존 문서·실행은 건드리지 않는다). 사람이 원문 대조 화면에서 눈으로 확인할 곳과 그 판정이다. 수천 개 파일의 정답 텍스트를 사람이 만들 수 없으므로, 에이전트·자동 대조가 고른 곳에 사람이 맞음·틀림을 남기는 것이 정답셋을 대신한다.

| 필드 | 뜻 |
|---|---|
| `id` | V번호(1부터, 바뀌지 않음) |
| `document_id`, `document_seq`, `document_name`, `document_format`, `document_status` | 문서와 D번호(목록 표시용으로 함께 준다) |
| `run_id`, `is_latest_run` | 검수 요청이 본 파싱 실행. 그 뒤 다시 파싱하면 `is_latest_run: false`(결과 줄 번호가 달라질 수 있음) |
| `origin` | `agent`(작업 도구 `flag`) · `console`(원문 대조 화면) |
| `spot`, `kind`, `severity` | 자동 대조 지점 S번호와 종류(`changed`·`missing`·`cell_changed` 등, 직접 올린 것은 `agent`·`manual`), 심각도(`high`·`medium`·`low`) |
| `page`, `sheet`, `cell`, `line`, `line_end`, `ref` | 원본 위치(쪽·슬라이드·시트·셀)와 결과 줄 범위, 사람이 읽는 위치 이름(`문단 8`, `3쪽 2줄`) |
| `note` | 무엇을 확인할지(에이전트·사람 문장, 2,000자) |
| `source_text`, `source_hit`, `result_text`, `result_hit` | 원본·결과 문맥과 그중 다른 부분 |
| `status`, `decided_at`, `comment` | 사람의 판정(`open`·`correct`·`wrong`·`unclear`)과 시각, 메모 |
| `batch` | 에이전트 묶음 B번호(있으면) |
| `finding_id`, `rule_version` | (2026-11-27) 자동 대조 원장의 의심점 ID와 그때의 규칙 버전. V는 만들 때의 위치·글자를 스냅샷으로 가지므로 규칙이 바뀌어 S번호가 달라져도 내용이 그대로다. 다른 실행에 자동으로 이어 붙이지 않는다 |

원문 대조 주소는 `?view=live&doc=<ID>&review=source`에 `page`·`sheet`·`cell`·`line`·`check`(V·S번호)·`run`을 붙여 그 위치를 연다([프론트·화면 계약](FRONTEND_AND_INTERACTION_CONTRACT.md) §5-2).


## 11. 자동 대조 원장과 판정 상태 (2026-11-27)

'파서 품질 검수 고도화 계획'(개정 2, 2026-11-27, 저장소 밖 문서)의 1·2단계와 3·4단계 일부를 구현한 것이다. 검수 요청을 끝까지 전달하고, 어떤 근거로 무엇을 검사했는지 실행에 고정한다. **운영 자동 통과는 하지 않는다(기록 모드).**

### 저장(`runtime/documents.sqlite3`, 서버 시작 때 없으면 만든다)

| 테이블·열 | 뜻 |
|---|---|
| `qc_runs (document_id, run_id, rule_version)` | 실행·규칙 버전마다 한 줄. `state`(`pending` 미평가 · `done` · `unavailable` 원본을 읽을 수 없음), `machine_state`(사람 판정 전 상태), `spots_total`·`high`·`blocking`(막는 이유 수), `result`(요약·단위·참고·이유·검사 항목 JSON), `duration_ms`. 성공 실행을 저장하는 트랜잭션에서 `pending`으로 등록한다 |
| `qc_findings (…, seq)` | 의심점 전부. `seq`(S번호, 문서 순서), `finding_id`(유일), `rank`(우선순위), `severity`·`kind`·`unit`·`page`·`sheet`·`line`, `data`(지점 JSON). 우선순위·S번호·조건으로 조회한다 |
| `spot_readings (document_id, run_id, finding_id)` | 사람이 눌러 OCR 모델로 다시 읽은 기록. 누를 때마다 한 줄이고 결과·의심점과 따로 둔다 |
| `parse_runs.evidence`, `parse_runs.options` | 판정 근거와 사용자가 지정한 원천 계약(아래) |
| `review_requests.finding_id`, `.rule_version` | 검수 요청이 가리키는 의심점 |

규칙 키(`app/qc.rule_key()`: 이름 `RULE_VERSION`(지금 `verify-2027.01.01`) + 대조 코드·원본 읽기 라이브러리 지문, 아래 '리뷰 반영')가 바뀌면 같은 실행이라도 원장을 새로 계산한다(서버 시작 때 최신 성공 실행부터). 이전 원장과 V번호는 남는다. **finding ID**는 종류·원본 단위·원본 주소(셀·참조)·원문/결과 조각과 같은 서명의 발생 순번으로 만든 `F` + 16진수 12자다(결과에만 있는 지점은 결과 줄도 넣는다). 같은 원본 영역에 같은 종류의 문제가 둘이면 발생 순번으로 구별한다.

### 전체 유형 분석

`qc-patterns`는 현재 파싱 완료 문서의 최신 성공 실행에서 현 규칙으로 대조가 끝난 원장만 읽는다. 문서당 대표 지점 하나를 고르는 표본 추출과 달리 두 번째 이후 지점도 포함한다. 결과는 `{rule_version, documents, affected, spots, omitted, groups}`다. 대조 완료 문서 수, 의심점이 있었던 문서 수(판정 완료 포함), 저장된 지점 수, 상한으로 상세가 없는 지점 수다. 상세가 없는 지점은 유형별 수에 포함하지 않는다.

- `groups`는 `format`·`severity`·`kind` 조합별로 문서 수(`documents`), 미판정 문서 수(`open_documents`), 미판정·맞음·틀림·보류 **지점** 수(`open`·`correct`·`wrong`·`unclear`)를 준다. 같은 문서는 같은 조합 안에서 한 번만 센다. 다른 조합에도 속할 수 있다. 미판정은 요청이 없거나 열린 지점이다. 보류는 따로 세며 검수 판정은 바꾸지 않는다.
- 검수 요청은 같은 문서·실행·finding ID로 연결한다. 별도 수동 요청이나 현 원장에 없는 지점은 집계하지 않는다. 각 그룹의 `examples`는 판정별 최대 다섯 문서를 무작위로 뽑아 해당 판정 중 우선순위가 가장 높은 지점으로 연결한다. `{id, seq, run_id, check}`만 보내며 대조 화면을 열기 전에는 원본·결과 파일을 읽지 않는다. 문서 순으로 집계해 서버는 판정별 사례만 보관한다.

### 대량 문서 표본 검수

`qc-sample`은 문서함 필터와 무관하게 현재 파싱 완료, 최신 성공 실행, 현 규칙 원장 완료(`done`)인 문서만 읽는다. 처리 중·실패한 문서의 이전 성공본, 재대조 대기, 대조 불가는 제외한다. 문서당 한 건으로 중복 없이 뽑는다. 자동 판정과 사람 판정은 바꾸지 않는다.

- `priority`는 현재 실행에서 맞음·틀림·보류 판정이 붙지 않은 지점 중 순위가 가장 높은 하나로 문서를 분류한다. 열린 지점은 포함한다. 형식·심각도·종류가 같은 문서끼리 묶고 각 묶음에서 한 건씩 높음부터 돌아가며 무작위로 뽑는다. 매 다섯 번째 자리는 의심점과 검수 요청이 모두 없던 문서에 배정한다. 이때 형식과 기계 판정별로 묶어 판정 불가도 살핀다. 한쪽이 소진되면 나머지 쪽으로 채운다. 지점 판정을 모두 마친 문서는 반복해서 뽑지 않는다. 이 표본의 오류 비율은 전체 오류율로 해석할 수 없다.
- `random`은 사람 판정 여부에 관계없이 대상 문서 전체에서 같은 확률로 뽑는다. 대조 불가·파싱 실패까지 포함한 전체 반입 문서의 품질을 나타내지는 않는다.
- 응답은 `{mode,seed,rule_version,population,high,items}`다. `population`은 해당 방식의 대상 문서 수, `high`는 그중 미판정 높음이 있는 문서 수다. 항목은 `{id,seq,name,format,run_id,check,kind,severity,group_size}`다. `check`는 원문 대조에서 열 finding ID다. 없으면 null이며 이때 `kind`는 기계 판정이다. `group_size`는 같은 형식·심각도·종류의 대상 문서 수다. 같은 데이터와 입력에서는 같은 표본을 뽑는다. 다른 추출 회차와는 겹칠 수 있다.

### 판정 상태 `gate`

순서대로 본다. ① 실행 실패는 문서 상태·이벤트에 남는다. ② 원장이 없으면 `pending`(미평가). ③ 확인하지 않은 의심점(사람이 '맞음'이라 하지 않은 것), 열린·보류 검수 요청, '틀림'이 있으면 `needs_review`(검수 필요). ④ 이 문서에 검사하지 못한 범위·근거(형식 계약 밖의 막는 이유)가 있으면 `undetermined`(판정 불가). ⑤ 막는 이유가 형식 계약 없음(`no_contract`, `qc.FORMAT_REASONS`)뿐이면 `no_findings`(의심점 없음: 다 대조했고 의심점이 없지만 이 형식은 통과 후보 기준이 없다, `note`). ⑥ 나머지는 `pass_candidate`(통과 후보, `note`: 기록 모드). 목록·깔때기는 원장의 `qc_runs.settled`(의심점이 없거나 모두 확인됐을 때의 상태)를 쓴다. 일치율(coverage) 평균은 쓰지 않는다. `gate = {state, label, reasons:[{code, message, blocking}], unresolved, unresolved_high, open_reviews, wrong_reviews, note?}`.

| 이유 `code` | 막음 | 뜻 |
|---|:-:|---|
| `findings`·`open_reviews`·`confirmed_wrong` | ○ | 확인 안 된 의심점·열린 검수 요청·틀림 확인 |
| `no_contract` | ○ | 이 형식은 통과 후보 기준(형식 계약)을 아직 검증하지 않음. 지금은 CSV만 기준이 있다 |
| `scan`·`source_garbled` | ○ | 글자 층 없는 쪽(OCR 결과)·깨진 글자 층 |
| `hidden_layer` | ○ | 그림 위 보이지 않는 글자 층에서 읽은 값(화면 값 미확인) |
| `shared_layer` | PDF ○ / XLSX·MSG × | 결과와 대조 기준이 같은 원천(pdf-text 글자 층 · openpyxl 저장 값 · MSG 속성 스트림) |
| `source_unread` | ○ | 원본에 있지만 대조 기준으로 읽지 못한 부분(손상된 압축 RTF 본문, 파서의 깊이 한도 3단계를 넘어 펼치지 않은 EML 첨부 메일) |
| `files_unread` (2026-12-27) | ○ | 메일 첨부나 ZIP 속 파일 가운데 읽지 않은 것이 있음(이름과 이유 앞 3개). 최신 성공본은 조회할 때 첨부의 지금 상태로 세고 이전 성공본은 교체할 때 보관한 기록으로 센다. 첨부를 읽으면 다시 대조하지 않아도 판정이 바뀐다. 콘솔 밖 소비자(`app/consumer.py`)는 첨부를 꺼내지 않으므로 첨부가 있으면 늘 이 이유가 붙는다 |
| `unlocated` | ○ | 원문 위치가 없어 단위별로 대조하지 못함 |
| `truncated`·`findings_capped` | ○ | 원본이 커서 앞부분만(`unread`: 대조하지 않은 결과 줄·행 수) · 의심점 2만 곳 초과. 2026-11-28부터 원본을 상한(400만 자)까지 온전한 줄·레코드만 읽고, 위치 없는 결과도 **읽은 범위까지만** 대조한다. 그 뒤 결과는 의심점으로도 확인으로도 세지 않는다(예전에는 읽지 않은 CSV 행이 모두 `row_extra`, TXT 숫자가 모두 `extra_number`였고, 뒤쪽의 같은 글 때문에 앞의 차이를 놓쳤다) |
| `delimiter_ambiguous`·`encoding_uncertain`·`ragged`·`no_evidence`·`grid_unavailable` | ○ | CSV 계약 미충족(아래) |
| `chart_no_cache`·`chart_unresolved`·`chart_literal` | ○ | 차트 표시값 미확인 · 참조 해석 못 함 · 셀 참조 없는 값 |
| `image_only` | ○ | 이미지 원본(글자 층 없음) |
| `hidden_excluded`·`supplement`·`stale` | × | 숨긴 시트·슬라이드 제외 · 보충 추출에서만 찾음 · 이전 성공본 |

`checks`는 무엇을 어떤 근거로 검사했는지다: `{id, label, state: done|partial|unverified|conflict, method?, source_layer?, derived_from: independent|same_layer|same_contract|none, units?, checked?, excluded?, unverified?, detail?}`. `preserved`(본문 글자 보존·제자리 셀 값), `visible`(PDF 화면에 보이는 값), `hidden_layer`, `csv_grid`, `chart_values`. 독립 검증 항목(아래)에는 `target`·`agreed`·`conflict`·`unverified`·`excluded`의 수와 `shares`(파서와 함께 쓰는 근거)가 더 있다.

### 독립 검증 (`app/witness/`, 2026-12-27)

파서와 원본 글자는 같은 읽기 함수를 쓴다. 그 함수가 틀리면 둘이 함께 틀려 대조가 아무것도 짚지 못한다. 검증기는 그 함수를 부르지 않고 쪽을 그린 화소와 파일에 저장된 XML을 직접 본다. 결과는 고치지 않는다. 표·칸·표시값을 만드는 모듈을 가져오지 않는 것은 `tests/test_module_boundaries.py`가 지킨다. 압축 풀기와 관계 읽기, 색표, 글꼴 이름, 글자 좌표 같은 낮은 단계의 읽기는 함께 쓴다. 검증기가 실패하면 대조는 그대로 끝내고 `checks`에 `witness`(`unverified`)를 남긴다.

| 항목 `id` | 보는 것 | 근거 | 함께 쓰는 근거 | 어긋나면 |
|---|---|---|---|---|
| `table_grid` | 선이 있는 PDF 표의 행·열 | 글자를 지우고 다시 그린 쪽의 선 | PDF 글자의 값과 좌표 | `grid_conflict` |
| `table_place` | 선이 없는 PDF 표와, 결과가 선과 다르게 나눈 칸: 결과의 행이 화면에서 한 줄에 있는지, 같은 열의 값이 위아래 행과 같은 자리에 있는지, 행을 그려진 횟수보다 여러 번 적었는지. 줄과 열을 맞춘 표를 글줄로 적은 곳 | 쪽 그림에 자국이 있는 글자의 자리 | PDF 글자의 값과 좌표 | `grid_conflict`, `table_layout`(글줄로 적은 표) |
| `drawn_text` | 결과에 있는 글이 화면에 있는지, 화면에 있는 글이 결과에서 빠졌거나 횟수가 모자란지 | 쪽 그림의 글자 자국 | PDF 글자의 값과 좌표 | `not_drawn`, `drawn_missing` |
| `result_values` | 결과에 적힌 수가 원본에 있는지(PDF·Word·슬라이드) | 쪽 그림에 자국이 있는 글자, 저장된 XML | PDF 글자의 값과 좌표(PDF만) | `not_drawn` |
| `reading_order` | PDF 본문의 줄이 화면에서 이어지는 차례, 단과 문단 전체의 앞뒤 | 쪽 그림에 자국이 있는 글자의 자리 | PDF 글자의 값과 좌표 | `reading_order` |
| `digit_shape` | 숫자의 모양과 글자 층의 값 | 쪽 그림의 숫자 모양 | — | `digit_shape` |
| `glyph_shape` | 한글·영문의 모양과 글자 층의 값(글꼴마다) | 쪽 그림의 글자 모양 | — | `glyph_shape` |
| `scan_digits` | 모델이 읽은 쪽의 수(두 자리 이상) | 쪽 그림의 숫자 모양. 같은 문서에서 모델이 읽은 다른 숫자들의 모양과 견준다 | — | `digit_shape` |
| `scan_volume` | 모델이 읽은 쪽(스캔, 깨진 글자 층)의 글 분량 | 쪽 그림에서 글줄로 보이는 자리의 넓이 | — | `scan_volume` |
| `scan_cells` | 스캔 표의 빈칸 위치가 결과와 맞는지 | 쪽 그림의 선과 칸 안의 글자 자국 | — | `scan_cell` |
| `raw_cells` | 저장된 칸의 값, 바탕색과 같은 글자 | 보정하기 전 통합문서의 XML | — | `cell_missing`, `cell_unseen` |
| `shown_numbers` | 수의 자릿수·부호·백분율·단위 | 저장된 값과 표시 형식 코드 | — | `cell_value` |
| `cell_texts` | 글자 칸의 글 | 보정하기 전 통합문서의 XML | — | `cell_value` |
| `raw_tables` | Word·슬라이드 표의 행·열(DOCX·DOCM·PPTX·PPTM) | 저장된 XML | — | `grid_conflict` |
| `raw_words` | Word·슬라이드에 저장된 글이 결과에 있는지와 횟수 | 저장된 XML | — | `part_missing` |
| `paragraph_values` | Word·슬라이드의 두 항목이 수를 맞바꿨는지 | 표 밖에 저장된 문단의 수와 앞뒤 글 | — | `value_swapped` |

- 수는 `target = agreed + conflict + unverified + excluded`다. 보지 못한 것은 이유와 함께 `unverified`로 세고 일치에 넣지 않는다. `excluded`는 파싱 설정에 따라 뺀 것이다. 여러 항목을 한 점수로 합치지 않는다.
- `unverified`로 세는 것: 짝이 되는 결과 행이나 화면의 자리를 하나로 정하지 못한 칸, 옆으로·거꾸로 쓴 글, 400쪽을 넘는 PDF의 뒤쪽, 이 PC에 없는 글꼴로 쓴 글, 견줄 글꼴이 없는 PC의 한글 모양, 쓰인 글자가 적은 글꼴, 모델이 읽지 않은 스캔·깨진 쪽. 확인 못 함은 의심점이나 판정 상태를 만들지 않는다.
- 표 항목은 결과에 표로 나온 칸과 화면에 선이 있는 표를 센다. 선 없는 표를 파서가 글줄로 적은 것은, 세 줄·세 열 이상이 줄을 맞춘 곳만 `table_place`의 충돌로 센다. 그보다 작은 표를 글줄로 적으면 어느 수에도 들지 않는다.
- 한글 모양은 이 PC에 설치된 한글 글꼴(맑은 고딕, Apple SD Gothic Neo 등)로 그려 견준다. 글자 하나가 아니라 글꼴의 문자 대응이 통째로 틀렸는지를 본다.
- `scan_volume`은 분량이 추정의 절반에 못 미치는 쪽만 알린다. `scan_digits`는 자릿수가 같고 한 자리의 모양만 다른 수를 알린다. 기준 모양을 그 문서의 숫자로 만들므로, 모델이 늘 똑같이 잘못 읽는 숫자와 숫자가 적은 문서는 가리지 못한다. 숨은 글자 층은 판정 이유로 따로 알린다.
- `scan_cells`는 결과에 표로 남은 칸을 빈칸까지 센다. 쪽 그림과 결과에 표가 하나씩 있고 3행 이상, 4,000칸 이하이며 병합 없이 행·열 수가 같아야 한다. 선이 불분명하거나 자국을 기호·바탕과 구별하기 어려우면 확인 못 함으로 센다. 어긋난 칸마다 원본 위치(`bbox`)와 결과 줄을 남긴다. 일치는 글자 자국의 유무만 뜻한다. 스캔의 한글·영문과 칸 안의 값은 사람이 확인한다.
- `shown_numbers`는 필수 자릿수만 지정한 단일 서식(예: `00000`, `#,##0.00`, `0.00%`, `0.0 "bar"`)에서 저장값으로 표시값을 다시 계산해 결과 표의 같은 주소와 견준다. 위치가 불명확하면 확인 못 함이다. 날짜처럼 번호만으로 표시값을 검증할 수 없는 서식은 확인 못 함으로 센다. 나머지 서식은 대조 기준의 수와 반올림 범위·부호를 견준다. `cell_texts`도 대조 기준의 글과 견준다.
- `paragraph_values`는 앞에 항목명이 있고 수가 하나인 문단을 Word 본문 또는 같은 슬라이드 안에서 결과 줄과 짝짓는다. 앞뒤 글이 반복되거나 숨김·변경 추적 등으로 불확실하면 확인 못 함이다. 서로 바뀐 한 쌍을 특정하면 두 줄을 높음으로 알린다.
- 기존 대조가 같은 줄에서 이미 알린 글은 의심점으로 되풀이하지 않는다. 수에는 그대로 남으므로 `conflict`가 의심점 수보다 많을 수 있다.
- 숫자가 든 자리의 충돌, `not_drawn`의 수, 숫자·글자 모양의 충돌은 높음이다. 나머지는 중간이다(보이지 않는 셀 값, 읽는 순서, 스캔 분량은 중간).

### 판정 근거 `evidence`(실행마다)

- **CSV**(`app/adapters/text.py`): `{kind:"csv", encoding, encoding_basis: bom|utf-8|ascii|cp949|declared, encoding_certain, delimiter, delimiter_basis: sniffed|declared, delimiter_certain, delimiter_candidates:[{delimiter, width, share, rows}], delimiter_alternatives, records, width, row_widths:[[열 수, 연속 행 수]…], row_widths_complete, ragged_rows, layout:{header_line:1, separator_line:2, first_record_line:3}}`. 구분자를 고르는 규칙은 예전과 같고(쉼표 우선), 다른 구분자로도 열 수가 일관되면(예: 세미콜론 구분 + 쉼표 소수점) `delimiter_certain: false`. CP949는 UTF-8이 아니어서 고른 추정이라 `encoding_certain: false`. 둘 다 원천 계약(`process`의 바디)으로 지정하면 확정된다. TXT·MD·LOG도 `{kind:"text", encoding…}`.
- **PDF**(`pdf-text`): `{kind:"pdf", pages, model_tables?:{쪽:[{xs, ys, spans:[[행, 열, 행 수, 열 수]]}]}, model_checks?:{쪽:{same?, used?, differs?, unread?, large?, tables?:[{bbox, row, cell, seen}]}}(`pdf_model_tables=ask`로 물은 표의 수와, 모델과 달라 사람이 볼 표)(모델이 줄과 칸을 나눈 표의 경계. 원본 글자도 이 경계로 읽는다, 2026-12-23), reordered_pages, blank_pages?(그려진 것이 하나도 없는 쪽, 2026-12-23), hidden_layer_pages, hidden_regions:{쪽:[{bbox, text, numbers, chars}]}}`.
- **EML**: `{kind:"eml", bodies, attachments, nested, inline_images}`.

### CSV 주소별 양방향 대조(통과 후보 기준)

원본 레코드를 **실행에 기록된 인코딩·구분자**로 다시 읽고(빈 칸 포함), 결과 Markdown 표를 콘솔 writer의 문법(`\\`·`\|`·`<br>`·문자 참조, 2026-12-11부터 writer는 되돌릴 때 바뀌는 곳만 표시)으로 되돌려 행 수·열 수·모든 칸을 비교한다. 같은 앞·뒤 행은 빠르게 넘기고 차이 구간만 정렬(최대 2만 행)한다. 원본에서 출발하는 예전 대조가 놓치던 같은 행 두 칸 맞바꿈, 빈 칸에 생긴 값, 결과에만 있는 행·중복 행을 잡는다. 통과 후보 조건: 실행에 근거가 있고, 구분자·인코딩이 확정되고, 열 수가 모자란 레코드(빈 줄 포함, `x`와 `x,`가 같은 Markdown이 됨)가 없고, 원본 전체를 대조함. 의심점이 있으면 조건과 별개로 검수 필요다.

### PDF 보이지 않는 글자 층·통합문서 차트

- `app/pdf_layers.py`: 쪽마다 글자 객체의 렌더 모드와 그림 상자를 같은 좌표(회전 전 PDF 사용자 공간)에서 보고, 그림과 절반 이상 겹치는 렌더 모드 3 글자를 '그림 위 숨은 층'으로 묶는다. 판정 가능한 글자의 절반 이상이면 쪽 `kind: hidden_text`. 숨은 층은 지우지 않는다. 같은 쪽에 그림 OCR 결과(`[그림 속 글자]`)가 있으면 두 값을 대조해 다르면 `hidden_conflict`. `source-text`의 단위에 `hidden_regions`.
- `app/xlsx_charts.py`: 통합문서 → 시트 → 그리기 → 차트 관계를 따라 차트가 놓인 시트를 찾고, 계열마다 값 참조(한 행·한 열 연속 범위)의 셀 값과 차트에 저장된 표시값(`numCache`)을 점마다 비교한다. 다르면 `chart_conflict`(두 값·계열·범주·셀 주소). 캐시가 없으면 `chart_no_cache`(셀 값만 확인), 여러 영역·외부 통합문서·이름 정의는 `chart_unresolved`. 축 눈금으로 값을 추정하지 않는다. `source-text`의 차트 단위(`kind: chart`)에 `chart`.

### 양방향 대조와 사람에게 돌리는 곳 (2026-12-08, 2026-12-22 갱신)

- **대조 글(2026-12-22)**: 공백·칸 경계·꾸밈은 빼고 비교하지만 **숫자와 숫자 사이의 틈은 빈칸 하나로 남긴다**(`12 5` ≠ `125`, `1250` ≠ `12 50`). 줄이 바뀐 자리의 틈은 줄바꿈으로만 본다. 원본 줄은 더 긴 숫자·짧은 낱말의 가운데, 표 안팎에 걸친 자리, 다른 원본 줄의 일부에서는 찾은 것으로 치지 않는다. PDF 줄 끝에서 하이픈으로 끊긴 로마자 낱말은 이어 읽는다.
- **값의 자리(2026-12-22)**: 결과 글자는 원본 글 하나만 설명한다. 두 행·두 문장의 값이 서로 바뀌면 첫 칸(문장은 첫 낱말과 차례)이 같은 줄과 짝지어 줄마다 올린다. 원본 글이 결과의 다른 곳에 있다는 이유로 넘기지 않는다. 표에서 빈 칸이 밀려 값이 다른 열에 놓이면 `cell_moved`, 두 칸이 한 칸으로 합쳐지면 칸 바뀜이다(가로 병합으로 생긴 빈 칸은 제외).
- **순서(2026-12-22)**: 표 행의 순서가 원본과 다르면 표마다 한 건 `row_moved`(중간). 문단 순서는 읽는 순서대로 저장된 형식(Word·웹·메일·TXT·MD·LOG)에서만 `moved`(낮음)로 올린다. PDF와 슬라이드의 문단 순서는 보지 않는다. PDF 표의 행 순서와 칸 밀림은 원본이 칸으로 읽힌 표(`columns`)만 본다.
- **PDF 표의 칸(`table_layout`, 2026-12-23)**: `pdf-text`는 원본과 같은 글자 층을 읽어 글자가 늘 일치하므로, 칸은 글자 좌표로 따로 본다(`verify_rules/pdf_layout.py`). 여러 행이 한 행에 합쳐진 표는 높음, 칸으로 나누지 못해 줄 글자로 남은 표·한 칸에 떨어진 값이 나란히 든 열·표 바로 옆에 남은 줄은 중간이고 표마다 한 건이다. 이 방법이 생기기 전 실행의 뭉친 표도 알리며, 다시 파싱하면 나뉘는 표는 문구에 적는다. 정렬로 읽은 표가 맞다는 보증은 아니다(`shared_layer`는 그대로). 분자가 여러 줄이거나 분모의 자리가 분명하지 않은 분수와 행렬처럼 한 줄로 적지 못한 식은 `formula_layout`(중간)으로 알린다(2026-12-26). 글 없이 색으로만 표시한 칸이 든 표도 `table_layout`(중간)이다. 도식·그래프 안에 조각으로 남은 글은 쪽마다 하나 `drawing_layout`(중간)으로 알리고, 그 쪽의 화살표를 모두 이어 적었으면 알리지 않는다.
- **머리말·꼬리말(2026-12-22)**: 쪽의 위·아래 끝에서 되풀이되는 줄은 숫자가 늘 같거나 쪽 번호를 따라갈 때만 머리말·꼬리말이다. 숫자만 다른 표 행은 본문으로 대조한다. 결과에 남은 머리말은 원본에 없는 글로 올리지 않는다.
- **결과에만 있는 글(`added`)**: 원본 줄을 결과에서 찾을 때마다 그 결과 글자를 '원본으로 설명됨'으로 표시하고, 끝에 설명되지 않은 조각을 올린다. 원본 낱말에 붙은 조각(`적합` → `부적합`, `0.5` → `0.51`)은 그 낱말이 바뀐 것이고, 떨어진 조각은 숫자·판정어·기호이거나 한글 두 글자·로마자 세 글자 이상일 때만 올린다. 콘솔 이름표(`[양식 입력값]`, `발표자 메모(슬라이드 N):`, `글상자 B8:`, 차트 종류 줄, 메일 헤더·첨부 표)와 목록 자동 번호, 순서·줄바꿈만 다른 글은 빼고, XLSX·CSV는 칸 대조가 따로 본다.
- **표 행**: `source-text` 줄에 `columns`(칸 글 목록, 2026-12-08)가 있으면(DOCX·PPTX·HTML·MD 표 행, PPTX 차트 점, 메일 헤더 `보낸 사람 | 값`·첨부·본문 그림 행) 결과 표 행과 칸 단위로 맞춰 칸 값 바뀜·빠짐·덧붙음·자리 바뀜(`cell_swapped`)을 올린다. DOCX·PPTX 세로 병합과 HTML `rowspan`은 원본도 파서처럼 이어지는 행마다 값을 반복한다(가로 병합·`colspan`은 한 번).
- **심각도**: 판정어(`적합`·`부적합`·`PASS`·`FAIL`·`이하`·`미만`·`상한`·`하한`·`금지`·`허용` 등, 한 글자 낱말은 낱말 전체가 같을 때만), 숫자 바로 뒤 단위, 숫자 앞 부호·부등호가 바뀌면 높음. 부정하는 말이 한쪽에만 있거나(`사용하지 않는다` → `사용한다`) 반대말로 바뀌어도(`전에` → `후에`, `냉장` → `냉동`) 높음(2026-12-22). 각주 번호가 보통 숫자로 바뀐 것과 CSV에서 띄어쓰기·줄바꿈만 다른 칸은 낮음. 천 단위 쉼표는 같은 숫자로 본다(글 문서·XLSX 칸, CSV는 칸 문자열 그대로).
- **XLSX**: 제자리에 있는 옆 칸의 같은 값은 이 칸의 근거로 쓰지 않는다(반복 측정값 하나만 바뀐 것). 두 칸이 서로 바뀌거나 일부만 옮겨 가면 칸 값과 같은 심각도, 행 전체가 같은 만큼 밀리면 낮음(2026-12-22). 원본보다 많이 나오는 행·줄과 원본 글자의 일부로 지어낸 행은 `added`. 제자리 칸이 원본 값 + 다른 글이면 `cell_changed`(같은 행 옆 칸 값이 합쳐진 것은 뺌), 원본에서 빈 칸인데 결과 값이 있으면 `cell_added`(위 칸 값의 반복=세로 병합은 뺌), 원본 행과 맞추지 않은 시트 줄(차트 데이터 표·차트 제목·글상자)은 원본 차트 값·제목·셀 값으로 설명되는지 본다(`chart_table`·`added`).
- **줄 앞 글머리 기호와 목록 번호**(2026-12-08): 줄 앞 글머리 기호(●·○·■·□·▪·•·◦·➢·▶ 등, 여러 개, 기울임·굵게 표시 안쪽 포함)는 원본·결과에서 같은 규칙으로 걷는다. 글 문서 표 행(`columns`가 있는 원본 줄)은 양쪽 다 걷지 않는다. 뜻이 있는 ✓·✗·※와 줄 가운데 기호는 그대로 비교한다. 번호 매기기 서식이 만든 줄 앞 표시(`1.`·`(1)`·`1.2.`·`제1조`·`①`·`⑴`·`I.`·`a)`·`(가)`, 기호를 붙인 `→1.`, 한글 번호 `ㄱ.`·`십일.`·`일영.`·`스물하나.`·`제가항`·`가.1.`, 한자 수 `一、`·전각 `１．`)는 원본 XML에 글자로 없으므로 결과에만 있는 글·숫자로 세지 않는다. 번호 한 자리 규칙은 `textnorm.LIST_NUMERAL` 하나이고 청킹·화면이 같은 글을 사본으로 든다(시험이 대조).
- **XLSX·XLSM 그림 주소**는 시트 영역에 그림 표시가 있고 표 밖 단독 줄의 `[그림 B6]` 주소가 단일 칸 위치와 일치할 때만 그 줄을 추가 글 검사에서 뺀다. 주소 불일치·뒤에 붙은 값은 대조하고 그림 미인식 확인은 유지한다.
- **XLSX 시트 영역**(2026-12-08): 위치 없는 결과 줄(차트 제목·데이터 표 등)은 앞의 `## 시트: <이름>` 제목이 가리키는 시트 원본과만 대조한다. 칸 의심점의 문구와 `result_hit`는 대조 키가 아니라 결과 칸에 보이는 글이다. 칸 안 그림(Excel 365 '셀에 배치', IMAGE 함수)의 저장값 `#VALUE!`는 원본 글자에 넣지 않고 그 그림은 원본 인벤토리의 그림으로 센다. 결과에는 그 칸에 `[그림 B2]`를 남기고 OCR을 적용하면 그 자리를 `[그림 OCR] 읽은 글`로 바꾼다(2026-12-22). OCR 없이 넘어가면 칸마다 `image_unread`. 경고 `cell-pic`(그림인 칸 주소, 이 기능이 없는 Excel에서는 `#UNKNOWN!`으로 보임)·`cell-pic-url`(파일에 웹 주소만 있어 읽지 못함).
- **사람에게 돌리는 곳**: 그림 OCR을 적용하지 않은 결과의 그림 자리(`<!-- image -->`, 차트 그림은 빼고 문서당 30곳)와 PDF 쪽 넓이 10% 이상 그림(`source-text` 단위의 `pictures`, 그 쪽의 OCR 표시와 실행 `evidence.picture_ocr`가 없거나, 글을 얻은 그림별 기록 수가 큰 그림 수보다 적을 때)은 `image_unread`(중간). OCR을 보낸 Office 문서는 실행 근거 `evidence.office_ocr`(`{attempted, recognized, empty, failed, left}`: 보냄·글 얻음·글자 없음·실패·보내지 못함)로 본다. 글자가 없던 그림은 읽은 것이고, 실패했거나 보내지 못한 그림이 있을 때만 문서에 한 건이다(2026-12-22. 그 전 실행은 근거가 없어 전처럼 OCR 표시로 본다). 메일 `multipart/alternative`에서 텍스트 본문을 결과로 냈을 때 HTML 본문에만 있는 줄(원본의 따로 읽은 HTML 기준)은 `source-text`의 `kind: alternative` 단위로 읽고, 결과에 없으면 `alternative_only`(숫자가 있으면 높음). HTML을 냈을 때 텍스트 본문에만 있는 줄은 숨김 단위(`key: plain-alternative`, `kind: hidden`)로 읽어 판정 근거 `hidden_excluded`로 알린다. 메일 본문 그림(`## 본문 그림` 표의 행)은 텍스트 본문을 냈어도 메일 프로그램이 보여 주므로 모두 `image_unread`. 숨긴 단위가 보이는 단위와 거의 같으면(초안 슬라이드) 보이는 단위에 없는 줄이 결과에 그대로 있는지로 넣었는지 판단한다. MD·TXT 원본의 표 행은 결과 줄처럼 링크·강조 표시를 걷고 대조한다. HTML `<details>`는 닫혀 있어도 본문을 남긴다(펼치면 보이는 글).

### 파싱 설정 (2026-12-08, 사용자 결정)

문서마다 답이 갈릴 수 있는 처리를 한 목록(`app/parse_policy.py` `POLICIES`)에 모았다. 화면 **설정 › 파싱 설정**에서 기본값을 고르고, 문서 상세 자동 대조 칸의 '파싱 옵션'에서 한 문서만 다르게 고른다. 값 순서: 문서별 옵션 > 화면 저장값(`settings/parsing.json`) > `.env`(`DOCOPS_<항목 대문자>`, 예 `DOCOPS_PPTX_NOTES=exclude`) > 추천 기본값. 값은 **처리를 접수할 때** 한 번 정해 그 실행에 묶는다(2026-12-10, `app/run_plan.py`의 `RunPlan`): 대기하는 동안 설정 화면에서 바꿔도 이미 접수한 처리는 접수한 때의 값으로 파싱한다. 실행마다 쓴 값을 `evidence.policies`에 남기고, 자동 대조는 그 값으로 원본 글자를 읽는다(`run_plan.source_dialect`). 항목이 생기기 전 실행은 `legacy` 값으로 읽는다.

| 항목 | 형식 | 값 (추천 기본값 굵게) | 원본 글자도 따름 | 그 전 실행(legacy) |
|---|---|---|---|---|
| `xlsx_hidden` | XLSX·XLSM·XLS | **`exclude`** 숨긴 행·열 빼기 · `include` | ○ (`evidence.hidden`) | `include` |
| `xlsx_screened` | XLSX·XLSM·XLS | **`include`** 필터·그룹 접기로 가려진 행·열도 데이터로 · `exclude` 저장된 화면에 보이는 칸만 | ○ | `include` |
| `xlsx_hidden_sheets` | XLSX·XLSM·XLS | **`exclude`** 숨긴 시트(매우 숨김 포함) 빼기, 이름은 `evidence.hidden_sheets` · `include` 사본에서 숨김 표시를 지워 파서가 읽게 | ○ | `exclude` |
| `pptx_hidden_slides` | PPTX·PPT | **`exclude`** 숨긴 슬라이드와 그 메모·그림(OCR로 보내지 않음) 빼기 · `include` 사본에서 `show="0"`을 지워 본문·메모 넣기 | ○ | `exclude` |
| `pptx_covered` | PPTX·PPT | **`exclude`** 뒤에 그린 불투명 도형·그림에 가린 글과 숨긴 도형 빼기(경고, `evidence.covered`) · `include` | ○ | `exclude` |
| `pdf_covered` | PDF | **`exclude`** 덮개(상자)로 가린 글자 빼기(경고, `evidence.removed`) · `include` | ○ | `exclude` |
| `pdf_unseen` (2026-12-26) | PDF | **`exclude`** 투명하거나 바탕과 같은 색이라 화면에 자국이 없는 글자 빼기(경고, `evidence.removed`의 `unseen`). 스캔 그림 위의 투명한 글자 층은 빼지 않는다. 다른 글이 하나도 없는 문서는 빼지 않고 넣고 `evidence.unseen_kept`와 `hidden_layer` 의심점(값이 있으면 높음)을 남긴다 · `include` | ○ | `include` |
| `pdf_cropped` | PDF | **`exclude`** CropBox 밖 글자 빼기 · `include`(글자 층 파서 `pdf-text` 경로. Docling PDF 모델 경로는 Docling이 범위를 정한다) | ○ | `exclude` |
| `pdf_tables` (2026-12-22) | PDF | **`cells`** 괘선으로 그린 표를 칸으로 읽기(글자 층 파서 `pdf-text` 경로) · `lines` 쪽에 적힌 줄 순서대로 | ○ | `lines` |
| `pdf_aligned_tables` (2026-12-23) | PDF | **`cells`** 선이 없거나 일부만 있는 표를 글자가 놓인 자리로 나누기, 저장 순서가 뒤집힌 쪽을 화면 순서로 읽기(글자 층 파서 `pdf-text` 경로) · `lines` 괘선이 있는 표만 칸으로. `pdf_tables=lines`면 쓰지 않는다 | ○ | `lines` |
| `pdf_model_tables` (2026-12-27, 기본 켬 2026-12-28) | PDF | `leave` 규칙으로 나눈 칸을 그대로 쓰기 · **`ask`** 쪽 그림으로 확인하지 못했거나 어긋난 표를 연결한 OCR 모델에 보이고, 모델대로 나눈 표가 화면과 더 잘 맞을 때만 바꾸기(글자는 PDF에 저장된 것, 글자 층 파서 `pdf-text` 경로). 다르기만 하면 결과를 두고 `table_layout`(중간)으로 알린다. 칸 안에 표가 든 표, 450칸이 넘는 표, 쪽마다 되풀이하는 머리글 표의 둘째부터는 묻지 않는다. OCR 모델을 연결하지 않았으면 묻지 않는다 | — | `leave` |
| `docx_hidden_text` | DOCX·DOCM·DOC·RTF | **`exclude`** 숨김 서식(`w:vanish`) 글자 빼기 · `include` 사본에서 숨김 표시를 지워 넣기 | ○ | `exclude` |
| `docx_changes` | DOCX·DOCM·DOC·RTF | **`final`** 변경 추적을 받아들인 최종본 · `original` 사본에서 삽입을 지우고 삭제를 되살린 변경 전 글 | ○ | `final` |
| `docx_comments` | DOCX·DOCM·DOC·RTF | **`include`** 메모(댓글)를 본문 뒤 `## Word 메모 N개` 아래 `> 메모 N(작성자): 글`로 · `exclude` | ○ (단위 `comments`) | `exclude` |
| `pptx_comments` (2026-12-22) | PPTX·PPT | **`include`** 슬라이드 댓글과 답글을 `> 댓글(슬라이드 N, 작성자):`로 · `exclude` | ○ | `exclude` |
| `xlsx_comments` (2026-12-22) | XLSX·XLSM·XLS | **`include`** 셀 메모와 스레드 댓글을 시트 끝에 `> 셀 메모 D3(작성자):`로 · `exclude` | ○ | `exclude` |
| `pptx_notes` | PPTX·PPT | **`include`** 발표자 메모를 `> 발표자 메모(슬라이드 N):`로 · `exclude` | ○ | `include` |
| `html_details` | HTM·HTML·MHT | **`keep`** 닫힌 `<details>` 본문 넣기 · `drop` 요약 줄만(경고) | ○ | `keep` |
| `mail_body` | EML·MSG | **`auto`** HTML에만 있는 글이 있으면 HTML, 같으면 텍스트 · `html` · `plain`(내지 않은 본문은 숨김 단위·`alternative_only`) | ○ | `plain` |
| `attached_files` (2026-12-27) | EML·MSG·ZIP | **`read`** 메일 첨부와 ZIP 속 파일을 꺼내 별도 문서로 등록하고 이어서 파싱(ZIP은 한 겹만, 아래 '안에 든 파일') · `list` 이름과 이유만 남기기(판정 불가) | — | `list` |
| `image_description` | PDF·Office·이미지 | **`diagram`**(2026-12-22) 도식의 연결만: 문서 속 그림과 그림 파일의 글자를 읽는 호출에서 상자 사이의 연결도 묻고, 양 끝 글자가 읽은 글자에 있는 연결이 둘 이상일 때만 `[그림 설명 · 모델 생성] 도식 연결: A → B / …`로. 범용 비전 모델일 때만 묻고 쪽 전체 스캔·TIFF에는 묻지 않는다 · `off` 그림 속 글자만 · `on` 그림마다 한 번 더 물어 설명을 넣기. `.env`의 `0`은 고르지 않은 것으로, `1`은 `on`으로 본다 | — | `off` |
| `office_unseen` (2026-12-26) | DOCX·DOCM·DOC·PPTX·PPT·XLSX·XLSM·XLS | **`exclude`** 글자색이 바탕과 같아 보이지 않는 글 빼기(경고, `evidence.unseen`에 앞 50곳과 `unseen_total`). 바탕을 정할 수 없는 글(그림·도형 위, 표 스타일이나 조건부 서식이 칠하는 칸, 글상자, 다른 색 바탕의 Word 쪽)은 남긴다. 파서와 원본 글자가 같은 사본(`app/unseen_office.py`)을 읽는다 · `include` | ○ | `include` |
| `symbol_forms` (2026-12-11) | 글자를 내는 모든 형식 | **`unify`** 모양만 다르고 뜻이 같은 글자를 대표 글자로(➔·➡·⇨ → `→`, 전각 영숫자 → 반각, ㎖·㎎·℃ → `mL`·`mg`·`°C`, µ → μ, Ⅳ → IV, 대시·따옴표·물결·가운뎃점 변형, 특수 공백 → 공백, 보이지 않는 서식 글자(폭 없는 공백·BOM·숨은 붙임표·방향 표시·이모지 모양 선택자) 빼기. 뜻이 다른 ☑·☒·☐, ●·○·◎·◉, ✓·✗·×, ≤·<, →·⇒, ①, ², ′·″, ≒·≈는 그대로, Markdown 문법이 되는 전각 ｜＃＊＿｀＼도 그대로. 표 `app/textnorm.SAME_FORMS`) · `keep` 원문 글자 그대로 | ○ (줄·표 칸·셀 값과 후보·CSV 레코드) | `keep` |

글자 정리(2026-12-11): `symbol_forms`는 파서마다가 아니라 엔진(`app/parsing.ParseEngine.convert`)이 저장 직전 결과 전체에 적용한다(큰 텍스트·CSV를 바로 쓰는 경로는 쓰는 조각마다). 줄 수는 바뀌지 않고 줄 안 위치(`start_offset`·`end_offset`, UTF-16)는 바뀐 글자 수만큼 옮긴다. 설정과 관계없이 늘 하는 것: Docling 결과는 `<`·`>`·`&`를 문자 참조(`&lt;`)로, `_`를 `\_`로 바꾸지 않는다(`MarkdownParams`·`export_to_markdown`의 `escape_html`·`escape_underscores` 끔, 위치 계산 조각도 같은 설정). CSV 표 칸은 되돌릴 때 글자가 바뀌는 곳만 표시한다(칸 나눔 `|`와 그 바로 앞 `\`, 글자 `<br>` → `&lt;br>`, 참조로 읽히는 `&copy`·`&#39;` → `&amp;…`; 그 밖의 `&`·`<`·`>`·`\`는 그대로). PDF 글자 층의 기호 글꼴(Symbol·Wingdings 1~3·Webdings) 글자는 글자마다 그린 글꼴을 보고 Office와 같은 표로 바꾼다(`pdf_layers.symbol_chars`, 사설 영역에서 표에 없는 글자는 `[기호]`, 원본 글자도 같은 함수). 글자 층이 깨진 PDF 쪽(글자 파서 경로 `pdf-text`)은 OCR 모델이 연결돼 있으면 쪽 그림을 읽은 글로 바꾸고 `evidence.garbled_read`와 `ocr-read` 경고에 남긴다(원본 글자는 여전히 깨진 단위라 사람 확인).

'넣기'인 숨긴 시트·숨긴 슬라이드·Word 숨김 글자·변경 전 글은 임시 사본에서 그 표시만 지워 파서에 넘긴다(`app/fidelity/reveal.py`, 원본 파일은 그대로, 결과 경고에 몇 곳인지 남김). 원본 글자는 원본 파일을 따로 읽으면서 같은 값을 따른다. HTML의 숨긴 요소(`hidden`·`display:none`)는 화면에 없는 글이라 항목이 아니다(늘 뺀다).

통합문서의 세 항목(`xlsx_hidden`·`xlsx_screened`·`xlsx_hidden_sheets`)은 표 칸뿐 아니라 **보충 추출**(계산값이 저장되지 않은 수식의 원문, 셀 위 글상자·그림)과 시트 끝 '어느 표에도 들지 않은 칸' 줄에도 같은 행·열·시트 집합으로 적용된다(2026-12-10). 결과에서 뺀 행·열·시트의 수식 원문·글상자는 결과 본문·청크에 나오지 않고, 넣은 숨긴 시트의 수식은 계산하지 않은 저장된 수식 원문(`=900+31`)으로 보충 추출에 들어간다. 보충 판독(`fidelity.probe`)은 실행에 넘긴 옵션을 그대로 받고, 파서는 파서 입력에서 숨긴 시트(Docling이 내지 않는 시트) 위의 글상자·체크박스를 넣지 않는다. 숨긴 시트 이름은 정책과 관계없이 판정 근거(`fidelity` `hidden_sheets`)에 남는다.

### 표 안의 목록과 칸 경계

- Word 본문과 표의 목록이 같은 번호 정의를 쓰면 번호는 이어 세고 표 안의 항목은 해당 칸에만 넣는다. 원본 XML에서 한 칸의 문단 모두에 직접 번호가 지정된 경우를 기록한다. 원본과 결과의 표 행 수·해당 열 수가 일치하고 각 칸의 값과 각 번호 뒤 문단 내용이 일치하는 행만 자동 번호를 대조에서 제외한다. 결과 원문에는 번호를 남긴다. 번호 자체의 정확성은 자동으로 확정하지 않는다.
- Word·PowerPoint·웹 표에서 행 전체를 붙인 글이 같아도 비지 않은 칸을 순서대로 대조한다. 칸 경계가 이동하면 `changed`로 짚는다. 병합 때문에 생기는 빈 칸과 원본 칸에 세로선 문자가 있는 경우에는 이 추가 비교를 생략한다.

### 번호가 있는 두 단과 표 머리글

- `pdf-text`는 연속 절의 번호 문단이 역순으로 저장되어 있고 두 단의 좌표가 분리된 경우에만 왼쪽부터 이어 쓴다. 양쪽 모두 소번호가 1부터 두 개 이상 이어지고, 줄이 위에서 아래로 내려가고, 양쪽 시작·끝 높이가 비슷해야 한다. 회전·가림 제거·숨은 층이나 글자 인덱스 불일치가 있으면 순서를 유지한다. 바꾼 쪽을 경고와 `evidence.reordered_pages`에 남긴다. 대조용 글자 층은 저장 순서로 독립적으로 읽는다. 읽기 순서 보증은 없다.
- HTML·HTM·MHT·MHTML 표의 여러 줄 머리글은 첫 행 다음에 Markdown 구분선을 두고 나머지 머리글을 줄마다 보존한다. 가로 병합은 한 칸에 쓰고 세로 병합은 각 행에 반복한다. 자동 대조는 HTML 원본의 각 행을 별도로 읽는다.

### PDF 네이티브 호출 직렬화

pypdfium2는 한 프로세스의 여러 스레드에서 동시에 부르면 안 된다. PDF 파싱(Docling PDF 경로·`pdf-text`)과 원본 읽기(`source-text`·자동 대조)는 `app/pdf_layers.PDFIUM` 잠금 안에서 한다. 큰 PDF를 파싱하는 동안 다른 PDF의 원본 읽기는 기다린다(자동 대조는 파싱 직후 같은 작업자가 계산해 두므로 화면 조회는 대개 원장만 읽는다). 파서 프로세스마다 잠금이 따로라 함께 파싱하는 문서끼리는 기다리지 않는다(2026-12-22).


### 리뷰 반영 (2026-11-27, 8건)

다른 에이전트의 반입 리뷰에서 재현된 문제를 고쳤다. 계약이 바뀐 부분만 적는다.

| 항목 | 바뀐 계약 |
|---|---|
| 규칙 키 | 원장의 `rule_version`은 `verify-2027.01.01+<지문 10자>`다. 지문은 대조·원본 읽기 모듈(`qc._RULE_MODULES`: `qc.py`·`verify.py`·`source_text.py`·`pdf_layers.py`·`xlsx_charts.py`·`textnorm.py`·`msg.py`·`cfb.py`·`adapters/text.py`·`adapters/eml.py`·`adapters/html.py`·`fidelity/probe.py`·`fidelity/report.py`·`format_gate.py`·`verify_rules/*.py` 등)의 실행 구조(2026-11-28부터 docstring을 뺀 AST, 주석·docstring만 바꾸면 같은 키)와 `pypdfium2`·`openpyxl`·`docling` 버전, Python 버전이다. 이름만 쓰던 첫 커밋은 규칙이 바뀌어도 같은 이름이라 옛 원장(의심점 0)을 계속 썼다. |
| 다시 대조 | 서버가 시작할 때 현재 키의 원장이 없는 **최신 성공 실행**을 백그라운드에서 다시 대조한다(`DOCOPS_QC_REVERIFY`, 기본 켬, 원본만 다시 읽음). 사용자가 요청한 파싱이 대기·진행 중이면 문서 사이에서 기다렸다가 이어 간다. 작업자 수만큼 함께 돈다(2026-12-22). 그 사이 조회하면 그 자리에서 계산한다. 이전 키의 원장 행과 검수 요청(V번호·판정·메모·근거)은 지우지 않는다. `verify` 응답에 `rule_history`(같은 실행의 이전 원장: 규칙·의심점 수·시각)와 막지 않는 이유 `rules_changed`. `qc-summary`에 `qc_stale`(이전 규칙 원장만 있는 실행)·`reverify:{state, total, stale, done, failed, rule_version}`. 목록의 `qc.label`은 '규칙 변경 · 다시 대조 대기'. |
| 상세 없는 차이 | 단위별 상세 상한(CSV 200행·글·셀 40곳·결과에만 있는 숫자 8·깨진 글자 5·그림 OCR 줄 10)을 없앴다. 찾은 차이는 모두 의심점이다. 전체 상한 2만 곳을 넘으면 우선순위 순으로 남기고 나머지를 `omitted`로 세며(`findings_capped`, 막음), `gate.unresolved`에 더하고 이유 `findings_omitted`를 단다. 앞의 지점을 모두 '맞음'으로 해도 통과 후보가 되지 않는다. |
| 칸 단위 의심점 | CSV·XLSX의 바뀐·빠진·생긴 칸은 **칸마다** 의심점 하나다(두 칸 맞바꿈은 그 쌍 하나, 행 순서·행 빠짐·결과에만 있는 행은 행 하나, XLSX 열 밀림은 행 하나). 한 행을 묶으면 공백 차이만 보고 '맞음'을 눌러 같은 행의 수치 오류까지 해결될 수 있었다. |
| 청크의 판정 | 청크 `qc`는 원장 의심점 중 '맞음'이 아닌 것과 의심점 없이 올린 검수 요청(결과 줄이 있고 '맞음'이 아닌 것)이다. 항목마다 `review:{id, status, comment, origin, page, sheet, cell, line, decided_at}`(없으면 `null`). 청크 `qc_counts:{wrong, unclear, open}`, 표시 `confirmed-wrong`(틀림 확인)·`unverified`(보류·확인 전·판정 없음). `source.qc`에 `wrong`·`unclear`. 순서는 틀림 → 보류 → 확인 전 → 판정 없음. |
| CSV 구분자 | 고른 구분자로는 대부분의 행이 한 칸인데 다른 후보(`\|` 등)가 표본 행의 80% 이상을 여러 칸으로 나누면 열 수가 들쭉날쭉해도 '확정 아님'이다(`delimiter_candidates[].multi`). 사유 문장은 후보마다 일관된 열 수 또는 나뉘는 비율을 말한다. 정상 1열 CSV는 확정이다. |
| PDF 숨은 층 ↔ 그림 OCR | `pdf-text` 실행 근거에 그림마다 `picture_ocr:{쪽:[{bbox(PDF 좌표), text}]}`. 숨은 층 묶음은 상자가 겹치는(IoU ≥ 0.5) 같은 그림의 OCR과만 짝짓고(근거가 없으면 그 쪽에 묶음·OCR이 하나씩일 때만), **항목·값·단위**를 한 벌로 비교한다(`verify_rules/hidden_layer.measure_match`). 다르면 `hidden_conflict`(항목별 `conflicts:[{label, hidden, ocr}]`), 항목 대응을 정할 수 없거나 짝이 없으면 `hidden_layer`(화면 값 미확인), 모두 같으면 의심점 없음. |
| 차트 | 계열마다 **(범주, 값)** 한 쌍으로 대조한다(셀의 범주 ↔ 차트에 저장된 범주 이름, 날짜는 일련번호 변환). 참조 셀 수와 캐시 `ptCount`·캐시에만 있는 점도 충돌로 본다. 점이 2,000개를 넘으면 앞 2,000개만 대조하고 계열 상태 `partial`, 이유 `chart_partial`(막음), 검사 항목 `2,000/2,001`. 차트 단위 `series[]`에 `points`(전체)·`checked`. |
| 목록·집계의 해결 수 | 해결 = 지금 원장에 있는 의심점(finding ID)을 가리키는 '맞음'·'틀림'(gate와 같은 기준, 검수 요청을 만든 때의 규칙 키와 무관). 목록 `qc.wrong`: 그 실행의 '틀림' 검수 요청 수. `verify?unreviewed=true`는 판정한 지점을 하위 질의로 뺀다. |
| 재처리 실패 | 지금 처리 중·실패지만 이전 성공본이 있는 문서는 목록 `qc.previous: true`, `qc.label` '이전 성공본 · …'(당시 판정은 그대로). `qc-summary`의 `parsed`·`qc_done`·`states`에 넣지 않고 `previous_results:{상태: 수}`로 따로 세며, 실패는 `not_parsed`에 오류 코드로 센다. |
| EML 그림 | 대표 본문은 하나만 내보내되 그림·첨부·첨부 메일은 모든 MIME 부분에서 센다. 결과에 `## 본문 그림 N개 (읽지 않음)` 표(위치·형식·크기·연결 cid·속한 본문: 표시한 본문 / 표시하지 않은 대체 본문), 경고에 위치. 첨부·그림 표에서 `#` 번호 열은 뺐다(원본에 없는 숫자). |


## 12. 콘솔 밖 소비자 계약 (`docops-consumer/1`, 2026-12-10)

배포 라이브러리(wheel)·파이프라인 일꾼처럼 콘솔 밖에서 파서를 부르는 쪽은 `app/consumer.py`를 쓴다. 원본 파일 하나를 콘솔과 **같은 조건**(접수 때처럼 정한 파싱 설정, 같은 파서 엔진, 결과를 저장했다가 읽는 방식, 같은 대조 규칙)으로 변환하고 자동 대조한다. SQLite·웹 계층은 쓰지 않고 `settings.work`에 임시 사본만 두었다가 지운다. 아래는 `tests/test_consumer_contract.py`가 고정한다.

**`convert(path, settings, options=None, *, name=None, verify=True, engine=None, generation=None)`** → dict. `engine`은 부르는 쪽이 프로세스에 하나 두는 `ParseEngine`이다(파서·모델을 문서마다 다시 올리지 않는다. 배포 라이브러리와 파이프라인 일꾼이 이렇게 쓴다). `generation`은 아래 지문의 세대값이다.

| 필드 | 뜻 |
|---|---|
| `contract` | `"docops-consumer/1"` |
| `status`·`error_code`·`error` | `completed`·`failed`·`unsupported`와 §4-1 코드. 콘솔 작업자와 같이 나눈다(예상하지 못한 오류는 `internal_error`, 문서 내용·예외 문구는 내보내지 않음). 크기 제한을 넘으면 `failed`·`limit_exceeded`. 읽을 수 없는 `path`는 결과가 아니라 `OSError`, 형식에 맞지 않거나 모르는 옵션은 `OptionError`(콘솔 처리 요청이 409로 거절하는 것과 같은 검증) |
| `format`·`parser`·`parser_version`·`markdown`·`locations`·`warnings`·`warning_codes`·`evidence`·`fidelity`·`ocr` | 콘솔 실행 원장에 저장했다가 읽은 값과 같다(결과 Markdown은 텍스트 모드로 읽어 줄바꿈이 `\n`으로 바뀐 것까지 같다). `name`을 주면 그 이름의 확장자로 형식을 정한다 |
| `options`·`policies` | 문서에 고른 옵션(없으면 `null`)과 이 실행이 쓴 파싱 설정(`evidence.policies`와 같은 값) |
| `recipe` | 파싱 조건 지문 `{key, inputs}`(아래) |
| `qc` | 공개 QC(아래) |

**공개 QC** `qc = {state, spots, rule_version, reasons, detail}`. `spots`가 `null`이면 '의심점 0곳'이 아니라 대조하지 못한 것이다.

| `state` | `spots` | 뜻 |
|---|---|---|
| `needs_review`·`undetermined`·`no_findings`·`pass_candidate` | 0 이상의 정수 | 대조를 마침. 콘솔 판정 상태와 같다(§11). `reasons`는 막는 이유 코드 |
| `unavailable` | `null` | 원본을 대조 기준으로 읽을 수 없음(`detail`에 사유) |
| `not_run` | `null` | 대조하지 않음: 파싱 실패·미지원, 또는 `verify=False` |
| `failed` | `null` | 대조 중 오류, 또는 대조 결과에 계약 필드(`spots_total`·`reasons`·`rule_version`)가 없음. 성공한 QC로 내보내지 않는다 |

콘솔 `verify` 응답을 받은 쪽은 `public_qc(응답)`로 같은 변환을 한다(`gate.state`·`spots_total`, 필드가 없으면 `ContractError`). 응답에는 `total`·`state` 같은 최상위 필드가 없다.

**파싱 조건 지문.** `recipe(settings, 파일 이름, options=None)`은 파싱하지 않고 지문만 낸다. `inputs = {contract, format, parser, options, settings, ocr, models, libraries, code, generation}`, `key = sha256(inputs)`.

| 입력 | 내용 |
|---|---|
| `parser` | 실제로 갈 경로(PDF 모델이 없으면 `pdf-text`) |
| `options` | 파서에 넘긴 실효 값: 문서별 > 화면 저장값 > `.env`(`DOCOPS_<항목>`) > 추천 기본값, 인코딩·구분자 |
| `settings` | 크기·행 한도, 기호·첨자 사본 보정, DRM 서명(지문) |
| `ocr` | OCR 모델을 부를 수 있는 형식(PDF·Office·SVG·이미지)만: 모델 ID·종류·방식(영역·쪽)·지시문 지문. 주소·API 키는 넣지 않는다 |
| `models` | PDF와 영역 방식 OCR: PDF·레이아웃 모델 파일의 내용 지문(크기 + 앞뒤 1 MiB). 경로는 넣지 않는다 |
| `libraries`·`code` | 파서 라이브러리 버전·Python, 파싱 경로 모듈(`parsing`·`run_plan`이 가져오는 것과 `consumer`)의 AST 지문(주석·docstring 무관). 자동 대조 규칙과 독립 검증 모듈은 `pdf_model_tables=ask`이고 OCR 모델이 연결된 PDF에만 넣는다(그때만 결과에 영향을 준다) |
| `generation` | 게이트웨이 모델처럼 revision을 알 수 없는 연결을 무효화할 값. 기본 `DOCOPS_RECIPE_GENERATION` |

**재사용 규칙.** 원본 → 파싱은 원본 바이트 SHA-256과 `recipe.key`가 모두 같을 때만 다시 쓴다. 대조 규칙이 바뀌면(`qc.rule_version`) 다시 대조한다. 파싱 → 청크·임베딩은 쓰는 파싱 결과의 내용(Markdown·위치) 지문이 같을 때만 다시 쓴다: 원본 해시·코드 버전만 비교하면 설정이 바뀐 새 파싱 결과에 이전 결과의 청크·벡터가 붙는다. 여러 형식에 한 벌의 옵션을 줄 때는 `run_plan.options_for(형식, 옵션)`으로 그 형식에 쓰는 것만 남긴다(모르는 항목·값은 `OptionError`).

## 13. 저장 청크 (2026-12-13)

문서마다 최신 성공 실행의 결과 Markdown을 저장 청크 전략으로 나눠 `documents.sqlite3`에 둔다(`app/chunk_index.py`). 전략 비교에서 가져온 결과는 초안이며 사용자가 적용한 뒤부터 검색 시험에 쓴다.

- **언제:** 백그라운드 작업 하나가 지금 전략의 묶음이 없는 최신 성공 실행을 나눈다. 파싱이 끝날 때, 서버가 시작할 때(기존 문서도 다시 파싱하지 않고 채움), 전략을 바꿀 때 깨어나고, 사용자가 요청한 파싱이 대기·진행 중이면 기다린다. 외부 호출이 없다. `DOCOPS_CHUNK_INDEX=0`이면 끄고, 문서마다 `POST …/chunks`로만 만든다.
- **전략:** 기본은 배포 파이프라인 일꾼과 같은 `{"kind": "element", "params": {"unit": "tokens", "size": 400}}`. 공통 자동 분할에는 의미 기반·문맥 기반·문맥 + 의미를 쓸 수 없다(`422`). 전략 키(`strategy_key`)는 전략 값과 청킹·색인 코드(`chunking.py`·`chunk_index.py`·`search.py`의 실행 구조) 지문이라, 둘 중 하나가 바뀌면 다시 나누고 다시 색인한다.
- **한 문서 한 묶음:** 새 묶음을 저장하면 같은 문서의 다른 실행·전략 묶음은 지운다. 상태는 `pending`(최신 실행·지금 전략의 묶음이 없음) → `ready` 또는 `failed`(결과 파일을 읽을 수 없음 등. 글 길이·청크 수 상한은 없다, 이유를 `error`에 남기고 다시 시도하지 않음). 파싱 상태와 따로 간다.
- **검수 지점:** 저장하지 않는다. 읽을 때 자동 대조 원장과 검수 요청을 청크 글의 결과 구간(`source_spans`)과 겹치는 것만 붙이고, '맞음'으로 판정한 곳은 빼며 '틀림'이면 `confirmed-wrong`, 확인 전·보류면 `unverified` 표시를 단다(청킹 비교와 같은 `chunk_qc.annotate`).
- **원문으로:** `line`은 청크 첫 결과 구간이 시작하는 결과 줄, `line_end`는 마지막 구간이 끝나는 줄이다. 화면은 `review=source&line=&page=|sheet=&run=`으로 원문 대조를 연다.
### 문서별 청크 작업

`GET /api/live/documents/{id}/chunks`는 저장 묶음의 `run_id`, `revision`, 문서별 적용 여부(`custom`), 임베딩 정보(`embedding`)를 제공한다. `POST /api/retrieval/workspace/{id}/` 아래 요청은 모두 해당 실행과 버전을 받아 최신 파싱 성공 상태를 확인한다. 바뀌었으면 409를 반환한다.

- `apply`는 `items`의 각 청크에 원래 청크 번호 목록(`refs`, 0부터)과 본문(`text`)을 받는다. 새 전략은 `strategy`와 실제 문서의 비교 응답에 든 `preview_hash`를 함께 보낸다. 서버에서 미리보기의 경계와 출처를 재검증하고 편집한 글에 `edited`를 붙인다. 모델이 필요한 방식은 적용 시 미리보기의 문맥 경계와 문장 벡터 캐시만 읽는다. 요소 전략의 `table=columns`는 첫 열을 행 식별자로 유지하고 값 열마다 머리행을 붙인다. 크기를 넘기면 행을 나눈다.
- 한 번에 저장 청크와 키워드 색인을 교체하고 임베딩 연결을 해제한다. 문서별 묶음(`doc:` 키)은 공통 전략 갱신에서 제외하며 `reset=true`로 복원하거나 새 파싱이 성공하면 공통 전략으로 돌아간다.
- `GET /api/retrieval/config`의 `chats`에는 설정된 생성 모델 연결별 `key`, `label`, `model`이 들어간다. `suggest`는 선택한 연결 키(`connection`)와 현재 청크 본문(`text`)을 받는다. 응답은 원문에서 자른 `left`, `right`와 사용한 `model`이다. 분할 설정의 로컬 통계는 `POST /api/retrieval/chunk`에 `summary_only: true`를 보내며 모델을 사용하는 방식은 자동 통계에서 제외한다.
- `suggest`, `embed`, `query`에는 `allow_model=true`가 필요하다. `query`는 한 문서에서 `{index, score}`를 반환하는 호환 경로다. 화면은 아래 컬렉션 검색을 사용한다.

### 문맥 경계와 두 단계 분할

- `context`와 `hybrid`는 설정의 생성 모델 키 `params.chat`과 선택적 `instruction`(최대 500자)을 받는다. `hybrid`는 임베딩용 `connection`과 `model`도 사용한다. `/chunk`에서 문맥 생성은 `generate:true`, 문장 임베딩은 `embed:true`가 각각 필요하다. `summary_only`는 두 요청을 모두 금지한다. 캐시가 없으면 해당 전략만 `pending`으로 응답한다. `pending.generation=true`는 문맥 판단 대기다.
- 문장은 제목·표·코드 경계를 보존한 구간에서 번호를 매긴다. 한 요청은 최대 64개, 본문 합계 7,200자 이내이고 다음 요청과 한 문장을 공유한다. 한 문장이 3,600자를 넘으면 모델 입력에서만 앞뒤 1,700자를 사용한다. 표·코드는 통째로 둔다. 생성 응답은 마지막 조각 이전의 경계 번호를 오름차순으로 담은 JSON 배열만 허용한다. 중복·역순·범위 밖 번호와 변경된 본문은 거부한다.
- 경계 번호는 본문·구조·모델·지침별로 서버 메모리에 최대 128건 보관한다. 서버 재시작이나 캐시 교체로 경계가 없으면 미리보기를 다시 요청한다. `context`는 길이를 넘는 묶음을 문장순으로 자른다. `hybrid`는 크기를 넘는 다문장 묶음의 문장만 임베딩한다. 한도 내에서 가급적 상한의 1/4 이상이 되는 후보 중 코사인 거리가 가장 큰 곳을 선택하며 같은 거리면 뒤쪽에서 자른다. 한 문장도 길면 재귀 분할한다. 결과의 `context`에는 생성 모델, 문맥 묶음 수(`groups`), 임베딩으로 재분할한 묶음 수(`refined`)가 있다.

### 확정 청크의 벡터 저장과 검색

- **연결**. 설정 › 벡터 DB 연결에서 저장한 값은 호스트 `runtime/settings/connections.json`의 `milvus` 항목에 둔다. 서버 환경의 `MILVUS_URI`·`MILVUS_DB`·`MILVUS_TOKEN`·`MILVUS_TIMEOUT`보다 우선하며 다음 요청부터 탐색·적재·검색에 함께 쓴다. 사내 인증서 경로는 서버 환경을 따른다. 주소는 인증과 쿼리가 없는 HTTP(S), DB 기본값은 `default`, 대기 시간은 3~3,600초다. 토큰은 응답에 유무만 표시한다. 주소가 같으면 빈 토큰 입력은 기존 토큰을 유지하고, 주소가 바뀌면 새 토큰이나 `clear_token:true`가 필요하다. 저장 전 조회와 저장 모두 현재 `revision`을 확인한다. 확인은 DB 목록 조회이며 생성·적재 권한 검사는 포함하지 않는다.
- **목록**. `inventory`는 필터 전 `counts`와 `collections`, 필터 후 `total`과 `documents`를 돌려준다. 파싱 상태가 완료가 아니면 `stale`, 최신 성공본의 청크가 없으면 `pending`, 청킹 실패는 `failed`, 벡터 연결이 없으면 `unlinked`다. 적재 당시와 현재 Milvus 대상이 다르면 `milvus`, 모델이 없거나 연결이 달라졌으면 `model`, 나머지는 `linked`다. 연결 여부는 콘솔의 기록과 설정을 대조한 결과다. 캐시 파일이나 Milvus의 실제 행은 조회하지 않는다.

- `GET /api/retrieval/config`는 `milvus`에 표시용 주소·DB와 연결 식별값 `target`을 포함한다. `workspace/{id}/embed`의 `destination`은 `local`(생략 시 기본) 또는 `milvus`다. Milvus 적재 요청에는 현재 `target`이 일치해야 한다. 모델과 게이트웨이 주소 지문, 문서 접두어, 차원별로 컬렉션을 구분한다. 로컬 벡터 캐시는 양쪽에서 재사용한다.
- Milvus REST v2 자동 컬렉션 이름은 `docops_`와 해시 20자리다. 최초 생성 시 `id` 기본 키, `doc_id`, `batch_id`, `chunk_index`, `text`(최대 65,535바이트), `vector`(FloatVector, AUTOINDEX, COSINE)를 둔다. `batch_id`는 문서·파싱 실행·청크 버전의 지문, 기본 키는 해당 지문과 순번의 지문이다. 같은 버전은 같은 키로 upsert한다. 응답 건수와 현재 버전을 확인한 뒤에만 문서의 검색 대상에 연결한다. 실패 시 로컬로 저장 위치를 임의 변경하지 않는다.
- `/collections`는 이 콘솔에서 임베딩한 최신 성공 실행의 저장 청크만 묶는다. `/search`는 응답의 그룹 `id`를 `collection`으로 받고 선택적으로 한 문서로 좁힌다. 저장 시점과 같은 모델로 질문을 벡터화한 뒤 로컬은 코사인 유사도, Milvus는 현재 `batch_id` 범위에서 Strong 일관성으로 상위 5개를 조회한다. `matches`에 `doc_id, name, index, score, text`와 저장 청크에서 확인한 `run_id, seq, format, regions, line, edited`를 돌려준다. 외부 본문이 같은 위치의 저장 청크와 다르면 409다. 실행 중 검색 대상이 바뀌면 409다. 이전 판 및 부분 적재분은 외부 DB에서 자동으로 지우지 않는다.

### Milvus 컬렉션 관리

- 관리 API는 설정한 DB에만 요청한다. 생성 시 1~255자의 영문·숫자·밑줄을 허용한다. 숫자로 시작하는 이름과 자동 컬렉션용 `docops_` 접두어는 사용할 수 없다. 차원은 2~32,768의 정수다. 자동 컬렉션과 같은 여섯 필드, COSINE과 AUTOINDEX로 생성한다.
- `documents.sqlite3`의 `milvus_collections`에 서버·DB 지문, Milvus 컬렉션 ID, 이름·차원, 설명에 넣은 생성 표식과 적재 모델을 기록한다. 64비트 ID는 화면과 문자열로 주고받는다. 서버에 등록 기록이 없거나 외부 ID·이름·표식이 다르면 조회만 허용한다. 문서 처리 초기화로 이 DB를 없애면 외부 컬렉션은 그대로 남고 관리 기록이 사라진다.
- `GET /api/retrieval/config`의 `milvus.collections`는 호스트의 등록 목록이다. 청크 적재 요청에서 `collection`과 `collection_id`를 함께 보내면 적재 전 실제 대상과 차원·스키마를 확인한다. 첫 upsert 직전에 모델과 게이트웨이 지문을 고정한다. 부분 적재 후 다른 모델이 섞이지 않도록 실패한 경우에도 고정값을 보존한다. 두 필드를 생략하면 자동 컬렉션을 쓴다.
- 이름 변경과 삭제 직전에 대상 지문, 식별자, 이름, 모델, 행 수, 별칭과 문서 연결의 변경을 확인한다. 이름을 바꾸면 연결된 청크의 컬렉션 이름도 고친다. 삭제에는 정확히 같은 이름을 `confirm`으로 보내야 하며, 삭제 뒤 해당 ID의 벡터 연결만 푼다. REST 요청과 로컬 갱신은 별도 트랜잭션이다. 통신이 끊기거나 서버 밖에서 바꾸면 두 저장소를 대조해야 한다.

### 한 컬렉션에서 검색 순위 비교

`POST /api/retrieval/compare-search`는 컬렉션 또는 그 안의 한 문서를 고정한다. 의미 검색은 질문 임베딩 한 번으로 상위 100곳을 찾는다. 키워드는 같은 문서들로 후보를 먼저 제한하고 §14의 규칙으로 상위 100묶음을 찾는다. FTS5의 문서 빈도 등 통계는 전체 색인을 기준으로 한다. 의미 후보 중 같은 글이 100곳을 차지하면 다른 근거가 밀릴 수 있다.

- 같은 글의 위치를 모으고 각 방식에서 첫 등장 순서로 순위를 정한다. 결합 순위는 번호·수치 일치 수 내림차순, 같으면 `Σ 1/(60 + 순위)` 내림차순이다. 한 방식에만 나온 근거는 해당 방식만 더한다. 응답은 세 방식 각각의 상위 `limit`에 든 결과의 합집합을 결합 순서로 준다.
- §14의 결과와 원문 위치·검수 정보에 `ranks.keyword`·`ranks.semantic`(후보 밖이면 해당 키 생략), `ranks.hybrid`, `similarity`(의미 후보 밖은 null)를 붙인다. `score`는 결합에 쓴 순위 역수 합이다. `documents`·`chunks`는 해당 검색 범위이고 `timing_ms`는 의미 검색(범위 조회와 모델 호출 포함), 키워드 검색, 전체(결합·검수·대상 재확인 포함)의 서버 측 경과 시간이다. 대상이 달라지면 409다.
- 이 API는 질문 하나의 결과를 비교한다. 평가 질문 전체의 적중률을 계산하는 `/api/search/evaluate`와 모델·청킹 조합을 평가하는 `/api/retrieval/runs`는 각각 별도로 실행한다.

## 14. 키워드 검색 (2026-12-11)

저장 청크(§13)를 외부 호출 없이 찾는다(`app/search.py`). 임베딩 연결이 없어도 돈다. 화면은 검색 › 검색 시험.

- **색인 조각:** 글을 NFKC·소문자로 맞춘 뒤, 한글·한자·가나 묶음은 두 글자 조각(색인에는 한 글자도 넣어 한 글자 질문도 맞는다), 영문·숫자는 낱말로 나눈다. `SOP-QC-0040`·`0.19`처럼 `.-_/`로 이은 것은 조각마다 넣고 이어 붙인 `c_sopqc0040`·`c_0p19`도 넣는다. 수량은 부호를 포함한 수(`s_0p19`), 단위와 분모까지 확인한 이름(`q_0p19bar`·`q_n70deg_c`·`q_40pct`), 후보를 찾는 느슨한 이름(`u_0p19bar` 등)으로 나눈다. 청크마다 제목 경로와 본문의 조각을 `chunk_fts`에 둔다(청크를 저장할 때 함께 바꾼다). 검색 코드가 바뀌면 전략 키가 바뀌어 자동 생성 대상 문서를 다시 나누고 색인한다.
- **순위:** 질문 조각 중 하나라도 있는 청크를 FTS5 `bm25()` 순으로 읽는다. 첫 300곳은 중복 위치까지 남기고 서로 다른 본문이 300개가 될 때까지 새 본문을 더 찾는다. 같은 기준으로 전체 훑기 결과도 고른다. 그 뒤 '그대로 맞아야 하는 조각'(문서번호 등 `c_`, 부호 있는 수 `s_`, 단위 포함 `q_`, 일부 영숫자 낱말) 중 청크에 있는 수가 많은 것을 먼저, 같으면 BM25 순으로 놓는다. `0.19 bar`를 물으면 `10.19 bar` 청크보다 `0.19 bar` 청크가 먼저 온다. 결과의 `exact`/`exact_total`이 그 수다.
- **같은 글 접기:** 순위를 매길 때 글이 같은 청크(정규화한 글과 수량·대소문자로 갈리는 단위의 SHA-256 앞 16자리, 청크의 `text_key`)는 가장 앞선 것 하나로 접고 나머지를 `same`에 둔다. 그래서 접은 뒤에도 서로 다른 근거가 상위를 채운다. `same_file`은 그 자리의 원본 파일이 대표 결과와 바이트까지 같은지(`source_sha256`)다. 접힌 각 위치에도 자기 실행의 `is_stale`, `flags`, `qc_counts`가 있다. 문서·청크 기록은 접지 않고 남는다.
- **검수 지점과 이전 성공본:** 결과마다 걸린 검수 지점을 읽을 때 붙인다(§13과 같다). 문서가 다시 파싱 중이거나 마지막 파싱이 실패했으면 `is_stale: true`(이전 성공 실행으로 찾은 것).
- **FTS5가 없을 때:** `engine: scan`. 저장 청크를 모두 읽어 같은 조각과 BM25(k1 1.2, b 0.75)로 줄 세운다. 순서 규칙은 같고 문서가 많으면 느리다.
- **평가(`POST /api/search/evaluate`):** 임베딩 평가와 같은 질문·같은 잣대다. 관련 청크는 정답 문서의 청크(정답 문서 기준), 거기에 정답 문구(`phrase_in`, 숫자 경계를 본다)까지 든 청크(정답 구절 기준)이고, 정답 문구가 문서 청크 어디에도 없으면 정답 구절 0점으로 센다. 접힌 묶음은 그 안에 정답 문서가 있으면 맞힌 것으로 본다. 예시 문서(`sample:`)·없는 문서를 가리킨 질문과 아직 나누지 않은 문서의 질문은 빼고 `skipped`에 센다. 대상은 색인된 모든 문서라서 임베딩 평가(고른 문서만)와 후보 수가 다르다.

## 15. 데이터 표준 (2026-12-14)

### 한 호스트에서 여러 사람이 작업할 때

- 승인본의 활성 행에 Excel·붙여넣기로 `DEL_YN=Y`를 요청하면 변경 종류는 삭제다. 약어 등 다른 값은 기존 행을 기준으로 삼고 단어 사용처와 도메인 대체를 개별 삭제와 똑같이 확인한다. 예전 수정 신청에 삭제가 섞여 있으면 반려 후 다시 신청한다.
- 동의어 해제와 새 단어 승격, 한 묶음 안의 양방향 유의어 추가는 짝을 함께 승인하거나 함께 반려한다. 관리자가 값을 고쳐 승인할 때도 승격한 단어의 이름과 서로 다른 정의, 유의어 양쪽의 연결을 다시 확인한다.
- 도메인을 복원할 때 현재 분류어 자격을 확인한다. 용어를 삭제할 때 단어 조합으로 산출한 값과 같았던 약어와 영문명은 `removed_term_fields`에 항목명을 남겨 복원 때 다시 계산한다. 별도 표기와 판별 기록이 없는 과거 값은 유지하며 현재 조합과 다르면 용어 목록에 확인 사항을 표시한다.
- 업무 자료에서는 시스템·테이블·컬럼이 다 맞은 경로와 테이블·컬럼만 맞은 경로를 나눠 찾는다. 점이 든 컬럼명은 전체가 맞아야 한다. `relations`의 원천 노드(`kind=origin`)는 `system`·`table`과 컬럼명 `label`을 준다. ID 없는 같은 이름의 용어도 기존 원천을 유지하고 원천을 추가하면 직접 연결한 근거가 따라간다.
- `advice`는 `system`, `schema`, `table`, `column`을 따로 받는다. 인용을 저장할 때 행의 업무 영역과 원문을 대조한다. 원천 시스템·테이블을 편집할 때 삭제 행까지 포함해 중복을 확인한다. 원천이 바뀌면 그 행의 인용과 모든 등록 작업의 종전 추천을 해제한다.
- 용어명·영문 약어·원천 컬럼 중 하나가 같은 용어가 승인 대기 중이거나 사전에서 가져온 값이 현재 승인본과 다르면 신청을 보류한다. 삭제된 용어와 이름이 일치하면 사전에서 먼저 복원하도록 안내한다. 대량 추천은 `blocked`에 반려·판 변경·단어 승인 필요 등의 사유를 표시하고, 이전 신청 번호를 유지한 채 현재 마스터 행으로 일반 등록 작업을 열 수 있다.

거버넌스팀이 쓰는 따로 가는 구역이다([결정](DECISIONS.md) §2.8). 명명 규칙(단어 조합·영문 약어·중복)은 승인된 사전으로 계산한다. 생성 모델은 해석·요약·검토를 돕되, 답은 서버가 원문 인용으로 확인한 것만 화면에 낸다(아래 'AI 보조'). 코드는 `backend/app/standards/`, 시험은 `tests/test_standards.py`·`tests/test_standards_ai.py`·`frontend/src/__tests__/standards.test.tsx`·`standards-ai.test.tsx`.

### 저장

- `runtime/standards/governance.sqlite3`의 published는 승인본, batches와 changes는 요청과 처리 이력, sources·passages·source_files는 기준 폴더 업무자료의 색인(검색할 글과 인용 위치)이다. 원본 파일과 폴더 설명은 기준 폴더에 있다(아래 '기준 폴더'). 기존 words.json과 terms.json은 해당 사전의 첫 승인 또는 초기화 전까지 읽고 파일은 보존한다. reset은 이 폴더를 지우지 않는다.
- `gov_reset`은 서버가 꺼져 있을 때 일반 사전 하나의 승인본 전체(DEL_YN=Y 포함)를 비우는 로컬 명령이다. HTTP·MCP로 제공하지 않는다. `server.lock`을 잡고 SQLite 쓰기 트랜잭션 안에서 대상 종류의 대기 건이 없는지 검사하고 건수를 보여 준 뒤 확인받는다. 해당 종류의 published 행을 지우고 같은 이름의 JSON 파일이 있으면 재로딩을 막기 위해 null을 저장한다. 단어나 용어일 때만 word_usage·word_terms와 usage_sync도 비운다. 다시 신청할 때 base는 null이다. 신청·처리 이력, 원천 매핑과 상태, 업무 자료와 근거 연결, 다른 사전·실습 사전은 유지한다.
- 표준 사전에서 편집한 셀은 기존 `proposals`에 `mode=cells`로 신청한다. `base`·`saved_by`·`label`과 `edits` 배열을 보낸다. 각 행은 승인본의 `line`과 바꿀 열만 담은 `values`로 지정한다. 빈 문자열은 값 지우기다. ID 수정은 행 편집을 사용한다. 서버가 지문·행·중복을 검사하고 한 묶음으로 접수한다. 오류가 있으면 전체를 취소한다. 선택 항목 `reasons`(승인본의 줄 → 사유, 1,000자까지)는 그 행의 주의 항목으로 붙어 승인자가 본다.
- 신청은 표와 `saved_by`, `base`(없으면 null), `label`, `mode`, `original`, `original_line`을 받는다. merge는 표에 빠진 항목과 빈 칸의 기존 값을 유지한다(DEL_YN이 빈 칸이면 기존 삭제 상태도 유지). replace는 누락 항목을 삭제 후보로 만든다. add·edit·delete는 한 항목이다. 같은 이름이 여러 개면 edit·delete는 원래 이름과 승인본의 `line`을 함께 지정한다.
- 단어·용어 ID는 각각 W0001~W9999, T0001~T9999다. 도메인에는 없다. 승인과 동기화에서 기존 정상 번호와 Excel의 정상 번호를 먼저 확보하고 빈칸·공백·형식 오류·중복은 종류별 최댓값 다음부터 행 순서대로 보완한다. 승인본이 우선이고 같은 표에서는 중복 번호의 앞 행이 우선이다. 부분 승인 때는 같은 묶음에 남은 정상 번호까지 고려한다. 다른 묶음의 승인 대기 항목은 번호를 앞당기지 않는다. 삭제 행 번호도 유지하고 범위를 초과하면 409로 중단한다. 용어의 구성 단어 ID는 승인된 단어로 계산한다.
- 단어는 이름, 도메인은 분류어와 규격으로 구별한다. 용어는 용어명과 영문 약어가 각각 하나뿐이고 원천을 여러 개 둘 수 있으며, 원천 컬럼 하나는 한 용어에만 잇는다(2026-12-29 변경). 용어명·영문 약어·원천은 공백과 대소문자를 무시해 승인본·대기 건·같은 신청의 다른 용어와 비교하고 겹치면 409다. **새로 쓰는 용어명·약어와 새로 더하는 원천만** 본다. 예전에 겹친 채 승인된 용어도 다른 칸은 고칠 수 있다. 단어 약어를 바꿔 서로 다르던 두 용어의 약어가 같아지면 그 승인을 막고, 전부터 같던 두 용어가 함께 바뀌는 것은 막지 않는다. 영문명이 다른 용어와 같으면 막지 않고 변경의 `warnings`에 적는다. 신청·승인자 수정·연쇄 반영·복원·되돌리기가 같은 검사(`workflow.term_conflicts`, `spelling_notes`)를 쓴다.
- 원천 자료형이 용어의 도메인보다 길면 잇지 않는다(409, `workflow.validate_lengths`). 원천 마스터에 적힌 자료형과 도메인의 규격을 견주며, 글자(`C`·`V`)는 글자 자료형끼리, 숫자(`N`)는 정수·소수 자릿수까지 본다. 길이가 없는 자료형이나 도메인, 원천 마스터에 없는 원천은 막지 않는다. 새로 이은 원천과, 도메인을 바꾼 용어의 모든 원천을 본다. 까닭에는 추천을 붙인다: 같은 분류어에서 긴 원천을 모두 담는 가장 작은 도메인으로 다른 용어를 만들기(그런 도메인이 없으면 먼저 신청하기), 한 용어로 쓰려면 그 용어의 도메인을 넓히기. 신청·승인자 수정·도메인 변경의 연쇄 반영·복원·되돌리기가 같은 검사를 쓴다.
- 용어 Excel에서 용어명이 같은 줄은 원천을 모아 한 건으로 합치고 `joined_term`으로 알린다. 한쪽에만 적힌 값은 빈칸을 채운다. 설명·도메인·영문명·약어·단어 조합·비고가 서로 다르면 합치지 않고 다른 칸을 적어 422(`duplicate_term`)를 준다. 용어 ID만 다르면 앞줄의 ID를 쓴다. 승인된 용어와 이름이 같으면 병합(`merge`)은 원천을 더하기만 하고 승인된 이름의 띄어쓰기를 유지한다. 원천을 더하면서 다른 값도 바뀌면 `warnings`로 알린다. 원천을 빼려면 사전에서 수정하거나 전체 교체(`replace`)를 쓴다. 중복 ID만으로 다른 이름을 병합하지 않는다. `POST dictionary/terms/check`는 단건 표와 `original_line` 또는 셀 `edits`와 사전 `base`로 `conflict`(신청을 막는 까닭)와 `notice`(영문명이 다른 용어와 같음)를 돌려준다. `preview`는 `blocking_error`를 제공하며 실제 신청과 승인에서 다시 검증한다.
- 용어 조회는 `system`으로 특정 시스템을, `incomplete=true`로 원천 미연결·시스템 누락 용어를 거른다. `systems`는 전체 사전의 시스템별 용어 수이며 `incomplete`는 보완 대상 수다. 용어 조회에는 `parts`(승인 단어와 정의), `standard`(연결된 규격), `checks`(확인할 항목)가 붙는다. 신규 용어에 조합이 없으면 승인 단어로 확실하게 나뉘는 경우에 한해 보완한다. 조합이 용어명과 맞고 계산할 수 있으면 빈 영문명과 약어를 채운다. `bindings`에 요청 당시 참조 지문을 두고 승인 시 재검사한다. 명시한 조합이 없는 기존 용어는 사전으로 분해가 확실할 때 연결한다.
- 도메인 신청 시 같은 이름의 단어가 분류어인지 기록한다. 신청 뒤 분류어 상태가 바뀌었어도 현재 승인본이 Y면 기존 대기 건을 검토·승인할 수 있다. 분류어가 해제됐거나 N이면 409를 반환한다. 신청 당시와 현재 모두 단어가 없거나 분류어가 미지정이면 기존처럼 확인 사항으로 남긴다. 도메인 자체의 중복·변경과 용어의 참조 변경은 계속 검사한다. 용어 신청이 기억하는 참조 지문에 단어 ID와 유의어는 넣지 않으므로, 단어 ID를 보완해도 대기 중인 용어 신청은 유효하다.
- `review/impact`는 연쇄 변경될 용어와 도메인의 `before`, `after`, 대체 그룹 `group`과 그룹별 선택지 `choices`를 준다. 승인 시 `impact`에 미리보기의 `version`을 보내면 변경 범위가 달라졌을 때 409를 돌려준다. 사용 중인 도메인 삭제는 이 버전과 `replacements`(용어 line → 같은 분류어의 대체 도메인)가 필수다. 사용 중인 단어 삭제나 분류어 해제는 409다. 단어 이름·약어·영문명 변경은 연결된 조합과 계산값에, 분류어 이름 변경은 도메인에도 반영한다. 설명은 단어 정의와 용어 설명으로 나눠 보존한다. 각 사전의 연쇄 변경 묶음에는 원래 요청 번호를 남긴다.
- 직접 수정은 `review/impact`와 `review`에 같은 `corrections`(변경 ID → 바뀐 열과 문자열 값)를 보낸다. 선택한 `ids`의 추가·수정만 지원하며 ID·행 번호·원천·삭제 여부는 고정한다. 반려와 전체 처리에서는 허용하지 않는다. 미리보기의 `corrected`는 변경 ID별 정규화된 `after`와 `warnings`다. 수정 승인에는 이 값과 참조·연쇄 변경을 반영한 `version`이 필요하다. 승인 시 `review_originals`에 신청 원안과 주의를 남겨 이력 조회에서 `submitted_entry`·`submitted_warnings`로 돌려준다. `after`는 최종 승인값이다. 연결된 대기 원천 행과 검색값도 같은 트랜잭션에서 갱신하며 신청 때의 AI 인용은 원안에서만 표시한다.
- changes는 status=pending 또는 history, batch, q, action(add·edit·delete·warning), offset, limit(기본 50, 최대 500)으로 조회한다. review는 X-Standards-Key 헤더와 batch, ids 또는 all_pending(남은 건수), decision(approved·rejected), reviewer, note(반려 시 필수)를 받는다. SQLite 쓰기 트랜잭션에서 현재 대기 상태와 승인 대상의 기존 행을 재검사한다. 충돌 시 전체 선택을 롤백한다. 승인한 사람과 주소가 saved_by와 saved_from이다. 승인 키는 환경변수 또는 사전 PC의 .admin-key에서 읽는다.
- `fingerprint`: 줄 번호와 빈 값을 뺀 항목 내용의 SHA-256 앞 12자리. 같은 사전을 넣은 PC끼리 같고, 읽는 열이 늘어도 그 열이 비어 있으면 같다.
- `issues`는 앞 500건, `issue_counts`는 전체 건수다.

### 삭제와 복원 (DEL_YN, 2026-12-18)

- 목록 검색은 사전 종류별로 승인본에 계산 열을 붙인 행·검색 문자열·원천 시스템 집계를 메모리에 한 벌씩 둔다. 승인본이 바뀌거나 단어 동기화 결과가 달라지면 다시 만든다. 검색어와 열 필터는 전체에 적용한 뒤 페이지를 나눈다. 승인 대기 중인 유의어와 현재 구성 단어·도메인 대조는 페이지를 내줄 때 읽는다.
- 사전 항목의 삭제는 승인해도 줄을 지우지 않고 `deleted: "Y"`로 남긴다. 승인본(`published`)에는 삭제 항목도 들어 있고, `store.read(kind)`는 기본으로 삭제 항목을 뺀 목록을 준다(이름 변환·용어 점검·사전 추천·관계 탐색·AI 근거가 이것을 쓴다). 승인·복원·내려받기·`entries?deleted=`만 전체를 본다. `count`는 쓰는 항목 수, `deleted`는 삭제 항목 수다.
- 삭제 항목은 셀 수정·행 수정·삭제를 받지 않는다(409). 같은 이름을 `add`로 다시 신청하면 그 삭제 항목을 되살리는 수정(`edit`)이 된다. 단어의 중복 검사(약어·영문명·동의어)는 삭제 항목을 빼고 한다.
- `restore`는 관리자 키로 바로 되살린다(승인 대기 없음). 변경 이력에는 `action: restore`, `before.deleted: "Y"`, `after.deleted: ""`로 남는다.
- 대기 중인 변경의 `before`는 열이 늘기 전 승인본과도 같게 비교한다(빈 열·도메인의 채운 형식은 같은 값으로 본다).

### 승인한 변경 되돌리기 (2026-12-29)

- 이력은 지우거나 고치지 않는다. 반대 방향의 변경을 `요청 #N 되돌리기` 묶음으로 새로 남기고, 원래 이력과의 짝을 `undone`(`change_id`, `by_change`) 표에 둔다. 이력의 `undone`은 이 변경을 되돌린 요청 번호, `cascade`는 단어·도메인 변경에 따라 함께 바뀐 항목일 때 원래 요청 번호이고 없으면 `null`이다. 되돌린 기록도 되돌릴 수 있고, 그러면 원래 변경을 다시 되돌릴 수 있다.
- 미리보기는 `{batch, kind, whole, ready, held, items, blocked, impact, error, version}`을 준다. `whole`은 그 요청에서 되돌릴 수 있는 이력 수, `items`와 `blocked`는 각각 앞 200건이다. 항목은 `{id, name, action, before, after, kept, notes, blocked}`이고 `before`는 이력이 아니라 지금 사전의 값이다. `impact`는 `review/impact`와 같은 모양이다.
- 수정(`edit`)은 그 변경이 바꾼 칸만 이전 값으로 돌린다. 그 뒤에 다시 바뀐 칸은 `kept`에 담고 그대로 둔다. 용어의 원천은 그 변경이 더하거나 뺀 것만 돌리고 그 뒤에 더한 원천은 남긴다. 추가는 `delete`(`deleted: "Y"`), 삭제는 `restore`가 된다. 용어의 이름·단어 조합·영문명·약어와 도메인의 이름·규격은 일부만 돌리지 않는다. 단어로 계산한 영문명·약어는 지금 단어 사전으로 다시 계산한다.
- 추가한 뒤 바뀐 항목, 용어가 쓰는 단어, 도메인이 쓰는 분류어, 지금 다른 항목이 쓰는 이름·약어·원천(단어는 영문명도)과 부딪치는 항목, 원천 자료형보다 짧은 도메인으로 돌아가는 용어는 `blocked`에 까닭을 담고 뺀다. 나머지는 되돌릴 수 있다. 동의어 승격과 양방향 유의어의 짝은 하나만 골라도 함께 되돌린다.
- 반영할 때 `version`이 미리보기와 다르면 409다. 되돌리면 새 판을 내고 연결된 용어·도메인을 승인과 같은 방식으로 바꾼다. 대기 중인 신청은 건드리지 않으며, 같은 항목이면 `notes`로 알린다. 원천 마스터는 다음 동기화 때 맞춘다.

### 동기화와 계산 열 (2026-12-23)

- `POST dictionary/sync`는 승인된 단어·용어·도메인을 기준으로 세 가지를 맞춘다. ① 단어·용어 ID의 누락·형식 오류·중복을 보완한다. ② 단어마다 관련 시스템(`systems`), 연결 용어 수(`usage`)와 연결된 용어(`word_terms`)를 다시 만든다. ③ 원천 마스터의 매핑을 갱신한다. `usage_sync`에 시각·누른 사람·그때의 세 사전 판 지문을 두고, 지금 판과 다르면 `stale: true`다. 동기화한 적이 없으면 단어 목록에 두 값이 없다.
- 원천 마스터 갱신은 승인 대기·반려·삭제 행을 뺀 모든 행을 승인된 용어의 원천과 다시 맞춘다. 새로 이어진 행은 용어 사전 값으로 맞춰 `linked`로 두고, 용어가 지워지거나 원천이 빠진 행은 연결을 푼다. 사람이 고치지 않은 행은 지금 사전으로 다시 채운다. 사람이 고친 행은 같은 이름의 용어에 이어졌거나 비어 있던 약어가 풀릴 때만 바꾼다. 승인된 용어에만 있는 원천은 목록 끝에 `linked` 행으로 더하고 더한 때를 `synced`에 적는다(2026-12-29). 있던 행의 번호와 순서는 바뀌지 않는다. 계산하는 동안 다른 사람이 고친 행만 건너뛰고, 사전이 바뀌면 계산한 변경을 모두 건너뛴다. 어느 쪽이든 다시 동기화할 수 있게 `stale: true`로 둔다. 응답의 `master`는 새로 연결된 행(`linked`), 연결이 풀린 행(`unlinked`), 입력 필요에서 채워진 행(`filled`), 바뀐 행 전체(`changed`), 더한 행(`added`), 원천 마스터에서 삭제해 되살리지 않은 원천(`deleted`), 시스템이 빠져 더하지 않은 원천(`no_system`), 그 사이 바뀌어 건너뛴 행(`skipped`)의 수다. 원천 마스터가 없으면 이때 만든다. 원천 마스터까지 맞춘 뒤에 동기화한 것으로 적으므로, 도중에 끊기면 `stale: true`로 남는다(2026-12-27).
- 단어 목록에는 `usage_terms`(연결된 용어 이름 앞 3개)와 `similar_pending`(승인 대기 중인 유의어)이 붙는다. 단어 Excel에는 단어마다 연결된 용어를 모두 적은 '용어 연결' 시트가 있다.
- 용어의 `systems`는 그 용어의 원천 시스템을 바로 모은 값이다(동기화와 무관). 계산 열은 열 필터를 쓸 수 있고 사전에 저장하지 않는다.

### 원천 마스터 (2026-12-18)

- 추가 미리보기·저장·동기화의 자동 추천 `name`과 `candidates`는 용어 등록 신청과 같은 단어 단위로 띄어 쓴다. `korean`에는 원래 한글명을 보존한다. 원천에 직접 매핑된 승인 용어와 직접 고친 이름은 자동으로 띄어 쓰지 않는다. 전체 검색에서는 붙여 쓴 이름으로도 찾는다.

- 원천 컬럼은 한 목록(`mapping_master`가 가리키는 `designs` 한 개)이다. `designs/master`를 처음 부르면 목록을 만들고 그전에 만든 작업표의 행을 시스템·테이블·컬럼(대소문자·띄어쓰기 무시)으로 모은다. 같은 원천은 나중 작업표의 행을 쓰고, 행 번호를 1부터 다시 매긴다. 예전 작업표는 지우지 않는다.
- `rows`는 `columns`와 같은 입력(`text`·`columns`·`samples`·`system`·`table`·`area`)을 받아 사전으로 채운다. 이미 있는 원천은 그대로 두고, 삭제된 원천은 되살리지 않고 `deleted`로 센다(관리자 복원). 테이블·컬럼이 빈 행은 `invalid_count`. `apply`가 없으면 저장하지 않는다.
- `remove`는 `{author, revision, lines | filters·count}`로 고른 행을 `deleted: "Y"`(상태 `deleted`, 지운 사람·시각과 이전 상태)로 남긴다. 승인 대기 행이 섞이면 409. `rows/remove`는 비어 있는 시스템과 테이블에 입력한 기본값을 채우고 미리보기에서 `preview`를 반환한다. 실행 때 같은 원천 키 집합과 작업표 판인지 확인하며 누락·변경·중복은 409다. `restore`(관리자 키)는 반려 의견과 신청 연결을 되돌리며 승인 행은 현재 사전에 맞을 때만 승인 상태를 유지한다. 삭제 행은 편집·신청하지 않는다.
- 목록 조회의 `empty=true`는 용어가 빈 행만, `state=deleted`일 때만 삭제 행이 보인다. `ready_only=true`는 기존 필터에 신청 가능 상태(`ready`·`reviewed`)를 더해 페이지를 나누기 전에 거른다. `available`은 필터 결과 중 `filters`로 넘길 행 수다(승인 대기·승인 완료·삭제·이미 매핑됨은 뺀다). 응답의 `empty`는 용어가 빈 행 수(`system`을 주면 그 시스템 안에서), `systems`는 삭제 행을 뺀 시스템별 행 수다.
- `origins`는 셀별 산출 출처다. `term`은 승인 용어, `words`는 단어 조합, `domain`은 분류어에 맞는 도메인, `manual`은 직접 입력, `ai`는 모델 추천이다. 예전 행은 산출 기준으로 판별할 수 있는 항목만 표시한다(`dictionary`는 사전 종류 불명). 승인 용어의 명시 규격이 없고 분류어의 규격이 여럿이면 원천 자료형의 계열과 길이가 한 규격에만 맞을 때 채운다. 새 행은 영문명도 저장·검색한다. `counts`는 시스템 선택 또는 시스템 열 필터 범위의 상태별 건수다. `empty`도 이 범위를 따르고 `systems`의 빈 문자열 키는 시스템 미지정 건수다.
- 원천 행 양식의 열은 고정이다. 추가는 원천 시스템·원천 테이블·원천 컬럼·자료형·기존 한글명·기존 설명, 삭제는 앞 세 열이다(`designs.TEMPLATE`, 화면 `DesignImport.tsx`와 같다). 내려받은 원천 마스터 Excel(시트 '원천 마스터')도 같은 머리글로 읽힌다. 스키마 열은 읽지 않는다. 행 추가에서 이미 있는 원천은 그대로 두되, 동기화로 용어 사전에서 온 행(`synced`)은 빈 자료형·기존 한글명·기존 설명·도메인·업무 영역만 채우고 그 수를 `filled`로 준다.
- 상태 코드와 이름: `missing` 입력 필요, `ready` 사전으로 채움, `ai` AI 초안, `reviewed` 검토 완료, `linked` 이미 매핑됨, `pending` 승인 대기, `rejected` 반려, `approved` 승인 완료, `deleted` 삭제(`designs.STATES`, 화면 `designs.ts`와 같다). 뜻은 `GET rules`의 '원천 매핑 상태'.
- 실습 사전은 '실습 사전 열기'(`practice/start`) 때 원천 마스터에 합성 원천 약 4만 행을 한 번 넣는다(`practice_sources.py`, 표시 파일 `.practice-sources`). 실습 중에 지운 행은 다시 넣지 않는다.

### 대량 용어 추천 초안 (2026-12-20)

- `POST designs/{id}/recommendations/preview`는 원천 목록의 `revision`과 `lines`(비어 있지 않은 행 번호 목록) 또는 `filters`(원천 목록과 같은 조건)를 받는다. `exclude_lines`는 범위 안에서만 뺀다. 중복 행 번호는 한 번만 센다. `matched = excluded + locked + retained + target`이다. 직접 제외 후 승인 대기·승인 완료·삭제 행을 잠김으로 센다. 나머지 중 이미 매핑된 행 수는 `linked`이며 기본은 유지(`retained`)다. `include_linked=true`이면 추천 대상에 넣는다.
- `prompt`는 2천 자까지다. `documents` 생략 시 대상의 테이블·컬럼 식별자로 연결된 자료(`linked_documents`)를 고른다. 연결이 60개를 넘으면 `requires_document_choice=true`로 알리고 생성은 거절한다. 60개 이내의 문서 ID 목록 또는 자료를 쓰지 않는다는 `[]`로 다시 미리본다. 폴더는 화면에서 파일 ID로 펼친다. 자료 추출 실패(`failed_documents`)와 오류 없이 검색할 글이 없는 자료(`empty_documents`)는 별도로 센다.
- 대상 중 선택한 자료에 기존 등록 검색어가 일치하는 행(`with_evidence`)과 없는 행(`without_evidence`)의 합은 `target`이다. 검색어 일치는 인용 검증 전의 추정이다. 시스템·테이블·업무 영역별로 행 번호 순 최대 100행씩 묶는다. 원천 요약은 입력 한도 절반을 기준으로 더 나눈다. 한 행은 쪼개지 않는다. 화면은 미리보기와 초안에 `compact=true`를 보낸다. 이때 `estimate.logical_calls_before_retries`는 대상 행 수와 같다. 생략하거나 false일 때는 묶음별 계획 한 번과 행별 비표준 추천·검토, 일치 행의 표준 추천을 더한 값이다. 재시도·추가 질문은 제외하며 `billing_tokens`와 `currency_cost`는 null이다.
- `POST designs/{id}/recommendations`는 같은 조건과 미리보기의 `scope_digest`, `request_key`(1~128자)를 받는다. 선택 항목 `author`(40자 이내)는 최근 목록과 요약에 표시할 작성자다. 선택 예산 `budget`의 `attempts`·`request_bytes`·`seconds`는 양의 정수로 저장하고 실행 중 적용한다. 목록 판, 원천 입력과 행 판, 승인 사전 세 종류, 선택 문서의 내용·경로·폴더 맥락·구간 색인, 지시·추천 규칙·프롬프트, 생성 모델 연결 식별 지문을 다시 비교한다. 변경 시 409로 다시 계산을 요구한다. 크기·수정 시각이 같아도 선택 파일의 내용이 달라졌으면 해당 색인을 갱신한다.
- 저장은 `recommend_jobs`·`recommend_groups`·`recommend_rows`에 한 트랜잭션으로 한다. 동일 키·같은 요청은 기존 초안을 반환하고 같은 키에 다른 요청은 409다. 작업은 `draft`와 `job_revision=1`로 시작한다. 표본 값과 연결 비밀값은 보관하지 않는다. 미리보기·저장·조회에 모델 호출이나 승인 신청은 없다. 기존 등록 작업과 원천 값은 바뀌지 않는다.
- `GET designs/{id}/recommendations`는 목록에서 지우지 않은 최근 20건(`?closed=true`면 지운 것), `GET recommendations/{job}`은 요약과 지시·예산, `GET recommendations/{job}/rows?after_line=0&limit=100`은 마지막으로 읽은 행 번호 다음부터 최대 100행의 고정 입력과 묶음 번호를 반환한다. 고정 입력의 `state`와 작업 행의 `execution_state`는 별개다.

### 대량 추천 실행과 복구

- 일반 등록과 대량 추천에서 시스템 지시와 사용자 JSON 합계는 요청당 기본 32,768 UTF-8바이트다. `DOCOPS_STANDARDS_INPUT_BYTES` 양의 정수로 조정하며 새 대량 작업은 미리보기부터 이 값을 고정한다. 조회 도구의 단계별 32,768바이트, 작업 전체 전송 예산, 모델 출력 토큰과 별개다. [입력 조절](STANDARDS_AGENT_DESIGN.md#큰-자료와-입력-한도)에 따라 줄이고, 전송한 근거만 인용 검사에 쓴다. 필수 항목도 넘으면 전송 전 `context_limit`으로 중단한다. 추론뿐인 답은 `thinking_only`, 잘린 답과 예상 밖 도구 호출은 `incomplete_reply`로 남긴다.

- 화면의 통합 추천은 온도 0으로 후보와 검토를 함께 요청한다. 단계별 호출을 쓰는 호환 경로는 [단계별 모델 입력](STANDARDS_AGENT_DESIGN.md#단계별-모델-입력)을 사용한다. 시스템 메시지는 서버 지시로 구성하며 담당자 요청·기본 지시·추가 지시와 자료는 사용자 JSON으로 전달한다. 업무 표현만 온도 0.3을 쓰고, 근거가 없거나 대량 검색에서 테이블·보조어만 일치하면 0.1을 쓴다. 다른 단계는 0이다.
- 새 대량 초안의 `input_versions`에 통합 추천은 `agent=8`, 단계별 호출은 `agent=7`를 기록한다. 두 판은 표준 용어 추천을 승인된 용어 사전에서만 고르고 단어의 금칙어·유의어 관계를 함께 보내는 규칙이다. 공통·조건별 지시, 온도표, 묶음 계획, 후보 생성·자체 검토와 충돌 대조 문구를 지문에 포함한다. 판이 다른 예전 초안은 이어 실행할 수 없고(409) 새로 미리보기해야 한다. 저장된 결과는 계속 조회한다.
- 일반 사전 `POST recommendations/{job}/start`, `pause`, `resume`, `cancel`, `retry`는 작업의 `job_revision`과 `request_key`를 받는다. 202는 명령을 받아들인 시점의 요약이다. 작업별 같은 키·같은 명령은 최초 응답을 돌려준다. 다른 본문, 맞지 않는 상태·판, 실습 또는 실행기 중지는 409다. 승인 신청이나 원천 편집은 발생하지 않는다.
- 초안은 명시적으로 시작해야 한다. 생성 시 연결이 없었으면 시작 시 연결 판을 묶는다. 시작·재개·재시도와 각 전송 직전·결과 저장 전에 모델 연결 지문, 고정한 원천, 사전·자료·지시 판을 검사한다. 판이 달라지면 같은 작업의 재실행을 막는다. 설정 복원 또는 새 미리보기와 초안이 필요하다.
- `queued → running → completed` 또는 `partial`. 통합 추천은 행별 `review`로 바로 시작하고 검증한 후보를 저장한다. 어느 종류에도 후보가 없으면 `needs_review`다. 재추천도 한 행에 한 번 요청한다. 단계별 호출은 묶음별 계획 후 행별 표준·비표준·자체 검토 순으로 진행하고 근거가 없으면 표준은 `no_evidence`로 건너뛴다. `pause`는 새 전송을 막고 진행 요청 정산 후 `paused`가 된다. `resume`은 대기 단계만 실행한다. `cancel`은 정지 또는 부분 완료 상태에서 남은 대기를 취소하고 이전 결과는 남긴다.
- 시작·재개·재시도에 선택적으로 `budget`을 넣어 지정 항목의 **총한도**를 정한다. 기본은 초안에 명시한 항목만 적용한다. 전송 시도·직렬화 요청 본문 바이트는 옵션 재전송도 예약한다. 시간은 정지 구간을 뺀 실행 시간으로 전송 직전에 검사하며 이미 시작한 응답은 기다린다. 429·503은 단계당 총 3회까지 Retry-After를 적용한다. 인증 오류는 정지한다.
- 서버 시작 시 진행하던 작업은 복구 대기한다. 전송 예약 뒤 결과 저장 전 종료·타임아웃은 `unknown_delivery`다. `retry`는 정지·부분 완료 때 대상 `group_id, line, stage`(계획은 0행, `plan`)를 지정해 실패·검토 미완료·미확인 단계 하나를 다시 대기열에 넣고 작업을 재개한다. 미확인 전송은 `confirm_delivery_risk=true`가 필요하다. 재전송은 추가 비용이 생길 수 있다.
- 상세에 `counts`(상태별 행 수), `last_seq`, `reason`, `usage`(예약 포함 횟수·바이트, 그중 진행 중인 `reserved`·`reserved_bytes`, 경과 초, 제공된 입력·출력 토큰 합계), `remaining`을 포함한다. 일부 사용량 미제공 시 해당 합은 null이다. `GET recommendations/{job}/events?after=0`은 다음 사건 최대 200건과 다음 조회용 `after`를 준다. `GET recommendations/{job}/rows/{line}`은 고정 행, 단계별 결과와 마지막 제안을 준다. 입력이 달라졌으면 `stale`과 빈 현재 제안을 반환한다.

### 대량 작업표와 추가 지시

경로는 `/api/standards/recommendations/{job}` 아래다. 기존 초안·등록 작업과 호환된다.

- 요약의 `progress`는 각 묶음의 `group_id,total,done`, `retryable`은 단계별 `group_id,line,stage,status,reason,conflict`를 준다. 행별 재시도는 최신 세대만 가능하다. 계획과 충돌 대조는 0행이며 서로의 결과를 참조하지 않는다.
- `GET board?filter=all&offset=0&limit=100`은 전체 일치 수와 최대 100행을 반환한다. 원천 경로·묶음·저장명·현재 후보명(`standard`·`nonstandard`, 사전에서 이름이 맞은 용어 `dictionary`, 표준 단어 조합 `composed`)·실행 상태와 적용값·적용 판·신청 번호를 표시한다. `completed`는 검토 완료, `unsupported`는 완료 중 표준 용어 추천도 원문 인용도 없음, `duplicate`는 전체 작업에서 규칙으로 찾은 충돌 행, `stale`은 판 변경, `failed`는 실패·검토 미완료·전송 미확인, `applied`는 신청 가능한 적용 행이다. 후보의 인용·비교·검토 전후는 행 상세에서 읽는다.
- `POST messages`는 `message`(1~2,000자)와 선택적 `lines`를 받는다. 모델을 부르지 않는다. 중복 조회는 `filter`, 이유·차이 질문은 최대 12행의 현재 검토 결과와 검증된 인용·원천 경로·추정 후보를 담은 `answer`다. 원천 행 번호를 쓰며 순번과 혼동될 수 있는 ‘몇 번’, 작업 밖 행, 특정할 수 없는 범위는 `clarify`다. 추가 지시는 체크한 행, 명시한 행 또는 ‘관리번호는 …’처럼 기존 한글명·컬럼·저장명·후보명·적용명과 일치하는 행으로 좁힌다. `suggest`에 대상 `rows`, 재시도 전 최대 전송 수 `estimate`, `job_revision`, `scope_digest`를 준다.
- `POST resuggest`는 확인한 `lines`, 동일한 `message`, 위 작업 판·지문, `request_key`, 선택적 총한도 `budget`을 받는다. 진행·완료·부분 완료 작업의 미신청 완료·검토 미완료·실패 행만 가능하다. 작업 판·행 판·자료·사전·모델과 대상 지문을 다시 검사한다. 계획이 실패했으면 계획 단계부터 재시도한다. 전송 미확인은 확인 없는 재추천으로 우회할 수 없다.
- 추가 지시는 실행한 행과 세대별로 `recommend_instructions`에만 저장하고 상세 `instructions`에서 돌려준다. 질문, 지시 원문과 후보를 사건 로그에 남기지 않는다. 해당 행의 검색부터 다시 한다. 단계별 호출은 저장한 묶음 계획을 재사용한다. 새 지시와 초안 지시를 사용하며 최신 세대의 선행 단계만 읽는다. `steps`에는 이전 기록도 있다. 현재 검토가 실패하거나 대기 중일 때 예전 후보 판으로 새로 적용할 수 없다. 기존 적용값은 직접 다시 적용할 때까지 해당 선택 세대에 연결한다. 통합 대조와 신청은 그 세대를 재검증한다.

### 대량 추천 측정값

`GET recommendations/{job}/metrics`는 조회 시점의 행 상태, 예약 포함 전송량·실행 시간(`usage`), 결과별 합계(`outcomes`), 429·5xx 수, 단계별 전송·요청 바이트와 응답 지연(`stages`), 전체 지연(`latency_ms`)을 반환한다. 지연은 측정값이 있는 전송(`timed`)만 오름차순으로 놓고 백분위별 올림 순번(p50·p95·p99)을 쓴다. 측정 전은 null이다. `first_review_ms`는 첫 실행 대기부터 첫 행 검토 완료 사건까지의 시간으로 중지 시간도 포함한다. 밀리초 기록이 없는 작업은 null이다. `usage.seconds`는 일시 정지 구간을 제외한 누적 실행 시간이다.

`missing`과 `conflict_reasons`는 저장된 미신청 후보와 적용값의 대조 제외 행 수와 사유별 묶음 수다. 사유는 겹칠 수 있다. 집계에서 외부 파일을 다시 읽지 않으므로 적용 전에는 충돌 조회와 행 상세에서 판을 확인한다. `choices`는 직접 보완을 포함한 현재 선택의 후보 종류별 수다. 사람 채택률은 화면에서 직접 평가한 행 수와 수정 없이 채택한 수를 입력한 경우에만 내려받는 JSON의 `human_acceptance`에 포함한다. 비우면 null이다. 집계에는 문서·원문·지시·원천 이름·모델 식별자·요청자·비밀값을 넣지 않는다.

### 묶음별 자료와 검색

- 미리보기와 작업 상세의 `group_scopes`에서 `group_id, system, schema, table, area, documents`를 확인한다. 같은 작업 안에서 선택 자료가 다른 묶음의 테이블 식별자에만 연결되면 기본 목록에서 뺀다. 자료 영역이 작업의 영역 중 하나이고 행에 다른 영역이 지정돼 있어도 뺀다. 공통 자료와 식별자가 없는 자료는 여러 묶음에 들어갈 수 있다. `source_keys`는 일부 대문자 식별자만 담아 자동 분류에 한계가 있다.
- 미리보기·생성에 선택적으로 `group_documents`를 넣는다. 예를 들어 `{"1":[12],"2":[]}`는 첫 묶음에 선택 자료 12만, 둘째에는 문서 없이 진행한다. 지정하지 않은 묶음은 기본 목록을 쓴다. 작업에 없는 묶음이나 선택 밖 자료는 422다. 최종 허용 목록과 검색 규칙 판이 범위 지문에 포함된다. 이 기능 전의 초안은 최초 시작 때 저장된 자료 안에서 기본 목록을 계산한다.
- 계획 응답에서 현재 묶음의 최대 12행에 대한 검색어만 읽는다. 행마다 최대 5개, 각 60자다. 모델이 제시한 작업·문서·추가 명령은 실행하지 않는다. `recommendation_context.Context`의 읽기 범위는 작업·묶음마다 고정된다. 단계별 조회는 최대 12회, 결과 합계 32,768바이트로 제한한다. 동일 조회는 그 문맥 안에서 재사용한다. 시트 조회는 색인의 행 범위가 겹치는 구간을 `unit=passage`로 반환한다. 숨김 시트는 색인 대상에서 빠진다.
- 행 검색은 선택 구간의 컬럼·테이블을 우선하고 열 이름의 단어, 사전 약어에 대응하는 표준어·동의어, 담당자 지시와 계획 검색어로 보완한다. 자료별 상위 구간을 비교해 같은 자료 안의 반복을 줄이고 다른 자료의 근거를 함께 남긴다. 통합 추천은 컬럼 일치가 있으면 최대 4개, 없으면 최대 3개 구간의 ID·자료·위치·일치 이유를 저장한다. 단계별 호출은 최대 8개를 저장하고 후속 단계에서 다시 읽는다. 미리보기의 근거 수는 보완 검색 전 추정치다.
- 원문을 인용한 후보의 `target`에는 실제 인용문·구간·자료·위치와 내용·색인·폴더 설명 지문을 둔다. 비표준의 `basis`는 선택 자료 기반 또는 원천 정보 기반 추정이다. 단계별 호출에서 검토 전후는 서로 다른 결과로 저장한다. 수정 목록 검증에 실패하면 해당 종류의 최초 검증본을 보존하고 `needs_review`로 남긴다. 행 상세의 `steps`는 과거 기록이므로 적용에 쓰지 않는다. 자료가 바뀌면 영향받는 묶음의 현재 제안은 차단하며 실행 중 다른 묶음은 계속 처리할 수 있다. 적용·신청은 아래의 별도 요청이다.

### 대량 후보 통합 검토와 신청

이 절의 경로는 `/api/standards/recommendations/{job}` 아래다. 조회·추천 완료·추가 검토로는 원천과 승인 요청이 바뀌지 않는다. 세 POST는 모두 작업 안에서 고유한 `request_key`를 받는다. 응답 유실 시 같은 본문과 키로 다시 보내면 최초 응답을 돌려준다. 같은 키와 다른 명령·본문은 409다.

**후보와 충돌 조회**

- `GET rows/{line}`의 `input.version`은 초안 당시 원천 판이다. 검토 완료 행의 `candidate_revision`은 작업·행·세대·검토 결과에서 만든 지문이다. `proposal`의 표준·사전 일치·비표준 목록에서 각각 1부터 후보 번호를 센다. 최초 추천과 수정안은 `steps`에서 비교한다. `choice`는 선택한 판·종류·번호, 적용 후 판과 신청 번호를, `selected`는 적용 당시와 내용이 일치하는 원천 값을 준다. 작업 요약의 `applied`는 신청한 행을 포함한 적용 수, `submitted`는 신청한 행 수다. 페이지별 행에도 `applied_version`·`batch`가 있다.
- `GET conflicts?offset=0&limit=30`은 작업 전체에서 아직 신청하지 않은 검토 완료 행을 모은다. 적용 전에는 모든 후보, 적용 후에는 실제 선택값을 비교한다. 용어명·영문명·약어·설명별로 모아 동명 이의 가능성, 규격 차이, 동일 설명의 다른 이름과 중복을 표시한다. 판이 바뀌거나 처리가 끝나지 않은 행은 `missing`에서 확인한다. `total`은 비교 묶음 수다. `items`는 최대 100묶음씩 읽으며 각 묶음의 `members`에는 원천, 행 번호, 인용, 후보 판과 추정 필드가 있다. 설명의 문자열 일치는 의미 동일성의 증명이 아니다.
- `POST conflicts/{conflict}/review`는 목록의 충돌 ID와 본문의 `job_revision`, `request_key`, 선택적 `budget`으로 완료·부분 완료 작업에서 의미 대조를 한 번 요청한다. 단순 중복과 후보 12개 초과는 사람이 확인한다. 공용 대기열의 `reconcile` 단계가 후보 번호·이름·약어·도메인·설명만 보낸다. 서로 다른 행 두 개의 후보 설명 인용을 확인한 의견만 `items[].review.opinion`으로 반환한다. 의견은 업무 자료 직접 인용이나 자동 병합 결정이 아니다. 전송 미확인 시 `retry`에 `stage="reconcile"`, 첫 후보의 `group_id`, `line=0`, `conflict`, `confirm_delivery_risk=true`를 추가한다.

**원천 반영과 신청**

1. `POST rows/{line}/choose`는 `version`(첫 선택은 입력 판, 재선택은 직전 적용 판), `candidate_revision`, `origin`(`standard`·`dictionary`·`nonstandard`), `number`, `request_key`를 받는다. 서버 저장 후보만 선택하며 클라이언트가 인용이나 단어 조합을 지정할 수 없다. `accept_estimates=true`일 때만 후보의 추정 필드를 함께 채운다. `values`로 이름·영문명·약어·도메인·설명(`name, english, abbr, domain, definition`)을 직접 보완한다. 이름 변경 시 단어·영문명·약어·도메인을 다시 계산하고 인용을 떼며 설명을 다시 받는다. 유효한 약어와 설명이 필요하다. 직접 편집한 값이 바뀌면 409의 `detail.differences`를 대조한 뒤에만 `confirm_replace=true`로 확인한다. 성공 응답의 `applied_version`을 보관한다.
2. `POST submit`은 `author`, 선택적 `note`, `request_key`, 중복 없는 전체 `lines`와 각 행의 적용 후 판 `versions`를 받는다. 100행을 넘겨도 한 번에 보낸다. 예를 들어 `{"author":"신청자","request_key":"request-1","lines":[185,186],"versions":{"185":2,"186":2}}`다. 같은 용어의 행은 원천을 모아 한 건으로 신청한다. 테이블이 다른 행을 합치려면 `detail.merge_groups`(합칠 행 번호 묶음)를 확인해 `merge_groups`로 다시 보낸다. 값이 서로 다르거나 원천이 다른 용어에 연결돼 있으면 확인해도 409다. 승인된 용어에 원천을 더하거나 수정할 경우 `detail.existing_terms`의 원천 행 번호와 승인 용어 줄 번호를 대조해 `existing_terms`에 명시한다. 담당자가 각각 확인하고 다시 신청할 때만 해당 필드를 전송한다.
3. 원천·후보·자료·인용·사전 판이 바뀌었거나 이미 신청한 행이 있으면 전체를 거절한다. 승인 대기 용어와 용어명·영문 약어·원천 중 하나라도 겹치거나 원천 자료형이 도메인보다 길면 막는다. 기존 승인 관리에 변경 요청, 원천 상태, 신청 번호, 사건과 응답을 한 트랜잭션으로 저장한다. 응답의 `batch`는 승인 요청 번호, `count`는 용어 수, `rows`는 원천 수다. 승인은 관리자가 기존 승인 키로 별도 처리한다.

### 등록 도우미의 실시간 응답

- `GET /api/standards/ai/status`는 `configured`와 설정된 생성 연결이 있을 때만 `connections[{key,label,model_id,reasoning}]`를 준다. 주소·키와 추론 원문은 전달하지 않는다. 실습에서는 모델을 제공하지 않는다. 연결 목록 조회는 모델을 호출하지 않는다.
- 일반 등록의 `agent`와 `rows/{line}/suggest`, 대량 미리보기와 초안에 선택적으로 `connection`(primary·secondary), `effort`(auto·template·low·medium·high)를 지정한다. 비우면 첫 설정 완료 연결과 해당 연결 설정을 따른다. 임의 주소·모델 ID는 선택할 수 없다. 공유 설정은 바뀌지 않는다. 대량 작업은 선택한 연결과 실제 추론 방식의 지문을 고정한다. 낮음·보통·높음은 `reasoning_effort`를 요청과 템플릿에 함께 보낸다. 일반 등록 화면은 연결의 추론 방식이 `auto`면 `effort=high`를 보낸다. 화면의 통합 추천·요청 분류·용어 설명 작성은 추론을 포함해 32,768토큰을 한 번 요청한다. 한도에 닿지 않았는데 추론만 오고 답이 없을 때만 한 번 더 요청한다. 한도에 닿으면 다시 묻지 않고 422 `code: limit`으로 끝낸다. 게이트웨이가 `max_tokens`나 문맥 길이를 이유로 400·422를 주면 한도를 반으로 줄여 다시 보내고 그 연결의 한도로 기억한다. 대량 작업은 재시도 전에 이전 전송을 정산하고 예산과 입력 판을 다시 확인한다.
- `POST /api/standards/registrations/{rid}/agent`와 행별 `suggest`는 본문에 `stream_key`(무작위 소문자 16진수 32자리)를 넣으면 `text/event-stream`으로 응답한다. 생략하면 기존 JSON 계약을 유지한다. 같은 작업에서 보관 중인 키를 다시 POST하면 409다. 스트림의 `id`는 1부터 증가한다. 행별 `finalize`도 같은 방식으로 받는다. `stage`는 load·plan·search·dictionary·question·standard·nonstandard·combined·describe·waiting·thinking·retry_thinking·retry_format·review·verify 중 실제 수행 단계다. `waiting`은 요청을 보내고 첫 조각을 기다리는 동안, `thinking`은 모델이 추론 조각만 보내는 동안, `retry_thinking`은 추론만 하고 답이 없어 다시 받는 단계다. `retry_format`은 일반 등록에서 문서 근거가 없고 답의 형식을 읽지 못해 후보 하나만 다시 요청하는 단계다. 앞 요청의 미검증 후보 이름을 비운다. `thinking` 사건은 추론 글 조각 `{text, tokens, seconds}`이며 0.2초 간격으로 모아 보낸다. 서버는 추론 글을 저장하지 않는다. `spent`는 모델 요청 하나가 끝날 때의 시간 내역 `{wait, thinking:{tokens,seconds}, answer:{tokens,seconds}}`이다. `wait`는 첫 조각까지의 초, 토큰은 받은 조각으로 어림한 수이고, 조각으로 받지 못하면 `wait`만 있다. `early`는 통합 추천에서 모델을 부르기 전에 사전만으로 낸 후보(제안과 같은 모양, `dictionary`만 채움)다. 다시 받을 때는 앞서 온 `draft`를 버린다. `say`는 요청을 어떻게 볼지 적은 여는 말 한 문장, `found`는 서버가 찾은 사실, `draft`는 모델이 쓰는 중인 후보 이름 `{kind: standard|nonstandard, name}`이다. `delta`는 인용 미검증 답변 조각이다. `result`는 검사를 마친 기존 응답 객체, `failure`는 `{status, message, code?}`다. 오류로 끝나면 초안을 버린다.
- `found`는 `{kind, total, items}`이고 `items`는 최대 4건이다. `evidence`는 업무 자료 구간 `{title, location, source, passage, text, mark}`로, `text`는 컬럼명·검색어·한글명이 실제로 든 문장이고 `mark`는 맞은 글자다. 그런 문장이 없으면 둘 다 빈 글자이고 자료 이름과 위치만 준다. `dictionary`는 맞은 사전 항목 `{name, abbr, term}`이다(`term`이 거짓이면 단어).
- `stream_key`가 있으면 요청 분류, 통합 추천, 질문 답변에 게이트웨이 `stream=true`를 보낸다. 요청 분류에서는 여는 말(`say`), 통합 추천에서는 후보 이름, 질문에서는 첫 필드 `answer`의 문장만 미리 내보낸다. 용어 설명 작성에서는 `definition`의 문장을 `delta`로 내보낸다. 후보의 설명·인용과 검토는 조각으로 보내지 않는다. 여는 말은 ‘~하겠습니다’처럼 할 일을 말한 문장만 받고, 후보 이름은 `result`가 오면 버린다. 게이트웨이가 일반 JSON을 돌려주면 `say`·`draft`·`delta` 없이 결과만 올 수 있다.
- 게이트웨이가 `stream=true`를 400·422·500·502로 거절하거나 아무 내용 없이 끝내면 같은 요청을 스트리밍 없이 한 번 다시 보낸다. 400·422로 거절했거나 빈 응답이 세 요청 잇따르고 다시 보낸 요청이 성공하면, 서버를 다시 시작할 때까지 그 연결에는 스트리밍을 쓰지 않는다. 한 번의 빈 응답은 기억하지 않는다.
- 생성·OCR·리랭커·판단 모델 호출이 응답 없음, 403·407, 5xx로 실패했고 그 호출이 프록시를 거쳤으면 오류 글에 `NO_PROXY` 안내를 붙인다(`netenv.proxy_hint`). 프록시 환경변수가 없으면 Windows 설정의 프록시를 따른다. 상태 코드는 그대로다.
- `DELETE /api/standards/registrations/{rid}/streams/{key}`는 그 요청을 멈춘다(204, 없는 키도 204). 서버는 다음 조각을 받을 때 게이트웨이 연결을 닫고 결과를 저장하지 않으며, 스트림은 `failure {status: 499}`로 끝난다. 게이트웨이가 첫 조각을 보내기 전이거나 스트리밍을 쓰지 않으면 게이트웨이 요청은 끝까지 가고 늦게 온 답만 버린다.
- 브라우저와 서버 사이 연결이 끊기면 `GET /api/standards/registrations/{rid}/streams/{key}?after=번호`로 받은 번호 다음부터 이어 본다. 서버는 완료 뒤 5분 동안 해당 실행을 메모리에 보관한다. 만료 또는 서버 재시작 후에는 410이다. 게이트웨이 응답 자체가 끊긴 경우는 새 생성 없이 실패로 처리한다.
- `GET /api/standards/recommendations/{job}/stream?after=번호`는 커밋한 사건을 순서대로 최대 200개씩 `progress` 배열로 보낸다. 마지막 사건 번호가 SSE의 `id`다. 묶음·행·단계와 검색(search)·사전 조회(dictionary)·전송(sending)·인용 대조(verify) 등을 표시한다. 결과는 기존 요약·작업표·행 상세에서 읽는다. 재연결할 때 요약과 최근 사건을 복원하고 다시 구독한다. 대량 작업표 질문은 저장한 후보를 조회하며 모델을 호출하지 않는다.

### 용어 등록 신청 (2026-12-18)

- 원천 마스터에서 `{lines}`(100행까지) 또는 `{filters}`(아직 매핑되지 않은 행을 앞에서부터 100행)로 넘긴다. 이미 매핑된(`linked`) 행은 `lines`로 직접 골랐을 때만 넘긴다. 작업 생성의 `author`는 선택값이고 기본은 빈 문자열이다. 화면은 묻지 않고 그 브라우저가 기억하는 요청자 이름이 있을 때만 보낸다. 같은 행으로 하던 작업이 목록에 있으면 새로 만들지 않고 그 작업의 `id`와 `reused: true`를 돌려준다. 지운 작업은 다시 쓰지 않는다. 요청자는 최종 신청에 필수다. 최근 목록의 `origin`은 작업 첫 행의 시스템·테이블·컬럼이다. 승인 대기·승인 완료·삭제 행은 넘기지 않는다. `registrations`(넘긴 행·지시·문서·기존 작업 작성자)와 `registration_rows`(행마다 추천 결과)에 둔다. 응답의 `skipped`는 100행을 넘어 넘기지 못한 행 수다.
- `GET …/designs/{id}/registrations`는 남은 행이 있는 작업만 새 작업부터 20개까지 돌려준다. 남은 행은 `missing`·`ready`·`reviewed`·`ai`·`rejected`와 매핑된 상태에서 직접 골라 넘긴 `linked` 행(`revisit=true`)이다. 승인 대기·승인 완료·삭제와 나중에 자동으로 매핑된 행은 세지 않는다. `count`는 남은 행 수, `total`은 넘긴 행 수, `origin`은 남은 첫 행의 원천이다. `states`는 넘긴 행 전체의 상태별 수, `tables`는 넘긴 원천의 `시스템.테이블`을 중복 없이 담는다. 화면은 이 둘로 진행 막대와 작업 이름을 그리고, 없으면 `count`·`total`·`origin`으로 대신한다. 작업 기록은 지우지 않으므로 반려되면 다시 목록에 나온다. `name`은 담당자가 붙인 이름이고 없으면 빈 글이다. 화면은 이름이 없을 때 `tables`를 쓴다. `?closed=true`는 목록에서 지운 작업만 돌려준다.
- `PATCH …/registrations/{rid}`는 `{name}`(60자까지, 비우면 이름 없음)을 저장하고, `DELETE …/registrations/{rid}`는 작업을 목록에서만 뺀다. `POST …/registrations/{rid}/restore`로 되돌린다. 셋 다 `{id, name, closed}`를 돌려주고 원천 행·추천 결과·저장한 용어는 바꾸지 않는다. 승인 키는 필요 없다. 지운 작업도 번호로 열 수 있고 조회 응답의 `closed`가 참이다. 대량 추천도 `…/recommendations/{job}`에 같은 세 요청이 있으며, `queued`·`running`·`pausing`이면 지우기가 409다. 이름과 지움 표시는 `work_marks(kind, work, name, closed)`에 두어 기존 DB의 표를 바꾸지 않는다.
- 조회에서 단어·용어 사전은 선택 자료 목록과 별개다. `linked`는 행의 테이블·컬럼 이름(4자 이상 식별자)이 나오는 업무 자료와 연결된 행 수다. `documents`를 한 번도 저장하지 않았으면 `linked`를 모두 고른 것으로 본다. `PUT`은 `{prompt(2천 자), documents(60개)}`를 저장한다.
- 일반 등록의 조회·통합 추천은 `context`에 선택 자료 ID와 등록된 내용·구간 색인·폴더 설명, 지시, 승인 사전 판의 지문을 담는다. 작업 설정 저장·계획·추천·신청 시 화면이 보낸 지문이 달라지면 409다. 외부에서 파일을 바꿨다면 업무 자료 새로고침 후 반영된다. 선택한 원천에는 `recommendation_context`를 남기며 새 추천으로 바꾸지 않는다.
- `agent`의 입력은 `{message,history,lines,initial,compact?,context?}`이다. 화면은 `compact=true`로 호출한다. 일괄 추천 또는 대상 조건 없는 ‘용어 추천해 줘’ 요청은 지정한 행 번호를 확인하고 모델 계획 없이 진행한다. 대화 이력은 현재 지문과 일치하는 것만 전송한다. 이 작업에 속하는 행만 대상으로 삼는다. `initial=true`는 지정한 행 전체 추천이고 후속 대화는 `suggest`(재추천), `filter`(표시 범위), `answer`(질문)로 나눈다. 결과에는 `lines`와 행별 `queries`, `instruction`이 있다. 중복 조회는 화면의 ‘사전 중복’과 같은 기준으로 서버가 계산한다: 저장한 용어나 새로 제안한 이름이 승인 용어와 이름·약어가 같은 행이며, 추천된 승인 용어 자체는 세지 않는다. `compact=true`이면 ‘승인된 용어와 겹치는 행만 보여 줘’ 같은 요청은 모델을 부르지 않고 `filter`로 답한다. 맞는 행이 없으면 `lines`가 비고 화면은 작업표를 그대로 둔다. 질문은 최대 10행의 저장값·후보 또는 선택 문서에서 인용을 확인하며 문서 인용에는 `target`을 붙인다. 대화는 화면에서 최근 10개 메시지의 마지막 4천 자까지 보낸다.
- 화면은 행별 `suggest`에 `{version,queries,instruction,compact:true,context}`를 보낸다. 원천 식별자, 약어를 풀어 얻은 단어와 동의어, 지시와 검색어로 선택 업무 자료를 검색한다. 컬럼 직접 일치 시 최대 4구간, 없으면 최대 3구간을 고른다. 관련 승인 용어 12개, 단어 10개, 도메인 10개 이내와 그 단어들의 금칙어·유의어 관계(`단어 관계`)를 함께 보낸다. 서버는 답을 용어 사전으로 다시 가른다. **`standard`(표준 용어 추천)는 승인된 용어 사전에 있는 이름만**, `nonstandard`(비표준 용어 추천)는 표준 단어의 새 조합과 사전에 없는 말이 든 이름이다. 모델이 기존 용어라고 답했지만 사전에 없는 이름은 원문 인용이 맞을 때만 `nonstandard`에 남긴다. 인용은 두 쪽 모두 전송한 구간의 연속 원문과 맞을 때만 `target`으로 붙인다. `note`는 `review`로 저장한다. 이름이 맞은 용어와 단어 조합은 서버가 최대 3개까지 `dictionary`로 보완한다. 업무 자료가 없어도 사전을 조회한다. 모델 응답의 영문명·약어는 이 단계에서 쓰지 않는다. 선택 전 대조에 필요한 사전 계산은 로컬에서 한다. 재시도 후에도 추론뿐이거나 출력이 잘리면 422로 해당 행을 알리고 이전 결과를 보존한다.
- 호환 경로는 `compact`를 생략하거나 false로 둔다. `suggest`에 `{version,queries,instruction}`을 보내면 원천 행 판과 지시·문서 변경을 검사한다. 모델이 정한 검색어와 원천 명칭으로 선택 문서 구간을 최대 8개 찾고, 단어·용어 사전을 조회한다. **표준 추천**에는 도메인 후보 최대 80개와 사전 조회 결과를 전달하고 승인된 용어 사전에 있는 이름만 남긴다. **비표준 추천**은 동일한 원천·업무 자료·지시로 새 이름을 제안한다. 근거가 없으면 비표준만 요청한다. 후보가 나오면 한 번 더 검토하며 수정안에도 같은 검증을 적용한다. 오류는 `errors.review`에 남기고 검증되지 않은 수정안은 버린다. `hits`·`matches`·`review`는 근거 구간 수·사전 조회 건수·검토 의견이다. 추천 당시의 행 판과 기본 지시를 `version`과 `prompt`에 보관한다. 본문 없는 기존 호출은 추가 검토를 생략한다.
- **서버 내부 계측**은 선택 사항이다. `app.state.registration_observer`에 함수를 연결하면 `agent`·등록 행 `suggest` 요청별로 `{registration, line, calls}`를 받는다. 계획·질문의 `line`은 null이다. `calls`는 `assist.ask` 단위로 단계(`plan`, `combined`, `describe`, `standard`, `nonstandard`, `review`, `question`), 요청 온도(`temperature`), 지시·입력 항목별 UTF-8 길이, 소요 시간, 응답 오류, 인용 확인·거절 수와 `attempts`를 담는다. 각 전송 시도는 `urlopen` 호출 기준이며 옵션 재시도도 따로 기록한다. 요청은 직렬화한 본문 바이트, 응답은 실제 읽은 바이트(일반 응답 최대 512,000, SSE 전송 합계 최대 16,000,000)다. HTTP 상태, 지연, 출력 한도·잘림, 재시도 여부, 전송·응답 오류와 제공된 `usage` 토큰 수를 기록한다. 누락·잘못된 사용량은 항목별 null이다. 시도 수로 게이트웨이 도착 여부를 확정할 수 없다. 모델명·본문·경로·키를 수집하지 않으며, 계측치는 API 응답이나 저장한 추천에 추가하지 않는다. [합성 비교](STANDARDS_AGENT_DESIGN.md#현행-합성-기준표)
- 일반 등록과 새 대량 작업의 두 추천 열, 원천 마스터의 자동 추천은 승인 단어를 기준으로 띄어 쓴다. 숫자는 앞에 붙인다. 같은 점수로 나뉘는 사전 해석과 미등록 구간의 기존 공백은 유지하되 미등록 한 음절은 아래 기준을 쓴다. 직접 입력과 근거 인용문은 보정하지 않는다. 비표준은 등록 단어의 새 조합과 미등록 표현을 모두 허용한다. 공백·대소문자 차이만 있는 중복과 승인 용어명은 제외한다. 유형·구분 후보와 같은 이름에 코드·번호가 더 붙은 후보가 함께 오면 구체적인 이름을 앞에 둔다. 단서가 없으면 빈 배열도 정상이다.
- 미등록 한글 한 음절이 남으면 이웃한 두 음절 이상 한글 단위와 묶어 검토한다. 한 글자 승인 단어·용어, 동의어·금칙어, 숫자·영문은 이 보정에서 제외한다. 양쪽이 다 가능하면 붙어 있던 쪽, 묶은 말이 승인 용어인 쪽, 반대편 단어가 원천의 같은 위치 약어·영문명과 일치하는 쪽(마디 수가 맞을 때), 반대편이 분류어인 쪽 순이다. 합친 말은 단어 사전에서 승인될 때까지 미등록이다. 동점이면 그 구간을 `kind=unknown, uncertain=true`로 표시해 사람이 경계를 정하도록 한다.
- 후보 수는 모델이 정하고 각각 5개까지다. 영문명·영문 약어는 유일한 동명 승인 용어의 값을 우선하고 나머지와 단어 조합은 단어 사전으로 계산하고(사전에 없는 말이 있으면 비우고 `unknown`), 도메인은 마지막 단어의 도메인 그룹이 한 가지면 채우고 선택지는 `domains`, `compare`는 이름이나 약어가 같은 승인 용어다. 모델은 영문명·약어를 제안하지 않는다. 단계별 호출에서 제안한 도메인은 복수의 승인 규격 중 일치하는 값만 `draft_fields`에 담는다. 후보의 `pieces`는 이름을 이루는 말 `{text, kind, name}`이고 `kind`가 `word`·`digits`면 표준, `unknown`·`synonym`·`forbidden`이면 비표준 단어다(승인된 용어는 빈 목록). `cautions`는 금칙어 관계인 표준 단어를 썼을 때의 확인 문구다. `comparison`은 원천과의 의미 차이에 대한 AI 의견이며 `compare`는 사전 대조 결과다. 오류는 `errors.standard`·`errors.nonstandard`에 남기고 다른 쪽 추천은 유지한다.
- 통합 추천이 모델 때문에 실패하면 사전만으로 낸 후보를 `errors.model`(까닭)과 함께 그 행의 추천으로 남긴다. 같은 맥락에서 이미 받은 추천은 덮지 않는다. 연결·출력 한도 오류는 다음 일괄 추천의 대상에 든다.
- 업무 자료 구간이 없는 일반 통합 추천은 인용 없이 묻는다. JSON·추천 목록을 읽지 못하거나 적혀 있는 후보 중 유효한 이름과 설명이 하나도 없으면 행 판과 맥락을 확인하고 한 번만 `terms` 배열로 다시 묻는다. 정상 빈 배열, 추론·출력 한도, 중지·연결 오류, 문서 인용 경로와 대량 작업에는 형식 재요청을 하지 않는다. 형식 오류가 반복되면 422(실시간 응답은 `code=format`)로 끝낸다. 기존 성공본이 없으면 사전 후보가 비어 있어도 `format_error=true`와 `errors.model`을 남긴다. 맥락이 그대로면 미완료 행 재추천에서 제외하고 필요할 때 행별로 다시 요청할 수 있다.
- `POST /api/standards/registrations/{rid}/rows/{line}/finalize`는 신청 검토를 열 때 고른 행마다 부른다. `{version,context?,connection?,effort?,stream_key?}`를 받아 확정 용어의 영문명·영문 약어·도메인을 사전으로 채우고 용어 설명을 모델로 쓴다. 직접 입력한 값은 바꾸지 않는다. 승인된 용어면 사전의 설명을 쓰고 모델을 부르지 않는다. 같은 맥락에서 고른 AI 후보의 설명도 그대로 쓴다. 인용할 자료가 없으면 구성 단어의 뜻으로 쓰고 `notice`로 알린다. 같은 이름·약어·도메인·맥락으로 만든 설명은 다시 만들지 않는다. 다른 행에는 선택한 업무 자료가 없을 때 같은 규격으로 인용 없이 생성한 설명만 빈칸에 쓴다. 직접 입력한 값과 선택한 후보의 설명·인용은 다른 행으로 옮기지 않는다. 응답은 갱신한 행에 `domains`(고를 수 있는 규격)와 `notice`(설명을 만들지 못한 까닭, 없으면 빈 글)를 더한 것이다. 확정 용어가 비었으면 422, 비표준 단어가 있거나 판·맥락이 바뀌었으면 409다. 모델이 없어도 사전 값은 채운다.
- 작업 조회에는 `words`(단어 사전의 판, 단어 신청의 `base`)와 `pending_words`(승인 대기 중인 새 단어), 행별 `pieces`가 있다. 고른 업무 자료 가운데 그 뒤 지워진 것은 빼고 `removed_documents`에 수를 준다(2026-12-27).
- `PATCH /api/standards/registrations/{rid}/rows/{line}`은 `{version,field,value}`를 받는다. `standard`·`nonstandard`·`name`은 같은 확정 용어 `name`을 수정하고 어느 열에서 직접 입력했는지 `manual_column`에 기록한다. 후보 목록은 보존한다. 이름 변경 시 저장값의 인용·연결을 해제하고 사전에서 관련 값을 다시 계산하며 직접 입력한 값은 유지한다. `english`·`abbr`·`domain`·`definition`은 해당 값과 출처만 바꾸며 이름을 넣기 전에도 저장할 수 있다. 약어는 대문자로 정리한다. 성공 시 새 판·출처·대조 결과가 있는 행을 반환한다. 작업 범위 밖이면 404, 잠금·판 충돌이면 409, 입력 오류는 422다. 승인 요청에서 명시적으로 입력한 영문명은 기존 용어에도 반영하며 묶을 행의 비어 있지 않은 영문명이 서로 다르면 409다.
- `choose`는 `{line, version, name, english, abbr, definition, domain, origin, target?, context?, confirm_replace?}`로 그 행에 적는다. 직접 입력한 값이 바뀌면 같은 이름의 추천도 `confirm_replace=true`가 있어야 한다. 빈 영문명·약어는 사전으로 계산한다. 통합 후보 선택 시 자료 지문과 저장한 후보를 다시 확인한다. `origin`은 산출 기준(`AI 표준 용어 추천`·`AI 비표준 추천`·`용어 사전`·`단어 조합`·`직접 수정`)이 된다. `standard`는 승인된 용어만 받고, 인용이 있으면 3자 이상 원문을 다시 확인한다. 등록 작업 조회와 선택 응답의 행별 `compare`는 저장한 이름과 약어로 대조한다. 화면은 `submit`에 `{author, note, lines, versions, context}`를 보내 최종 검토한 행만 신청한다. `versions`는 행 번호별 판이며 신청 대상이나 판이 다르면 409다. 기존 호출처럼 판을 생략할 수 있으며 행 생략 시 신청 가능한 전체를 대상으로 한다. 새 용어에 표준 단어가 아닌 말(미등록·동의어·금칙어)이 있으면 409로 거절한다. 그 말을 먼저 단어로 신청해 승인받아야 한다. 이미 승인된 용어 이름은 예외다. 신청에는 인용 또는 `… · 검증된 인용 없음`이 주의 항목으로 붙고, 영문명은 고른 값을 쓴다.
- 승인 관리의 용어 신청(`changes?kind=terms`)에는 `compare`(용어명·영문명·약어 중 하나가 같은 다른 승인 용어)가 붙는다. 원천 매핑의 `change_id`가 이 신청을 가리키면 연결된 첫 행의 `mapping`(line·column·system·table·datatype·korean·basis)을 내려준다. 신청 한 건에 원천이 여러 개일 수 있다. 연결이 없으면 신청한 용어의 첫 원천을 표시하고 행 번호와 원천 전용 정보는 비운다. 모든 원천은 신청 당시의 before·after를 펼쳐 확인한다. 용어 탭의 열 필터에 `column`·`system`·`table`·`datatype`·`korean`(표시한 대표 원천), `description`·`abbr`·`domain`·`words`·`english`(신청값, 삭제는 이전 값)를 추가한다. 전체 검색은 다른 원천도 찾는다.

### 유의어 추천 (2026-12-23)

- `ai/similar`는 단어마다 이름·정의의 두 글자 조각이 겹치는 다른 표준 단어 20개로 후보를 좁히고 다섯 단어씩 모델에 묻는다. 이미 유의어·동의어·금칙어인 말, 승인 대기 중이거나 반려된 유의 관계는 뺀다. 모델이 후보에 없는 단어를 고르면 버리고 단어마다 3쌍까지다. 겹치는 단어가 없어 묻지 않은 단어는 `skipped`다.
- 화면은 찾은 쌍을 모두 양쪽 단어의 `similar`에 더하는 셀 수정 신청(`mode=cells`)으로 올리고, 고른 이유를 `reasons`로 보낸다. 승인 전에는 단어 목록의 `similar_pending`으로만 보이고, 관리자가 승인 관리의 단어 탭에서 확정하거나 반려한다.

### 원천 마스터의 편집과 신청

- `columns`는 기본으로 저장 없이 전체 행을 반환한다. `shared=true`이면 `label`, `area`(업무 영역), `source`(자료 번호), `system`, `table`을 받고 `designs`와 `design_rows`에 작업표를 만든다. 원본 파일과 표본 값은 저장하지 않는다. 응답의 `samples`는 최초 요청에서만 행 번호별로 반환한다. 영문명·약어와 기존 원천으로 승인 용어를 찾고 단어 사전으로 조합한다. 마지막 단어의 도메인이 한 가지면 빈 도메인을 채운다.
- **열 필터**(엑셀식 머리글 필터, 사전 표·작업표·승인 관리 공통, 구현 `app/standards/column_filters.py`): `column_filter`는 `{열: {mode:"contains", text} | {mode:"values", values:[…]}}` JSON이다(열마다 하나, 값은 최대 50개·글자 포함은 200자). 열은 사전은 표의 열 키(`name`·`abbr`·`domain`·`sources` 등), 작업표는 `column`·`state`·`name`·`definition`·`abbr`·`domain`·`system`·`table`·`words`·`basis`·`datatype`·`schema`·`korean`, 승인 관리는 `action`·`kind`·`name`·`author`·`label`·`batch`·`reviewer`·`status`·`content`다. 비교는 NFC·앞뒤 공백·대소문자를 무시하고 값 선택의 빈 문자열은 '빈 값'이다. 작업표 열은 AI 초안이 있으면 셀에 보이는 초안 값으로 거른다. 열 필터는 검색어·시스템·상태 같은 기존 조건과 **함께(AND)** 페이지를 나누기 전에 적용하므로 `total/matched/ready`와 신청 범위(`requests`의 `filters`, `targets`)도 같은 조건을 따른다. `facet=<열>`을 주면 목록 대신 그 열의 선택지 `{values, partial}`를 준다(다른 조건은 모두 적용하고 그 열의 조건만 뺀다. 값은 대소문자를 무시해 하나로 모아 최대 50개, 160자를 넘는 값은 빼고 `partial=true`), `value_q`는 선택지를 거르는 글자다. 모르는 열·깨진 JSON·빈 조건은 `422`.
- `designs/{id}`는 `q`, `system`, `table`, `state`, `column_filter`, `offset`, `limit`(기본 100, 최대 200)으로 조회한다. `counts`는 표 전체, `matched`와 `ready`는 필터에 맞는 행과 그중 신청 가능한 행 수다. 검색어는 공백으로 나누어 모두 일치해야 한다. `PATCH`의 `edits`는 행마다 `line`, `version`, `values` 또는 `accept=true`를 담는다. 한 행이라도 바뀌었으면 전체를 되돌린다. 승인 대기와 승인 완료 행은 잠긴다.
- `targets`는 미검토 중 용어·약어·설명이 비어 있는 행 번호와 판을 반환한다. 원천 마스터 화면은 `targets`·`suggest`를 부르지 않는다(AI 추천은 '용어 등록 신청'). 예전 작업표에 저장된 초안은 화면에서 적용할 수 있다. `suggest`는 명시적으로 요청한 행의 초안을 저장한다. 연결한 자료의 일치 구간을 같은 영역에서 우선하고 인용을 확인한다. 표본 추정은 `allow_inference`와 표본, 명칭만으로 추정할 때는 `allow_name`이 필요하다. 적용 전에는 검토값과 분리한다.
- `requests`는 `author`, `note`, `revision`과 `lines` 또는 `filters`·`count`를 받는다. `ready`·`reviewed`만 신청한다. 용어명이 같은 행은 원천을 모아 용어 한 건으로 신청하고, 승인된 용어와 이름이 같으면 그 용어에 원천을 더한다. 빈칸은 다른 행의 값으로 채운다. 약어·도메인·설명·영문명·단어 조합이 행끼리 다르면 409이고 그 용어의 행을 함께 보류한다. 승인된 용어에 원천을 더할 때는 승인된 값과 다른 행만 보류한다(원천이 이미 연결된 행은 그 용어의 값을 고치는 신청으로 본다). 자료형이 도메인보다 긴 행도 그 행만 보류하고 추천을 함께 보인다. 약어가 다른 용어와 같은 행도 보류한다. 다른 용어에 연결된 원천도 409다. `requests/check`는 그런 행을 처음 하나가 아니라 모두 찾아 `{dictionary_version, rows, ready, terms, held, held_lines(보류할 행 전부), conflicts_total, conflicts:[{lines(앞 50개), count, name, message, fields}]}`(앞 200건)로 돌려준다. 화면은 `requests`에 검사 때 받은 `dictionary_version`을 보낸다. 보류할 때는 `held`와 `held_lines`도 함께 보낸다. 사전 판, 보류 수 또는 보류 행 번호가 달라지면 409다. 보류한 행은 상태를 바꾸지 않아 고친 뒤 다시 신청한다. 신청할 때 AI 인용은 지금 자료에서 다시 찾고, 없으면 인용을 빼고 확인 사항에 적는다. `changes`는 `kind`로 사전을 거를 수 있다. 관리자의 처리 결과는 연결한 작업표 행에 반영된다. 반려된 행은 수정 후 다시 신청한다.
- 단어의 영문명·약어는 공백과 로마자 대소문자를 정규화해 중복 검사한다. 동의어와 표준 단어 이름이 겹치는 경우도 양방향으로 확인한다. 금칙어는 다른 표준 단어의 이름과 같아도 된다(자기 이름만 막는다). 동의어로 등록된 말을 `add`로 신청하면 단어 정의가 있고 원래 단어의 정의와 다를 때만 받으며, 원래 단어의 동의어에서 빼는 변경을 같은 묶음에 더한다. `words/check`의 `notice`가 이것을 미리 알린다. 신청과 승인 때 모두 변경될 사전을 검사하고 기존 충돌과 무관한 변경은 허용한다.
- 화면이 열려 있을 때 10초마다 작업표 목록 또는 `updates`의 변경 번호를 확인한다. 웹을 통해 반영한 변경이 대상이다. 탐색기에서 파일을 직접 바꾼 경우에는 업무 자료 목록을 새로 읽어 색인을 맞춘다.

### 관계 탐색과 직접 연결

- `focus`는 선택한 항목이다. `nodes`의 각 이웃에는 종류·표시명·관계(`via`)와 다음 조회에 쓸 행 또는 경로·지문이 있다. 승인된 단어 조합과 분류어 규격은 승인 영향 분석과 같은 규칙을 쓴다. 원천과 문서에서 사전으로 돌아갈 때도 용어명만으로 행을 합치지 않는다.
- `hits`에는 자료 번호, 구간 번호·위치, 파일 지문, 해당 구간의 한 줄, 일치한 글자와 근거 종류, 용어 행 및 직접 연결 여부가 있다. 원천 경로와 테이블·컬럼 일치를 먼저 보이고 단독 컬럼·약어·용어명은 후보로 취급한다. `source`를 조회하면 그 자료에 나타난 용어와 직접 연결한 자료를 준다.
- 연결 요청은 `{line,version,source,digest,passage,quote,enabled}`다. 서버에서 자료 색인을 맞춘 뒤 승인 사전 지문, 파일 지문, 자료·구간과 인용 줄을 확인한다. `term_evidence`에 용어 식별자, 파일 경로와 내용을 묶은 지문, 구간 위치와 인용 줄의 SHA-256을 보관한다. 사전 승인과 자료 간 연결(`source_links`)은 독립적이다. 파일이나 용어 식별자가 달라진 경우 예전 연결을 새 대상에 붙이지 않는다.

### 실습 사전과 승인 대기 조회

- `GET /api/standards/dictionary`의 `practice_available`은 일반 사전에서 합성 파일이 준비된 경우에 참이다. `POST /api/standards/practice/start`를 누르면 합성 Excel과 MD·TXT 파일을 복사해 별도 폴더에 사전과 대기 요청을 만든다. 준비가 끝나야 폴더를 옮기며 기존 실습 사전은 다시 쓰지 않는다. 이전 실습에는 최초 한 번 비어 있는 경로에 추가 인터뷰와 시험 메모만 복사한다.
- 실습 화면은 `/?view=dictionary&practice=1`에서 열린다. 실습 요청은 파일 입출력과 원본을 포함해 `/api/standards/practice/…`로 보낸다. 같은 표준 라우터에 전용 저장소와 모델 미연결 상태를 전달한다. 준비 전에는 409가 돌아온다. 공유 사전의 키와 허용 폴더는 쓰지 않는다. 실습 승인 키는 이 저장소에서만 사용하며 브라우저에 저장하지 않는다.
- 실습의 파일과 승인 이력은 `runtime/standards-practice/standards`에 저장한다. 용어 점검용 기존 26행 파일과 `samples/standards/실습`의 지정된 합성 파일만 복사한다. 실습의 업무 자료, 결과와 승인 이력도 처음 연 뒤에는 독립적으로 유지한다.
- 대기 조회에서 `batch`를 생략하면 모든 묶음이 나온다. `q`는 신청 사유도 검색한다. 단어·도메인 수정과 삭제의 `linked_terms`는 현재 승인본에서 해당 단어나 규격을 쓰는 용어 수다. 승인 시 실제로 바뀌는 행은 `review/impact`에서 별도로 계산한다.

### 붙여 넣은 표

- 탭이 있으면 TSV, 없으면 줄마다 쉼표 수가 같을 때만 CSV, 그 밖에는 한 줄에 한 칸이다. Excel이 큰따옴표로 감싼 칸(칸 안 줄바꿈·탭)은 한 칸이다. 한 번에 2천만 자·10만 행까지.
- 첫 줄에 맞는 열 이름이 없으면 앞 10줄에서 열 이름이 둘 이상 맞는 첫 줄을 머리글로 보고 그 위 줄(시트 제목 등)은 뺀다. 한 열만 맞는 줄은 값일 수 있어 머리글로 보지 않는다. 응답의 `header_line`이 머리글 줄 번호다(머리글이 없으면 `null`).
- 머리글은 모든 필드에서 별칭과 같은 칸을 먼저 잡고, 남은 필드만 별칭을 품은 칸(`한글 용어명(논리)`)을 본다. 비교할 때 띄어쓰기·밑줄·괄호·대소문자는 무시한다(`구성_단어_ID` = `구성 단어 ID`). 첫 줄의 어떤 칸이라도 맞으면 머리글로 본다. 필수 열을 못 찾으면 남은 첫 열을 쓴다. `has_header`·`columns`를 주면 그대로 쓴다(`columns`는 `{필드: 열 번호|null}`).
- 결과 `rows`는 머리글 다음 줄부터 붙여 넣은 순서다. 빈 줄도 남기고(`codes: ["empty"]`, `status: "empty"`), `line`은 붙여 넣은 글의 줄 번호다.

| 사전 | 필드(별칭 예) | 자체 점검 `issues[].code` |
|---|---|---|
| `words` | `name` 단어명(필수), `abbr` 영문 약어, `english` 영문, `synonyms` 동의어(이음동의어, 표준 단어로 쓰지 않는 말), `similar` 유의어(뜻이 가까운 다른 표준 단어), `forbidden` 금칙어(이 단어 대신 쓰지 않을 말, 다른 표준 단어의 이름이어도 된다), `id` 단어 ID(유효한 번호는 유지), `description` 단어 정의, `classifier` 분류어 여부(Y/N 또는 미지정), `note` 비고, `deleted` DEL_YN(삭제여부). `관련 시스템`·`용어 연결 현황` 열은 계산 열이라 읽지 않는다 | `missing_name`, `missing_abbr`, `abbr_format`, `duplicate_name`, `repeated`, `shared_abbr`, `alias_is_word`, `invalid_classifier`, `invalid_deleted`, `similar_unknown`, `similar_one_way` |
| `domains` | `name` 도메인 그룹(분류어, 필수), `domain` 표준 도메인, `format` 형식(I·C·V·DTM·BIG·N·B), `type` TYPE, `length` LENGTH, `note` 비고, `deleted` DEL_YN. 명과 V10 또는 명과 명 V10은 같은 규격이다. 표준 도메인이 비면 형식과 LENGTH로 만들고(`N`+`12,2` → `N(12,2)`), 형식·TYPE·LENGTH가 비면 표준 도메인에서 채운다 | `missing_name`, `missing_domain`, `repeated`, `invalid_deleted`, `unknown_format`, `format_mismatch` |
| `terms` | `name` 용어(필수), `abbr` 영문 약어, `words` 단어 조합, `english` 영문명, `domain` 도메인, `description` 용어 설명, `id` 용어 ID, `sources` 원천 매핑 현황, `note` 비고, `deleted` DEL_YN. `관련 시스템`은 계산 열이라 읽지 않는다 | `missing_name`, `missing_abbr`, `abbr_format`, `invalid_source`, `dotted_column`, `missing_system`, `system_only`, `duplicate_term`, `joined_term`, `shared_source`, `same_english`, `same_abbr`, `invalid_deleted` |

- 원천은 `{system, table, column}` 배열로 보존한다. 스키마는 두지 않는다(2026-12-29). 경로는 앞의 점 두 개로만 시스템·테이블·컬럼을 나누고 그 뒤의 점은 컬럼명의 일부로 읽는다(`dictionary.read_path`, 되쓰기는 `source_path`). 점이 셋 이상이면 막지 않고 읽은 테이블과 컬럼을 `dotted_column`으로 알린다. 시스템과 테이블에는 점을 쓸 수 없다. 스키마 칸이 있던 판(2026-12-27)에서 저장한 용어의 원천은 처음 열 때 한 번 세 칸으로 옮긴다(`store.drop_schemas`): 원천 마스터에 그 스키마로 적힌 행이 있으면 스키마를 빼고, 없으면 이어 붙인 글은 그대로 두고 칸만 다시 나눈다. 원천 매핑 한 칸에 쉼표·줄바꿈으로 여러 경로를 적거나 원천마다 줄을 나눈다. 시스템·테이블·컬럼을 나눈 열에는 한 칸에 하나만 적는다. 원천 칸은 NFKC로 읽고(전각 점·쉼표는 점·쉼표) 폭 없는 글자를 뺀다. 원천 매핑 현황 열을 찾으면 별도 시스템·테이블·컬럼은 머리글이 별칭과 일치하거나 사용자가 직접 지정한 열만 읽는다. ‘테이블 수’ 같은 부분 일치는 제외한다. 별도 열은 테이블과 컬럼이 다 있어야 경로가 된다. 한 열에만 점이 든 값이 있으면 그 값을 경로로 읽는다. 시스템만 있으면 원천으로 넣지 않고 그 행의 원천에 없는 시스템이면 `system_only`로 알린다. `테이블.컬럼`과 `.테이블.컬럼`은 시스템이 비어 있음을 알린다. 시스템이 비고 컬럼명에 점이 있으면 앞의 점을 남긴 `.테이블.컬럼`으로 쓴다. 사전 미리보기의 `blocking_error`는 전체 행에서 처음 발견한 신청 차단 오류(`invalid_source`, `invalid_classifier`, `duplicate_term`, `missing_domain`)의 문구이며 없으면 `null`이다. 잘못된 원천은 줄·이름·읽은 값·셀 주소·머리글과 누락 항목이나 구분 기호가 든 칸을 표시한다. 신청 API도 같은 문구로 422를 반환한다. Excel 내려받기는 원천을 쉼표로 잇고 사전마다 고정 열(화면 열 + 단어 조합·도메인 + DEL_YN, 삭제한 항목 포함)을 쓴다. 내려받은 Excel을 그대로 다시 넣으면 바뀐 항목이 없다.
- DEL_YN(삭제여부) 열이 Y인 행은 버리지 않고 삭제 상태로 읽는다(모든 사전, 앞뒤 공백·대소문자 무시). 미리보기의 `count`는 쓰는 항목, `deleted`는 삭제 상태 행 수다. 같은 이름이 삭제 행과 쓰는 행으로 함께 있으면 쓰는 행을 둔다.
- `cleanups`는 정의 앞 검토 문구 후보(`line, before, prefix, after`)다. 규칙은 검토·수정 요청 등이 든 맨 앞 괄호만 찾는다. 사용자가 AI로 확인하면 제외 행을 빼고 한 번에 최대 10행의 정의 앞 500자를 모델에 보낸다. 원문에 정확히 일치하는 앞부분만 제안한다. `next`는 다음 요청의 offset 또는 null이다. 사용자가 선택한 `prefixes`(행 번호 → 제거 문구)를 신청할 때 서버가 다시 검사한다. 원본 파일은 그대로 두며 뺀 문구는 승인 요청의 주의 항목으로 남긴다.

### 한글명 → 영문 약어 (`abbreviate`)

- 띄어쓰기·밑줄은 나누는 자리다. 그 안은 단어 사전(이름·이음동의어·금칙어, 띄어쓰기 무시·로마자 대문자)으로 나누고, 사전에 없는 글자 수 → 조각 수 → 표준단어가 아닌 말의 수가 가장 작은 나누기를 고른다. 이어진 숫자는 한 조각이고 앞 약어에 붙는다.
- 행: `{line, name, given, given_source: input|terms|null, abbr, standard_name, length, pieces:[{text, kind: word|synonym|forbidden|digits|unknown, name, abbr}], options, codes, term, duplicate_of?}`. `given`은 붙여 넣은 기존 약어 열, 없으면 용어 사전에서 같은 이름의 약어다. `options`는 결과가 다른 나누기가 둘 이상일 때만(최대 8개).
- `codes`: 사람 확인 `unknown_word`(약어 비움)·`ambiguous`·`no_abbr`, 주의 `forbidden`·`differs`·`duplicate`(이음동의어를 바꾼 한글명이 다른데 약어가 같음)·`too_long`, 안내 `synonym`. `counts`는 `total, ok, person, warn`과 코드별 수다.

- `new_words`: 사전에 없는 조각(`kind: unknown`)을 모은 신규 단어 후보 `[{text, count, names(앞 5개), lines(앞 50개)}]`. `count`는 그 조각이 나온 줄 수이고, 많은 순·먼저 나온 순이다. 사전에 없는 말이 이어지면 한 조각이라 한 후보다.

### 올린 파일 (`file`)

- **보내는 모양:** 화면은 파일을 브라우저에서 메모리로 읽은 뒤(`FileReader.readAsArrayBuffer`) 그 바이트를 본문 그대로 보낸다(`application/octet-stream`, 파일 이름은 주소의 `filename`, `api.readSheetFile`). 고객사 보안 프로그램이 브라우저의 multipart 파일 전송을 막고, 날 바이트 본문은 통과시켰다([결정](DECISIONS.md) §2.8). 크기 제한은 없다. 화면은 실패를 단계로 나눠 알린다: 브라우저가 파일을 읽지 못함(보내기 전), 보냈는데 이 서버의 응답이 아님(HTTP 상태와 형식), 전송이 끊김(그때 `GET /api/standards/dictionary`로 서버가 켜져 있는지 따로 물어 '전송만 막힘'과 '서버에 연결 안 됨'을 가린다), 서버가 읽지 못함(서버의 `detail`).
- `app/standards/sheet_file.py`가 표준 라이브러리로 읽는다(`--lite`에도 된다). 시트 순서·이름·숨김(`hidden`)을 그대로 돌려주고, `selected`는 글이 있는 첫 숨기지 않은 시트다. 화면은 사전·용어 점검에서 이름에 '단어'·'용어'가 든 시트를 먼저 고른다.
- 줄은 Excel 행 번호와 맞춘다(중간 빈 행은 빈 줄, 끝의 빈 행·열은 뺀다). 공유 문자열·서식 있는 글(읽는 법 표시 `rPh`는 뺌)·inline 글·불리언·오류 값·수식의 저장된 결과를 쓰고, 수식은 계산하지 않는다. 숫자는 정수면 정수로, 아니면 15자리까지. 날짜 서식(기본 14~22·45~47, 사용자 서식의 y·d)인 칸은 `YYYY-MM-DD`(시각이 있으면 `HH:MM`까지), 1904 날짜 체계도 따른다.
- 글은 TSV다(칸 안 줄바꿈·탭·큰따옴표는 큰따옴표로 감쌈). 이 글을 그대로 `preview`·`proposals`·`terms/check`·`abbreviate`·`interpret`의 `text`로 보낸다. CSV·TSV·TXT는 UTF-8(BOM)·CP949·UTF-16 순으로 풀어 그대로 돌려준다.
- 사전·원천 표 가져오기에서 거부: Excel 97-2003(.xls)·바이너리 통합문서(.xlsb)는 'xlsx로 다시 저장'을 안내한다. 통합문서 앞에 UTF-8 BOM이 있으면 제거한다. 확장자가 xlsx·xlsm인데 ZIP(`PK`)으로 시작하지 않으면 암호·문서 보안(DRM)일 수 있다고 알리고 앞 8바이트를 16진수로 보인다(어느 보안 제품인지 가리는 데 쓴다). DTD·엔티티 선언과 Excel의 셀 범위 밖 좌표는 거절한다. 시트와 공유 문자열은 순서대로 읽고, 500만 칸을 넘는 희소 표는 각 행 마지막 값 뒤의 빈 칸을 생략한다. 전송 중 바이트 진행률을 보이고 큰 파일은 `GET file/progress?transfer=…`로 현재 XML의 읽은 비율을 표시한다. 처리 종료 시 진행 정보는 지운다.

### 가져올 폴더 (`folder`)

- 브라우저의 파일 전송을 보안 프로그램이 막는 PC용이다. 서버(사전 PC)가 자기 디스크의 폴더를 읽는다. 폴더는 `DOCOPS_STANDARDS_FOLDERS`(`;`로 여럿, 공유 폴더 경로도 됨)이고, 비우면 기준 폴더(0번)와 데이터 폴더의 `standards/inbox`(1번)다. 화면에서 경로를 받지 않는다.
- 목록은 xlsx·xlsm·csv·tsv·txt만, 하위 폴더 두 단계까지, 500개까지다(넘으면 `truncated`). `.`·`~$`로 시작하는 이름은 숨긴다. 읽기는 폴더 번호와 상대 경로를 받아 실제 경로로 풀고(링크 포함) 폴더 밖이면 `404`다. 크기 한도와 읽기는 `file`과 같다.

### 용어 사전 점검 (`terms/check`)

- 필드는 `terms` 필드에 `length` 단어 수(LEN), `word_ids` 구성 단어 ID, `word_definitions` 구성 단어 정의를 더한 것이다. 머리글이 `ID·용어·단어 조합·LEN·유형·영문명·약어·용어 설명·…·구성 단어 ID·구성 단어 정의`인 시트는 고르지 않아도 모두 맞는다. 다른 열(유형·발생 빈도 등)은 읽지 않고 결과 시트에 그대로 남긴다.
- 단어: `단어 조합`이 있으면 `+`로 나눈 칸마다, 없으면 용어를 띄어쓰기마다 단어 사전으로 나눈다(영문 약어와 같은 나누기). 한 칸이 여러 단어면 나누고 `split`(안내)을 단다.
- 행: `{line, name, standard_name, words_given, pieces, words, length_given, length, abbr_given, abbr, abbr_diff:[{word, given, expected}], english_given, english, word_ids, word_definitions, fill, codes, notes, status: ok|person|warn|empty}`. `abbr`·`english`는 단어 약어·영문명을 이은 값, `word_ids`는 단어 ID를 `+`로 이은 값(모든 단어에 ID가 있을 때), `word_definitions`는 `단어: 정의` 줄들이다. `notes`는 사람이 읽는 점검 내용이다.
- `codes`: 사람 확인 `missing_name`·`unknown_word`·`combo_mismatch`(단어 조합을 이은 것이 용어와 다름)·`ambiguous`·`no_abbr`, 주의 `abbr_differs`(약어 마디 수가 같으면 다른 마디를 `abbr_diff`로)·`length_differs`·`english_differs`(대소문자·띄어쓰기 무시)·`registered_name`(승인된 용어 사전에 같은 이름. 이음동의어·금칙어를 바꾼 이름도 본다. 줄의 ID와 이름이 그 항목과 같으면 자기 줄이라 빼며, 사전 시트를 다시 점검할 때 그렇다)·`registered_abbr`(적은 약어, 비었으면 사전으로 만든 약어를 승인된 다른 용어가 씀)·`missing_abbr`(약어 열이 있는데 빈 칸)·`forbidden`·`duplicate_name`·`duplicate_abbr`·`duplicate_source`(다른 용어와 같은 원천)·`registered_source`(원천이 승인된 다른 용어에 연결됨)·`too_long`, 안내 `synonym`·`split`·`added_source`(같은 용어의 다른 원천이라 신청하면 합침). 표준화한 이름과 원천이 모두 같을 때 `duplicate_name`이다. 입력한 영문명은 duplicate_english와 registered_english로 표 안과 승인 사전의 중복을 각각 알린다.
- 단어를 확정하지 못한 줄(사람 확인의 `unknown_word`·`ambiguous`·`combo_mismatch`)은 단어로 만든 약어·영문명·ID·정의를 비우고, 그 값과 비교하지 않으며, 채우지도 않는다.
- `fill`: 단어를 확정한 줄에서 **비어 있는 칸만** 채울 값(`words`·`length`·`word_ids`·`word_definitions`). 붙여 넣은 값은 사전과 달라도 바꾸지 않고 `notes`에만 적는다. `counts.filled`는 채울 칸이 있는 줄 수다.
- 결과 시트(`xlsx`): 붙여 넣은 시트의 열·줄 그대로(빈 줄 포함)에 `fill`을 넣고, 채울 열이 시트에 없으면 끝에 그 열을 더한다(채울 값이 하나도 없으면 더하지 않음). 그 뒤에 `점검 상태·점검 내용·사전으로 만든 약어·사전으로 만든 영문명`을 더한다. 앞자리 0이 없는 정수 칸은 숫자로, 나머지는 붙여 넣은 글 그대로 쓴다. 신규 단어 후보가 있으면 둘째 시트에 담는다.

### 컬럼명 → 한글 후보 (`interpret`)

- `TABLE.COLUMN`이면 점 뒤만 본다. 대소문자가 섞이면 소문자 → 대문자 자리에서 나눈다(`custNo`). 밑줄·공백·하이픈으로 나눈 조각마다 약어 사전으로 나누어 붙여 쓴 약어도 푼다(`CUSTNM` → `CUST`+`NM`, `joined`).
- 후보 `candidates[].evidence`: `term_abbr`(용어의 영문약어명이 컬럼명과 같음), `term_name`(풀어 쓴 한글명이 용어명과 같음, 용어 약어가 다르면 `term_differs`), `words`(단어로만 풀림), `partial`(일부만 풀림).
- `status`: `term`(맞는 표준 용어가 하나), `words`, `ambiguous`(약어 하나가 여러 단어이거나 용어가 여럿), `partial`, `unknown`, `empty`.

### 같은 망의 접속 (2026-12-15)

- 콘솔(`run`, `launch_local.py`)은 `0.0.0.0`에서 받는다. 포트는 8000부터 빈 번호이고 실행 창에 같은 망 주소(IPv4, 루프백·169.254 제외)·가져올 폴더를 찍는다. 다른 PC는 그 주소로 콘솔 전체(문서 처리·설정·데이터 표준)를 이 PC와 똑같이 쓴다. 접속 요청의 검사는 §8의 `Origin` 하나다.
- Windows에서는 서버를 selector 이벤트 루프로 돌린다(`launch_local.loop_name`). 기본 루프(Proactor)는 접속하던 쪽이 연결 도중 끊기면(`WinError 64`) 듣는 소켓을 닫는다. selector 루프는 동시에 여는 연결이 약 500개까지이고 asyncio의 하위 프로세스를 쓸 수 없다(콘솔은 쓰지 않는다).
- 로그인·권한이 없다. 접속할 수 있는 누구나 문서와 결과를 읽고 올리고, 모델 연결 설정을 바꿀 수 있다. 사전 반영만 관리자 키가 필요하다. `run --standards`는 없어졌고 안내를 내고 멈춘다.

### Excel 내려받기

- 서버가 만드는 xlsx(`xlsx`, `terms/check/xlsx`, `dictionary/xlsx`, `dictionary/{kind}/xlsx`)는 브라우저로 돌려주면서 기준 폴더의 `결과/<파일 이름>`에도 쓴다. 같은 이름에 같은 내용이면 다시 쓰지 않고, 내용이 다르면 `이름 (2).xlsx`다. 저장한 상대 경로는 `X-Standards-Saved` 헤더(URL 인코딩)에 있다. 쓰지 못해도 내려받기는 된다.
- `app/standards/xlsx.py`가 표준 라이브러리로 쓴다. 칸은 inline 글 또는 정수다(수식 없음). 첫 행은 굵은 머리글이고 틀 고정과 필터를 건다. 열 너비는 글자 폭(한글 2)으로 잡고 60에서 자른다. 한 칸은 32,767자까지, XML에 쓸 수 없는 제어 글자는 뺀다. 시트 이름은 금지 글자를 빼고 31자로 자르며 겹치면 ` (2)`를 붙인다.
- 화면의 결과 시트는 빈 줄을 '빈 줄'로 남겨 붙여 넣은 줄과 1:1이다. 열: 약어 결과 `줄·한글명·표준 한글명·영문 약어·길이·기존 약어·기존 약어 출처·단어 분해·상태`, 신규 단어 후보 `사전에 없는 말·나온 줄 수·예시 한글명·나온 줄`, 한글 후보 `줄·컬럼명·한글 후보·표준 용어·용어 영문약어명·도메인·상태·근거`.


### 업무 자료와 원천 컬럼 입력

- 읽는 형식(PDF·Excel·CSV·TSV·TXT·MD) 말고 `library.KEPT`의 형식(PNG·JPG·JPEG·GIF·WEBP·BMP·TIF·TIFF·DOCX·DOC·PPTX·PPT·XLS·HWP·HWPX)도 올릴 수 있다. 글을 읽지 않으므로 `size`는 0이고 `error`는 비며(글자 없는 PDF와 같은 '원본만' 상태), 검색·AI에서 빠진다. `…/original`은 내려받기이고 `?inline=true`는 PNG·JPG·GIF·WEBP·BMP만 `inline`으로 CSP `sandbox`와 함께 보낸다(SVG는 받지 않는다). 그 밖의 확장자는 `422`다. 화면의 허용 형식(`standards/formats.ts`)은 이 목록과 같아야 한다.
- `sources/file?filename=…&domain=…`은 바이트 본문으로 받아(크기 제한 없음) `업무자료/<domain>/<folder>/<filename>`에 파일로 쓴다. 같은 이름에 같은 바이트면 그 자료(`duplicate: true`), 내용이 다르면 `이름 (2).확장자`로 쓴다. 응답에 `path`(업무자료 기준 상대 경로)가 있다. PDF는 pypdfium2가 설치되어 있으면 별도 프로세스에서 글자 층만 읽는다. 쪽 수·글자 수 제한은 없고 10분 안에 읽지 못하면 원본만 보관한다. XLSX·XLSM·CSV·TSV는 시트와 행, TXT·MD는 줄을 남긴다. `sources/note`는 domain, title, text를 받아 UTF-8 메모로 쓴다. 제목의 .md 또는 .txt 확장자를 유지하고 없으면 .txt를 붙인다(파일 이름에 쓸 수 없는 글자는 `_`). 파일·메모 모두 선택 필드 `folder`를 받는다. 슬래시로 나눈 상대 폴더를 12단계까지 허용한다. 이름당 100자, 전체 500자까지이고 `.`으로 시작하거나 끝나는 이름, `<>:"|?*\\`와 제어 글자는 422다. 업무 영역도 같은 규칙의 이름 하나다. 파일 요청은 쿼리, 메모 요청은 JSON이다. 글자를 읽지 못하는 파일(DRM·암호·빈 시트·스캔·PDF 읽기 한도 초과)도 원본은 저장하고, 응답과 목록의 `error`에 이유를 남긴다(2026-12-15). 탐색기로 넣은 파일과 같다. 거절하는 것은 지원하지 않는 확장자와 쓸 수 없는 파일·폴더 이름뿐이다. OCR을 실행하지 않는다.
- `GET sources`의 각 항목에는 `folder, format, pages, links, bytes, error`가 있다. `bytes`는 디스크의 파일 크기, `error`는 검색·AI에 본문을 반영하지 못한 이유다. 원본 열람 여부와 구분한다. XLSX·XLSM 업로드 본문에서 셀 값을 읽지 못하면 사전 PC에서 저장된 파일을 다시 열어 본다. 읽힌 내용이 다르면 그 내용으로 검색 구간을 만들고 결과를 알린다. 원본 파일은 바꾸지 않는다. 파일 앞부분만으로 문서 보안 적용 여부를 단정하지 않는다. 기준 폴더에 파일이 있는 자료만 나온다. 예전에 DB에만 넣은 자료는 지우지 않지만 목록·검색·연결 후보에서 빠지고, 번호로 열면 추출문만 보인다(`original`은 404). 단순 검사·사전 입력용 `file`은 원본을 저장하지 않는다.
- 일반 목록 조회에서 크기와 수정 시각이 같으면 다시 추출하지 않는다. 자료 새로고침(`GET sources?retry_errors=true`)은 `error`가 남은 파일도 다시 읽는다. 원본 열기(`GET sources/{id}/reader`)는 해당 파일만 재시도한다. 성공하면 자료 번호와 연결을 유지하며 검색 구간·식별자 색인·상태를 갱신한다. 원본 열기로 복구했으면 응답에 `recovered: true`를 보낸다. 여전히 실패하면 `item.error`와 빈 `sheets`를 주고 원본 보기·내려받기를 독립적으로 제공한다. 같은 파일을 다시 올려 성공한 경우에도 기존 실패 상태를 갱신한다.
- 새로 읽은 표는 머리글과 데이터 행을 함께 색인한다. 두 행 이내의 짧은 표는 한 구간이며, 긴 행은 800자 안에서 머리글·식별자를 반복하고 본문 80자를 겹친다. 숨김 시트는 제외한다. 기존 자료는 목록 동기화 때 저장한 구간으로 식별자와 색인 지문만 보강한다. 기존 구간 번호·내용은 유지한다.
- `GET sources/{id}/sheet-excerpts?sheet=…&first=…&count=…&after=…`는 등록된 XLSX·XLSM·CSV·TSV의 시트와 행 범위가 겹치는 색인 구간을 반환한다. 시작 행은 1부터, 행 수는 1~12(기본 1), 이어 읽기는 이전 `next`를 `after`에 넣는다. 응답은 `items` 최대 12개(`id,location,body,unit=passage`)와 `next`(끝이면 null)다. 기존 여러 행 구간은 인접 행도 포함할 수 있다.
- `GET sources/{id}/links`의 matches는 상대 자료의 passage·location과 기준 자료의 origin_location을 함께 준다. 같은 식별자의 양쪽 위치를 찾는 데 사용한다.
- `GET sources/{id}/reader?passage=…`는 자료 정보와 보이는 시트의 셀 값 또는 텍스트 줄을 돌려준다. 인용 번호를 주면 해당 자료의 구간인지 검증하고 위치와 글을 함께 준다. `GET sources/{id}/pages/{page}`는 1부터 시작하는 PDF 쪽을 별도 프로세스에서 PNG로 그린다. `GET sources/{id}/original`은 기준 폴더의 파일 그대로다(`?inline=true`면 PDF만 `application/pdf`·`inline`·`frame-ancestors 'self'`로 브라우저 PDF 보기에 쓴다). 파일이 사라졌거나 자료·쪽을 찾지 못하면 404다.
- **원본 보기**(2026-12-15): 원문과 대조의 '원본 문서'와 같은 그림을 표준 API로 준다. `app/original_view.py`(문서 처리 쪽, 파일 경로만 받음)를 `main.py`가 `app.state.standards_viewer`로 넘기고, 표준 라우터는 그것을 부를 뿐 문서 처리 모듈을 가져오지 않는다. `GET sources/{id}/sheet?sheet=&cell=A1`은 xlsx·xlsm 한 시트의 cell 둘레(문서함의 `source-preview`와 같은 모양: 서식·병합·숨김·도형·차트), `GET sources/{id}/media?part=xl/…`은 그 통합문서 안 그림, `GET sources/{id}/pages/{page}/find?text=&ignore_spaces=`는 PDF 그 쪽에서 찾은 글자의 상자(`pages/{page}` 그림에 대한 0~1 비율, 한 줄 안에서만 맞음)다. 형식이 맞지 않거나 그리지 못하면 409(이유 문구), 기준 폴더에 파일이 없으면 404다. 같은 망의 PC도 `/api/standards`라 열린다.
- `GET sources/{id}/links?focus=…`는 같은 영역의 다른 자료에 저장한 연결 여부와 공통 식별자·근거 번호를 붙인다. 영문 대문자로 시작해 대문자·숫자·밑줄로 이뤄진 4~80자 코드 중 일반 자료형 등을 제외하고 끝까지 읽어 코드별 첫 구간을 색인한다. 표는 소문자도 대문자로 바꾸어 대조하며 `sheet_keys`에는 반복 위치도 보관한다. 일치 결과 상위 5천 건에서 상대 문서당 최대 6개를 보인다. `focus`는 우선 표시할 코드다. `POST sources/{id}/links`로 `{target, enabled}`를 보내면 양방향 연결을 저장하거나 해제한다. 같은 자료 또는 다른 영역은 422다. 연결 해제는 원본과 검색 결과에 영향을 주지 않는다.
- `evidence?domain=…&q=…&source=…`는 같은 영역에서 검색어가 들어 있는 글을 최대 20개 반환한다. 자료 번호를 지정하면 해당 자료로 좁힌다. 검색어가 없으면 선택한 자료의 앞부분을 본다. 업무 영역은 접근 권한이나 용어의 데이터 도메인이 아니다.
- `columns`·`designs/{id}/rows`는 원천 컬럼 목록 또는 samples=true인 조회 결과 표를 받는다. 후자는 첫 행이 컬럼명이며 처음 100행의 서로 다른 값 최대 5개를 보여 준다. 원천 마스터에 더할 때도 표본은 저장하지 않는다. Excel 내려받기 파일 이름은 `원천매핑_<번호>_<이름>.xlsx`다.
- `advice`는 column, system, table, datatype, domain, korean, hint로 후보와 근거를 찾는다. generate=true일 때만 sample과 근거를 모델에 보낸다. `allow_inference=true`이고 표본이 있으면 근거가 없어도 모델이 표본 패턴으로 추정할 수 있다. 이때 `suggestion`은 `inferred: true`, `id: null`, 빈 `quote`이고 화면은 원문 인용 제안과 다른 색으로 '담당자 확인 필요'를 단다. 표본 없이 컬럼명으로 추정하는 경우는 allow_name=true로 따로 허용한다. 추정을 허용하지 않았는데 모델이 추정만 내면 422다. `suggestion`에는 `definition`(한 문장)도 있다. `definition`은 domain, name, abbr로 정의를 제안한다. 두 경로 모두 모델에 보낸 최대 6개 구간 중 실제 ID와 일치하는 인용문을 검사한다. 사전과 이력은 바꾸지 않는다. 생성 모델은 사전 PC의 첫 번째 설정 완료 연결이다.

### 기준 폴더 (2026-12-15)

- 업무 자료의 원본은 디스크의 기준 폴더에 있다. `.env`의 `DOCOPS_STANDARDS_ROOT`, 비우면 프로젝트의 `samples/standards`다(`Settings()`를 직접 만든 앱은 데이터 폴더의 `standards/files`). 구성: `업무자료/<업무 영역>/<폴더…>/<파일>`, 사전 Excel을 두는 곳(`사전/`·`신청/`, 정해진 이름은 아님), 내려받은 결과(`결과/`).
- `app/standards/library.py`가 `GET sources` 때마다 업무자료를 훑는다(13단계, 5천 개, PDF·Excel·CSV·TSV·TXT·MD, `.`·`~$`로 시작하는 이름 제외, 업무자료 바로 아래 파일 제외). 기본 조회에서는 새로 생기거나 크기·수정 시각이 바뀐 파일을 읽어 색인을 고치고, 사라진 파일은 색인·연결을 지운다. 같은 경로면 자료 번호가 유지된다. 그래서 탐색기에서 넣거나 지운 파일도 새로고침하면 반영된다.
- `samples/standards`는 공개 저장소 안이다. `.gitignore`가 합성 표본과 그 폴더 설명만 허용하고 올린 자료·결과는 커밋에서 뺀다. 오프라인 ZIP(`prepare-offline`)에는 같은 합성 표본만 들어간다(업데이트 때 같은 이름의 합성 파일과 설명은 덮인다).

### 폴더와 자료 지도 (2026-12-15)

- 폴더는 기준 폴더의 실제 폴더다. 맨 위가 업무 영역이다. `POST folders`는 폴더를 만들고(있으면 그대로) 설명(`note`, 300자, 줄바꿈은 공백 하나)을 그 폴더의 `.설명.txt`에 쓴다. 빈 설명이나 생략은 `.설명.txt`를 지운다. 업로드 중 폴더만 확보할 때는 `note: null`로 기존 설명을 보존한다. 업무 영역 자체의 설명은 `path: ''`다.
- `DELETE folders`는 그 아래에 `.설명.txt`·`.DS_Store`·`Thumbs.db`·`desktop.ini` 말고 다른 파일이 하나라도 있으면 409이고, 없으면 폴더째 지운다.
- `POST sources/{id}/move`는 디스크에서 파일을 옮기고 같은 자료 번호의 경로·폴더·영역·`digest`(경로가 든 해시)를 바꾼다. 문서 연결(`source_links`)은 번호로 이어져 유지되고, 고정한 근거(`term_evidence`)는 `digest`를 새 값으로 옮긴다. 색인 갱신이 실패하면 파일을 원래 자리로 되돌린다. 대상 폴더는 있어야 하고(만들지 않는다) 같은 이름이 있으면 덮어쓰지 않고 409다. `DELETE sources/{id}`는 파일, 그 자료의 색인·문서 연결·고정한 근거를 함께 지우며 되돌릴 수 없다. 복사(`copy`)는 대상 폴더에 같은 이름이 있으면 `이름 (2).확장자`로 쓰고 새 자료 번호로 색인한다(내용이 같아도 새로 만든다). `POST folders/move`는 폴더를 디스크에서 옮긴 뒤 그 아래 모든 자료의 경로·영역·`digest`를 같은 방식으로 맞추고 자료 번호·문서 연결을 유지한다(`to_path`가 같은 부모의 다른 이름이면 이름 바꾸기, 최상위에서 옮기면 `path`가 비고 최상위로 옮기면 `to_path`가 빈다).
- 개별 파일 삭제는 목록에서 확인한 `digest`를 쿼리로 받는다. 경로·내용이 바뀌었거나 확인값이 없으면 409다. 원본을 업무자료 아래 `.휴지통`으로 옮겨 내용을 다시 확인하고 색인·문서 연결·고정 근거를 지운다. 실패하면 원래 경로를 다른 파일이 차지하지 않은 한 되돌린다.
- 화면에서 폴더 삭제를 확인하면 `POST folders/trash`로 `{domain, path, sources}`를 보낸다. 하위 전체 자료 번호 목록과 색인, 디스크의 경로·크기·수정 시각을 대조한다. 미등록 파일이나 링크가 있으면 중단한다. 설명·운영체제 표식은 함께 옮긴다. `removed`는 파일 자료 수, `trash`는 업무자료 기준 `.휴지통/<시각-식별자>/<원래 경로>`다. 색인·문서 연결·고정 근거를 지우며 DB 처리 실패 시 원본을 되돌린다. 휴지통은 동기화 대상에서 빠진다.
- 모델에 보내는 근거(`질문`·`advice`·`definition`)에는 구간마다 `자료`(폴더/파일 이름)와, 설명이 있으면 `폴더 설명`(영역부터 그 폴더까지 `이름: 설명`을 ` > `로 이은 것, 400자)이 붙는다. 문서 분석은 문서 하나의 `자료`·`폴더 설명`을 한 번만, 연결 추천은 기준 문서(`기준 자료`)와 비교 문서마다 붙인다. 질문에는 영역의 `자료 지도`(폴더마다 `경로 · n건 · 설명`, 40줄)도 함께 간다. 지시문은 정의서와 인터뷰처럼 성격이 다른 자료를 구분해 판단하라고 한다.

### AI 보조 (2026-12-15)

- 모델은 화면에서 버튼을 누를 때만 부른다. 자료 등록·사전 조회·목록 열기로는 부르지 않는다(`ai/status`는 설정 여부만 본다).
- 약어 추천과 메모 추출은 각 작업의 입력 형식에 맞는 지침을 쓴다. 메모는 실제 정의의 접두어일 때만 후보로 보인다. 원문 없는 추정을 허용한 컬럼에 근거가 없으면 추정 형식만 요청한다. 인용을 보낸 답은 여전히 원문과 대조하고 추정은 `inferred: true`·빈 인용으로 표시한다.
- 생성 모델의 기본값은 사전 PC에서 주소와 ID를 설정한 첫 연결이다(`main.standards_chat` → `llm.answer`). 생성 연결의 저장·저장 전 확인에 선택하는 `reasoning`은 `auto`(기본, 목록 응답에서 생략), `template`, `low`다. 기본 방식은 추론 끄기 항목(`chat_template_kwargs.enable_thinking=false`, `reasoning.effort=none`, `reasoning_effort=none`)을 함께 보내고, 게이트웨이가 400·422·500·502로 거절하면 `chat_template_kwargs`만, 다음엔 아무것도 없이 다시 보낸다. `template`은 템플릿에 `enable_thinking=false`만 보낸다. `low`는 `reasoning_effort=low`를 요청과 템플릿에 주고 템플릿에 `clear_thinking=true`도 준다. 같은 코드로 거절되면 요청 수준의 `reasoning_effort=low`만 남기고, 그것도 400·422로 거절되면 옵션 없이 보낸다(500·502로는 강도를 버리지 않는다). `auto`·`template`으로 끄라고 보냈는데 추론이 오면 끌 수 없는 모델로 보고, 스트리밍 중이면 그 요청을 바로 끊어 `low`와 32,768토큰으로 다시 보낸다. 서버를 다시 시작할 때까지 그 연결에는 `low`로 보낸다. 모르는 강도 값을 최대 추론으로 읽는 채팅 템플릿이 있어서다. 400·422로 거절된 단계는 주소·모델·추론 방식별로 바로 기억한다. 500·502는 잠깐의 장애일 수 있어 그 요청에서만 옵션을 줄이고, 세 요청 잇따라 같을 때만 기억한다. 승인 관리의 AI 검토와 등록 도우미를 제외한 데이터 표준 출력 한도는 1,536토큰(낮음·보통·높음과 추론을 끌 수 없는 연결은 32,768)이다. 추론만 남으면 502, 중단된 답이나 요청하지 않은 도구 호출이면 422다. 게이트웨이 통신이 실패하면 502 `생성 모델 호출에 실패했습니다 · {연결 이름}({모델 ID}) · {까닭}`이고, 까닭은 HTTP 상태와 응답 본문 앞부분(API 키는 가림), 대기 시간 초과, 답 없이 끊긴 연결(걸린 초와 보낸 크기), 연결 실패, OpenAI 호환 응답 형식 아님 중 하나다. 채팅 생성 호출(`/chat/completions`)은 `MODEL_TIMEOUT`과 180초 중 긴 쪽까지 기다리고(스트리밍 없는 생성은 답이 끝나야 응답이 온다), 모델 목록·임베딩은 `MODEL_TIMEOUT`을 쓴다. 추론 방식도 대량 작업의 연결 판에 포함된다.
- 모든 답은 JSON 하나다. `<think>` 블록은 버린다. 인용은 지정한 구간 번호의 본문에 있어야 한다. 단어 사이 공백·줄바꿈 차이는 같은 것으로 보고(모델은 여러 줄을 인용할 때 줄바꿈을 공백으로 바꾼다), 응답의 `quote`는 원문에 있는 그대로의 구간으로 돌려준다. 단어가 다르거나 붙여 쓰면 거절한다.
- `ai/question` `{domain, question, source?}`: 같은 영역에서 질문 낱말(조사 제거)로 최대 12구간을 찾고 자료마다 하나씩 먼저 고른 8구간을 보낸다. `{answer, citations:[{source,id,title,location,quote}], searched}`. 인용이 하나도 확인되지 않으면 422.
- `sources/{id}/analysis?offset=`: 본문 8구간씩. `{topic, summary, citation, concepts:[{name, kind: words|terms, known, definition, citation}], offset, end, total}`. 개념은 인용문에 그 이름이 실제로 있어야 하고 4개까지다. `known`은 단어 사전(이음동의어·금칙어 포함)이나 용어 사전에 같은 이름이 있는지다. 등록 요청은 사람이 `EntryEditor`로 만든다.
- `sources/{id}/relations?offset=`: 기준 문서의 대표 4구간과 같은 영역 다른 문서 5개씩의 대표 2구간. `{links:[{left, right, reason}], offset, end, total}`. 양쪽 인용이 모두 확인된 것만 남기고, 연결 저장은 사람이 `POST sources/{id}/links`로 한다.
- `ai/word` `{name, definition}`: 영문명·약어 후보 1~3개. 약어는 대문자·숫자(`WORD_ABBR`)만, `used`는 같은 약어를 쓰는 승인 단어(앞 5개)다.
- `ai/review` `{ids, connection?, effort?}`에서 ids는 같은 대기 묶음 1~5개다. 등록 도우미와 같은 생성 연결(`primary`, `secondary`)과 추론 강도(`auto`, `template`, `low`, `medium`, `high`)를 요청에만 적용한다. 생략하면 기본 연결과 저장된 추론 설정을 쓴다. 선택한 연결이 없으면 409를 반환한다. 후보마다 승인 사전에서 이름·약어·이음동의어·글자 겹침으로 가까운 4개를 골라 함께 보낸다. `{reviews:[{id, note, attention, comparison}]}`. `comparison`은 그 4개 중 하나여야 한다. 후보 상태와 사전은 바꾸지 않는다. 승인 검토의 출력 한도는 추론을 포함해 32,768토큰이다. 한도에 닿지 않았는데 추론만 오면 한 번 더 요청한다. 그래도 답이 없거나 한도에 닿으면 해당 묶음만 422로 안내하고 다음 묶음을 계속한다. 최종 답변은 content의 문자열 또는 text·output_text 조각으로 읽는다. 추론 필드와 도구 호출은 의견으로 쓰지 않는다.

## 16. 원천 장부와 문서별 JSONL (2026-12-22)

비교 당시의 `root`와 `folder`가 현재 원천과 다르면 반영을 거절한다. 장부 갱신 트랜잭션에서도 두 값과 `base_scan_id`를 함께 검사한다. 비교·반영이 진행 중인 원천의 폴더는 작업이 끝나면 바꿀 수 있다.

원천 시스템마다 사람이 내려받은 전체 덤프 폴더를 지난 장부와 **비교**하고, 장부에 **반영**한다. 반영할 때 원본 바이트의 SHA-256과 확장자(대문자)가 모두 같은 문서가 없을 때만 복사한다. 같은 내용이어도 경로별 장부 행은 유지한다. 화면에서는 비교 결과를 본 뒤 사람이 반영하고, 작업 도구(OpenCode의 `parse`에 폴더)는 비교한 뒤 바로 반영하고 파싱한다. 방향은 [결정](DECISIONS.md) §2.9. `tests/test_source_ledger.py`·`tests/test_agent_tools.py::test_folder_parse_keeps_the_source_ledger`·`tests/test_unattended.py::test_the_console_server_runs_the_folder_ledger_for_the_agent`·`frontend/src/__tests__/source-ledger.test.tsx`가 고정한다.

- **원천:** 이름(1~60자, `/ \ : * ? " < > |` 제외, 원천끼리 겹치지 않음) + 허용 폴더(`DOCOPS_AGENT_ROOTS`) + 그 안의 상대 폴더. 이름은 검색 컬렉션과 내보낼 묶음을 가르는 값이다. 로컬 JSONL은 원천 ID를 쓰므로 이름은 언제든 바꾼다(작업 도구가 만든 원천은 폴더 이름이라 고칠 일이 생긴다). 폴더도 언제든 바꾼다(덤프를 새 폴더에 받았을 때). 비교할 때 그 폴더가 지금 허용 폴더 안에 없으면 400. 원천을 지우면 장부·비교 기록만 지우고 문서함의 문서는 남는다.
- **문서 키:** 원천 폴더 기준 상대 경로를 NFC로 정규화하고 `/`로 이은 값(대소문자 그대로). 숨김·잠금 파일(`.`·`$`·`~$`, `Thumbs.db` 등)과 바로가기는 읽지 않는다. 정규화하면 같은 키가 되는 파일들은 해당 키 한 건을 읽기 실패로 두고 기존 연결을 유지한다. 폴더 목록을 읽지 못하면 비교가 실패하며 삭제를 기록하지 않는다.
- **판정(`app/source_ledger.py`, SQLite·웹 없이 돈다):**

| 판정 | 뜻 | 반영할 때 장부 |
|---|---|---|
| `added` | 지난 장부에 없던 키 | 새 행(present) |
| `modified` | 같은 키, 원본 SHA-256이 다름 | 해시·문서 갱신, `changed_scan_id` |
| `moved` | 새 키인데 해시가 이번에 사라진 키와 같음. 사라진 키 하나는 이동 하나의 출발점만 된다 | 새 키 present, 옛 키 deleted·`moved_to` |
| `unchanged` | 같은 키, 같은 해시 | `last_scan_id`만 |
| `missing` | 장부에 present인데 이번 폴더에 없음 | `record_missing`이 참일 때만 deleted. 거짓이면 그대로 두고 다음 비교에 다시 보인다 |
| `unreadable` | 파일을 읽지 못함. 사라짐으로 보지 않는다 | 바꾸지 않음 |

  `duplicate_of`는 이번 비교에서 SHA-256이 같은 경로 중 문서 키 순으로 첫 키다. 첫 행은 비우며 사본만 `counts.duplicates`로 센다. 확장자·처리 가능 여부는 이 수와 무관하다. 같은 해시의 이동 후보가 여럿이면 사라진 키와 새 키를 각각 키 순으로 한 번씩 짝짓는다. 이동은 추정이므로 권한·검수 승인 승계의 근거로 쓰지 않는다. `counts.missing_alert`는 사라진 수가 지난 장부의 10%를 넘을 때 참이고, 화면은 이때 삭제 기록을 기본으로 끄며 작업 도구는 삭제로 기록하지 않는다(`MISSING_ALERT`).

| 요청 | 동작 |
|---|---|
| `GET /api/live/sources` | `{sources, job}`. 원천마다 `present`·`deleted` 수, 마지막 반영 비교 `last_scan`, 가장 최근 비교 `latest_scan`. `job`은 돌고 있는 원천 작업(없으면 `null`) |
| `POST /api/live/sources` `{name, root, folder}` | 원천 추가(201). 이름 중복·형식, 폴더가 아님·허용 폴더 밖이면 400 |
| `POST /api/live/sources/runs` `{path}` | 작업 도구용. `path`(폴더의 전체 경로)가 원천 폴더와 같으면 그 원천, 등록한 원천과 겹치지 않으면 폴더 이름으로 새 원천(같은 이름이 있으면 ` (2)`)을 쓰고 비교를 시작해 끝나면 바로 반영한다(`record_missing = not missing_alert`, 파싱 접수 없음, `options.via = agent`). `{mode, source, sources, scan, waiting?}`: `mode`는 `ledger`, 등록한 원천 폴더의 하위 폴더면 `inside`, 원천 폴더를 품으면 `contains`(둘 다 장부를 건드리지 않고 `sources`에 그 원천 이름). 그 원천의 작업이 돌고 있으면 그 비교를, 다른 원천의 작업이 돌고 있으면 `scan: null`과 `waiting`을 준다(다시 부르면 된다). 전체 경로가 아님·폴더가 아님·허용 폴더 밖·숨김 폴더는 400 |
| `GET /api/live/sources/{id}` | 원천과 최근 비교 30개(`scans`) |
| `PATCH /api/live/sources/{id}` `{name?, root?, folder?}` | 폴더를 바꿀 때는 `root`와 `folder`를 함께. 이름 중복은 400 |
| `DELETE /api/live/sources/{id}` | 원천과 장부·비교 기록을 지운다(204). 그 원천의 작업이 돌고 있으면 409. 문서함의 문서는 그대로 |
| `GET /api/live/sources/{id}/items?state=present\|deleted\|all&q=&offset=&limit=` | 장부 행(`first_scan_id`·`changed_scan_id`·`deleted_scan_id`·`moved_to`, 문서함 문서 `doc_seq`·`doc_status`) |
| `GET /api/live/sources/{id}/document-set.jsonl?include_deleted=false` | 마지막 반영 장부의 경로별 메타와 유효한 성공 본문. UTF-8 JSON Lines 첨부, `application/x-ndjson`, `Cache-Control: no-store`. 미등록 404, 반영 이력 없음 409. 아래 §16.1 |
| `POST /api/live/sources/{id}/scans` | 비교 시작(202, `state=scanning`, `progress`). 원천 작업은 서버에 하나씩이라 돌고 있으면 409. 비교는 문서함·장부를 바꾸지 않는다 |
| `GET /api/live/sources/{id}/scans/{scan}` | 비교. `files`·`bytes`·`seconds`(해시 계산 포함)·`previous_present`·`counts`(판정별 수, `duplicates`, `needs`, `parse_candidates`, `missing_alert`)·`options`(`record_missing`·`parse`·`via`: `screen`\|`agent`)·`outcome`·`error`. 돌고 있으면 `progress`(`phase`: listing·hashing·matching·importing·recording·queueing, 파일·바이트 진행) |
| `GET /api/live/sources/{id}/scans/{scan}/items?verdict=&need=&q=&offset=&limit=` | 비교 행. `verdict`에 `duplicates`·`present`(있는 파일 네 판정), `need`에 `new`(가져올 경로)·`left_out`(장부에만 기록)·`unparsed`·`parsed`·`failed`·`processing`. `doc_id`는 반영 전에는 현재 후보, 반영 후에는 실제 연결한 문서만 가리킨다. 문서 상태는 지금 값 |
| `POST /api/live/sources/{id}/scans/{scan}/apply` `{record_missing, parse, via?}` | 반영 시작(202). `ready`가 아니면 400, 이 비교를 시작한 뒤 다른 비교가 반영됐으면 409 |
| `POST /api/live/sources/{id}/scans/{scan}/discard` | `ready`·`failed` 비교를 버리고 행을 지운다 |

- **비교:** 파일 목록 → 원본 SHA-256(파일마다 끝까지 읽는다. 다시 내려받은 파일은 수정 시각이 바뀌어 건너뛰는 기준으로 쓰지 않는다) → 원본 해시가 없는 문서함 문서의 해시 채우기(한 번) → 판정. `needs`는 있는 파일(`added`·`modified`·`moved`·`unchanged`)을 경로 단위로 센다: `new`(경로 수)·`new_contents`(그중 서로 다른 해시·확장자 쌍의 수, 복사 예정 건수)·`new_bytes`(복사할 바이트)·`unparsed`·`parsed`·`failed`(실패·미지원)·`processing`·`left_out`(처리 경로가 없는 확장자나 0바이트여서 문서함에 연결하지 않을 경로 수). `counts.parse_candidates`는 새로 복사할 수와 기존 `uploaded` 문서 수를 사본 중복 없이 더한 값이다. 상태가 바뀌거나 반영에서 건너뛰면 실제 접수와 다를 수 있다. 서버가 멈추면 비교하던 것은 `failed`.
- **반영:** 같은 SHA-256과 대문자 확장자별로 문서함에서 한 건을 고른다. 현재 완료, 성공 이력 있음, 처리 중, 생성 시각이 늦음, 문서 번호가 큼 순으로 우선한다. 없으면 한 번만 복사한다. 첫 복사가 실패하면 그 경로는 건너뛰고 다음 사본을 시도한다. 처리 경로가 없는 확장자와 0바이트 파일은 복사하지 않고 장부에만 둔다(문서 없음, 비고 '처리 경로가 없는 형식이라 문서함에 넣지 않음'·'0바이트 파일이라 문서함에 넣지 않음'). 그 형식의 파서가 생기면 다음 반영에서 가져온다. 복사하며 해시를 다시 내 비교한 값과 다르면 복사하지 않고 그 키를 건너뛴다(비고 '비교한 뒤 파일 내용이 바뀌었습니다.'). 기존 문서나 먼저 복사한 사본에 연결할 때도 파일을 다시 확인한다. 크기가 바뀌거나 읽을 수 없으면 건너뛰고 수정 시각만 바뀌었으면 해시까지 비교한다. 비교와 반영 사이에 크기·수정 시각을 유지한 교체는 다음 비교 때 검출된다. 장부 갱신은 한 트랜잭션이다. `parse`가 참이면 반영한 뒤 연결된 문서 중 파싱한 적 없는 것(`uploaded`)만 묶음 작업으로 접수한다. `outcome = {imported, linked, skipped, left_out, queued, not_queued}`. 서버가 멈추면 반영하던 비교는 `ready`로 돌아가고, 이미 복사한 문서는 다음 반영에서 해시로 찾아 다시 복사하지 않는다.
- **작업 도구의 폴더 parse(`app/agent/ops.py`):** target이 허용 폴더 안의 폴더 하나이면 `POST …/runs`를 부르고, `mode=ledger`면 묶음(B번호)을 비교 단계로 만든다. 묶음을 진행하는 쪽(콘솔 서버의 묶음 이어 가기, 없으면 도구 프로세스)이 비교 상태를 묻고, 반영되면 `verdict=present` 행의 연결 문서로 묶음을 채운다: 같은 문서는 한 번, 0바이트·처리 경로 없는 확장자는 건너뜀, 이미 처리한 문서는 `reparse`가 아니면 다시 하지 않는다. 비교가 `ready`로 남아 있으면(화면에서 시작했거나 서버가 반영 도중 다시 켜짐) 같은 규칙으로 반영을 부르고, 다른 비교가 먼저 반영됐으면 다시 비교한다. 실패한 비교는 두 번까지 다시 하고 세 번째에 묶음을 끝낸다. 결과 요약에 `원천 장부: '이름' 비교 #N — 추가 …` 줄을, 같은 내용이 있으면 첫 경로를 뺀 수를, 사라짐을 기록하지 않았으면 사용자에게 알리라는 `주의:` 줄을 넣는다. `inside`·`contains`, 콘솔이 거절한 폴더(400), 패턴·파일 하나·D번호는 예전처럼 장부 없이 등록·파싱하고 앞의 셋은 그렇다는 줄을 넣는다.
- **원본 해시:** 업로드와 허용 폴더 가져오기도 저장할 때 `documents.source_sha256`을 기록한다. `documents_source_match`는 원본 해시·형식·후보 우선순위를 색인한다. `source_scan_items.match_format`은 재사용 형식, 빈 문자열은 제외다. 기존 DB는 시작할 때 열과 색인을 추가한다. 이전 비교의 NULL은 조회·반영할 때 계산하고 이전 집계와 연결 이력은 보존한다. 이미 반영한 비교의 `need=left_out`은 당시 기록을 쓴다. 형식 열이 없던 시기에 반영한 비교는 당시 0바이트·미지원으로 남긴 사유에 맞춰 조회한다.
- **저장:** `documents.sqlite3`의 `sources`·`source_scans`·`source_scan_items`(반영한 비교의 행이 변경 기록)·`source_items`(장부). `reset`이 함께 지운다.
- **미구현:** 바뀐 문서만 담는 묶음(전체 목록·변경 본문·메타·완료 표지) 내보내기, 오브젝트 스토리지의 목록으로 장부 되살리기, 품질 신호로 재파싱 대상 고르기. 증분 묶음을 만들 때 이름을 다시 고정할지 정한다.

### 16.1 문서별 JSONL 계약

`docops.document_set.v1`은 콘솔의 열 계약이다. [IBM UDI 수집](https://www.ibm.com/docs/en/watsonx/wdi/2.4.x?topic=nodes-ingest-data)의 문서당 한 행, [출력](https://www.ibm.com/docs/en/watsonx/wdi/2.4.x?topic=nodes-generate-output)의 문서 집합 재사용을 고려했다. 실제 테넌트의 열 대응과 자산 생성은 [검토 보고서](reports/document-set-deduplication.md)에 따로 적었다.

- 명시적으로 요청할 때만 현재 원천 한 곳을 읽는다. 요청 시점의 장부와 문서·성공 실행 메타를 같은 읽기 트랜잭션으로 가져온 뒤 DB를 닫고 성공 실행별 Markdown을 읽어 응답한다. 경로마다 본문이 반복될 수 있다. HTTP 요청은 파싱·모델 호출·외부 전송·원본 복사를 일으키지 않는다.
- 기본값은 장부의 `present` 전체다. `include_deleted=true`로 요청하면 삭제·이동 전 경로도 본문 없이 포함한다. 필터·페이지·비교 번호 지정은 지원하지 않는다. 장부에 한 번도 기록하지 못한 새 경로는 비교 결과에서만 확인한다.
- 모든 줄은 같은 열을 가진 JSON 객체다. `size_bytes`는 정수, `is_stale`은 불리언이고 나머지 열은 문자열이다. 없는 값은 JSON `null`이다. 행 순서는 계약에 포함되지 않는다.

| 열 | 뜻 |
|---|---|
| `schema_version`, `id` | 형식 버전, UTF-8로 인코딩한 원천 ID + NUL 1바이트 + 문서 키의 SHA-256 소문자 64자리. 원천 이름·덤프 루트·본문이 바뀌어도 같다. 이동은 새 ID, 같은 키 재등장은 같은 ID다. 원천을 지우고 다시 만들거나 독립 DB에서 만들면 달라진다. |
| `source_id`, `source_name`, `scan_id`, `last_seen_scan_id` | 로컬 원천 ID와 표시 이름, 마지막 반영 비교 ID, 이 경로를 마지막으로 확인한 비교 ID. 같은 비교 뒤에 파싱하면 내보내는 결과가 바뀔 수 있다. |
| `file_path`, `file_name`, `format`, `size_bytes`, `last_modified` | NFC 상대 경로, 끝 이름, 대문자 확장자, 원본 바이트 수, UTC 수정 시각. 허용 폴더의 절대 경로와 원본 바이트는 열로 제공하지 않는다. |
| `source_sha256`, `duplicate_of` | 원본 바이트 지문과 이번 반영에서 확인된 같은 원천 안의 첫 경로. 사본에만 경로를 적는다. 삭제·확인 보류 경로는 대표가 될 수 없다. |
| `state`, `moved_to` | 장부 `present` 또는 `deleted`, 이동했다면 목적지 키. 수신자는 명시한 삭제만 적용하고 응답 누락으로 삭제를 추론하지 않는다. |
| `parse_status`, `error_code`, `parse_run_id`, `is_stale` | 연결 문서의 현재 상태·오류 코드와 마지막 성공 실행 ID. 성공 이력이 있으나 현재 완료 상태가 아니면 `is_stale=true`다. |
| `parser`, `parser_version`, `warnings_json`, `warning_codes_json` | 성공 실행의 파서와 버전, 경고와 경고 코드 배열을 담은 JSON 문자열. 이전 성공본의 경고는 그 실행에 속한다. |
| `content_status`, `content`, `content_sha256` | `ready`일 때만 UTF-8로 읽은 Markdown과 그 문자열의 UTF-8 SHA-256을 준다. 다른 상태에서는 본문과 본문 해시가 null이다. 위치·설정까지 포함하는 재처리 지문은 별도 계약이다. |

본문을 비우는 상태는 `deleted`(삭제 기록), `unconfirmed`(이번 비교에서 미확인·삭제 보류·건너뜀), `left_out`(장부에만 있음), `link_mismatch`(해시·크기·형식 또는 연결 불일치), `not_completed`(파싱 전·처리 중·실패·미지원), `result_unavailable`(성공 실행이나 파일·파서 정보 확인 불가) 순으로 판단한다. 저장된 본문이 있더라도 `ready`만 본문 처리 대상으로 사용한다. 경고 검토와 접근 권한 확인은 별개다.
