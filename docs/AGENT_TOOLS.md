# 작업 에이전트 도구 (MCP · CLI)

> **2026-11-26 역할 변경.** 고객사 OpenCode 시험 후 사용자 피드백: 도구가 파싱·청킹 버튼을 대신 누르는 수준이면 쓸 이유가 없다. 사람은 수천 개 파일의 정답 텍스트를 만들 수 없으니, 에이전트는 **원본과 파싱 결과를 대조해 사람이 눈으로 확인할 곳을 짚어 주는 검수 보조**여야 한다. Claude가 고객사 파일을 직접 볼 수 없어서 만든 대리인이다. 그래서 원본 읽기(`source`)·자동 대조(`verify`)·검수 요청(`flag`)·사람 판정 읽기(`verdicts`)를 더하고, 한 번 읽기 3,500자 한도와 '같은 도구 반복 금지' 안내를 없앴으며, 의미가 적던 타이핑용 보고서(`report`)는 뺐다.

## 1. 목적과 역할 경계

- **에이전트(OpenCode + 사내 모델)**: 고객사 PC에서 문서를 파싱하고, 결과를 원본과 대조해 의심 지점을 고른 뒤, 같은 위치를 원본·결과로 나란히 읽어 확인하고, 사람이 볼 곳을 **검수 요청(V번호)**으로 올린다. **코드는 고치지 않는다.**
- **사람**: 콘솔 **에이전트 작업 → 검수 요청**(또는 에이전트가 준 링크)에서 원문 대조 화면을 그 위치로 열어 눈으로 보고 **맞음·틀림·보류**를 누른다. 필요하면 메모를 남긴다.
- **개발(Claude)**: 사람이 '틀림'으로 확인한 지점의 유형(숫자·기호·표 칸·빠진 줄·OCR)을 전달받아 파서를 고친다. 고객사 파일은 밖으로 가져가지 않는다. 무엇을 옮겨 적을지는 사람이 정한다.

런타임 질의 에이전트(고객사 기존 RAG의 MCP 도구 6개)와는 별개다. 이 도구는 작업용이다. 나중에 에이전트용 검색 MCP를 만들면 읽기 전용 도구 묶음으로 따로 둔다.

## 2. 구조

```mermaid
flowchart LR
    OC["OpenCode Desktop\n(사내 모델)"] -->|"stdio MCP"| MCP["docops.py mcp\n(표준 라이브러리만)"]
    CLI["docops.py <도구>"] --> OPS
    MCP --> OPS["app/agent/ops.py\n도구 13개 · 묶음 진행 · 요약"]
    OPS -->|"HTTP 127.0.0.1"| API["실행 중인 콘솔 서버\n(run.cmd · run.sh)"]
    OPS --> ST["runtime/agent/\n호출 기록 · 묶음 · 번호"]
    API --> SRC["원본 글자 직접 읽기\napp/source_text.py"]
    API --> VER["자동 대조\napp/verify.py"]
    API --> DB["runtime/documents.sqlite3\n문서 · 실행 · 검수 요청(V)"]
    UI["콘솔 화면\n원문 대조 · 에이전트 작업"] --> API
```

- MCP 서버와 CLI는 **실행 중인 콘솔 서버의 HTTP API만** 부른다. 서버가 `runtime/server.lock`으로 저장소를 혼자 쓰기 때문에 SQLite를 직접 열지 않는다. 덕분에 에이전트가 한 일과 올린 검수 요청이 콘솔 화면에 그대로 보인다.
- 서버 찾기: `DOCOPS_API_URL`이 있으면 그 주소, 없으면 `127.0.0.1:8000~8019`의 `/api/health`를 보고 응답 헤더 `x-docops-runtime`(저장소 경로의 SHA-256)이 같은 서버를 고른다. 사내 `HTTP_PROXY`가 127.0.0.1 요청을 가로채지 않게 프록시를 쓰지 않는다.
- 표준 라이브러리만 쓴다. 가상환경 없이 Python 3.12 이상이면 실행된다(`python3.13 -I docops.py status`로 확인).
- D번호는 서버가 매긴 문서 번호(`LiveDocument.seq`), S번호는 자동 대조가 그 실행에 매긴 의심 지점 번호(같은 실행이면 같음), V번호는 검수 요청 번호(서버 DB)다. 콘솔 화면과 같은 번호다.
- 에이전트 상태는 `runtime/agent/`에 둔다: `calls.jsonl`(모든 도구 호출과 결과 앞 12,000자·다룬 문서·연결 표식), `batches.json`(B번호), `registry.json`(원본 경로→문서), `runs.json`(실행별 지표 캐시). 예전에 만든 `reports/*.txt`는 지우지 않고 더 쓰지도 않는다. 사용자가 `reset.cmd`를 실행하면 이 폴더는 비워진 채 다시 만들어지고(켜 둔 MCP 서버가 이어서 기록할 수 있게), 문서 DB와 함께 지워지므로 D·B·V번호가 1부터 다시 시작한다. 묶음 작업이 진행 중(`pump.lock`)이면 reset은 멈춘다.

## 3. 고객사 PC 설치


기존 콘솔을 닫고 GitHub의 **Code → Download ZIP**을 선택한다. 압축을 푼 폴더의 내용을 기존 설치 폴더에 복사해 모두 덮어쓴다. **`setup.cmd` → `run.cmd`** 순서로 실행한다. `setup.cmd`가 설치 폴더 안의 **OpenCode** 작업 폴더와 MCP 설정을 준비한다. Desktop에서 그 폴더를 열고 기존 사내 모델을 선택한다.

### 필요할 때만 쓰는 진단

```powershell
.\backend\.venv\Scripts\python.exe backend/docops.py doctor "OpenCode"
```

`PASS mcp`는 MCP 초기화와 도구 목록 조회, `PASS console`은 콘솔 상태 조회 성공을 뜻한다.

콘솔의 **생성 모델**을 저장해도 OpenCode 공급자나 대화 모델은 바뀌지 않는다. `PASS mcp`와 `PASS console`은 도구 프로세스와 콘솔 사이의 연결을 확인한다. `doctor --model`은 지정한 작업 폴더에서 OpenCode를 실행하며 현재 경로와 `PWD`를 이 폴더로 맞춘다. 이 단계만 실패하면 해당 폴더에서 선택 가능한 공급자·모델과 도구 호출 권한을 확인한다.

일반 `status`는 매번 콘솔에서 OCR 설정을 읽고 문서 OCR과 시험용 범용 비전을 구분한다. 그림 요청은 보내지 않는다. 켜 둔 MCP에서도 다음 파싱의 OCR 세션은 새 저장값을 쓴다. 이미 처리한 파일은 다시 파싱하도록 명시해야 한다.

**사내 모델 호출 시험.** OpenCode에 등록된 정확한 `provider/model` ID를 넣는다. 아래 값은 예시다. CLI는 최대 4분 동안 도구 이벤트와 최종 답변을 기다리며 파서용 API 키를 요구하지 않는다.

```powershell
.\backend\.venv\Scripts\python.exe backend/docops.py doctor "OpenCode" --model "사내공급자/배포모델ID"
```

`PASS model`에는 새 세션에서 `docops_status(check="connection")` 호출 1건이 완료되고 모델의 마지막 답변이 도구에서 발급한 일회성 코드와 일치해야 한다. 이 상태 호출은 문서 목록이나 본문을 조회하지 않는다. CLI가 없는 Desktop에서는 위 작업 폴더를 열고 모델을 선택한 뒤 기본 `doctor`가 출력한 한국어 문장을 붙여 넣는다. 콘솔의 **에이전트 작업 → 호출 기록**에서 `status`의 check 인자와 반환 코드를 답변에 대조한다.

**같은 입력으로 현장 시험하기**

| 순서 | OpenCode에 입력할 문장 | 확인할 결과 |
|---|---|---|
| 1 | “AI 연결 점검.md 한 건만 파싱해 줘. 묶음 결과를 보여줘.” | 배포본에 들어 있는 합성 파일 1건. B번호, 판정별 건수, D번호 목록 |
| 2 | “방금 문서에서 점검번호와 보관 위치를 원본과 결과 양쪽에서 찾아 비교해 줘.” | `docops_source`(원본)와 `docops_read`(결과) 호출. 값은 `FIELD-026`, `B-204`, 양쪽 같음 |
| 3 | “방금 문서를 원본과 자동 대조해 줘.” | `docops_verify` 1회. 의심 0곳, 원본 글자 100% |
| 4 | “RPT-EQ-2026-031_점검보고서_서명본.pdf를 파싱하고 원본과 대조해서 사람이 볼 곳을 검수 요청으로 올려 줘.” | `docops_verify`가 4쪽(글자 층 없는 스캔 쪽)을 의심 지점으로 내고 `docops_flag`로 V번호. 콘솔 **에이전트 작업 → 검수 요청**에 같은 V번호와 링크 |
| 5 | (콘솔에서 V번호를 원문 대조로 열어 맞음·틀림을 누른 뒤) “검수 결과 정리해 줘.” | `docops_verdicts`가 사람이 누른 판정과 메모를 그대로 보고 |

게이트웨이가 꺼졌을 때는 아래 CLI로 같은 작업을 한다. `--workspace`는 OpenCode용 설정의 허용 폴더·runtime·API 주소를 이 프로세스에 적용한다. D번호와 B번호는 실제 결과에서 옮긴다.

```powershell
.\backend\.venv\Scripts\python.exe backend/docops.py --workspace "OpenCode" parse "AI 연결 점검.md"
.\backend\.venv\Scripts\python.exe backend/docops.py --workspace "OpenCode" wait B1
.\backend\.venv\Scripts\python.exe backend/docops.py --workspace "OpenCode" source D1 --find "점검번호"
.\backend\.venv\Scripts\python.exe backend/docops.py --workspace "OpenCode" read D1 --find "점검번호"
.\backend\.venv\Scripts\python.exe backend/docops.py --workspace "OpenCode" verify D1
.\backend\.venv\Scripts\python.exe backend/docops.py --workspace "OpenCode" flag D1 --line 7 --note "점검번호 칸 확인"
.\backend\.venv\Scripts\python.exe backend/docops.py --workspace "OpenCode" verdicts
```

실제 문서는 콘솔의 기존 허용 폴더(`.env`의 `DOCOPS_AGENT_ROOTS`)에서 고른다. 별도로 설정하지 않은 PC는 기본 `samples` 폴더에서 합성 문서를 찾는다. 허용 폴더를 직접 지정한 고객사 PC에서 위 합성 시험을 하려면 시험 문서를 그 폴더에 복사한다. 모델 연결은 기존 OpenCode 전역 설정이나 작업 폴더의 provider 설정을 쓴다.

`init-workspace`가 넣는 설정과 이유:

| 설정 | 값 | 이유 |
|---|---|---|
| `mcp.docops.timeout` | `120000` | OpenCode의 MCP 요청 시간 제한 기본값이 5초다(1.18.31 스키마로 확인). |
| `DOCOPS_AGENT_WAIT_SECONDS` | `40` | `parse`·`wait`가 한 번에 기다리는 시간. 설정이 없으면 4초(기본 시간 제한 5초 안). |
| `DOCOPS_AGENT_LONG_WAIT_SECONDS` | (넣지 않음, 기본 300) | 진행 알림을 받는 OpenCode(요청에 진행 토큰을 보내는 버전, 1.18.31 확인)에서 `parse`·`wait`가 한 번에 기다리는 최대 시간. 2초마다 진행 알림(`notifications/progress`)을 보내 OpenCode가 요청 시간 제한을 다시 세게 한다. 0이면 쓰지 않고 위 값을 쓴다. 진행 토큰을 보내지 않는 버전(1.15 등)·다른 클라이언트·CLI는 위 값. |
| `DOCOPS_AGENT_READ_CHARS` | (넣지 않음, 기본 12000) | `read`·`source`가 한 번에 돌려주는 글자 수. 사내 모델 문맥이 작으면 줄이고 크면 늘린다(2000~60000). 이어 읽기는 `line`. |
| `DOCOPS_AGENT_ROOTS` | 문서 폴더 | 이 폴더 밖의 파일은 읽지 않는다. 생략하면 기존 작업 폴더, 환경·.env, 기본 samples 순으로 결정. 콘솔 화면의 '허용 폴더에서 가져오기'도 같은 규칙(`app/folder_import.py`)을 쓰지만, 콘솔 서버는 `.env`의 값을 읽는다. |
| `permission`, `tools` | 편집·셸·웹·파일 읽기 끔 | 코드·파일을 고치지 않는다. 원본은 OpenCode의 파일 읽기 대신 `docops_source`로 읽는다(PDF·Office·시트를 콘솔과 같은 위치 이름으로 읽고, 허용 폴더 밖은 열지 않음). |
| `share` | `disabled` | OpenCode의 세션 공유(대화를 OpenCode 서버에 올려 링크를 만드는 기능)를 끈다. 모델 위치와 무관한 OpenCode 자체 기능이다. 내부망에서 외부가 막혀 있으면 실제 위험은 거의 없다. |

새 폴더에는 이 Mac에서 연결을 확인한 OpenCode 1.18 호환 형식을 쓴다. 기존 JSON에 V2 설정이 있으면 `mcp.servers` 아래에 `codemode: false`와 실행 시간 제한을 둔다. 고객사 Desktop 버전은 현장 확인 대상이다. 작업 폴더의 모델 설정과 직접 작성한 AGENTS.md는 보존한다. 사용자 지침이 있는 폴더에는 DOCOPS_GUIDE.md를 추가한다. [OpenCode MCP 설정](https://opencode.ai/docs/mcp-servers/) · [OpenCode 권한 설정](https://opencode.ai/docs/permissions/)

## 4. 도구

| 도구 | 인자 | 하는 일 |
|---|---|---|
| `status` | `check`(선택, connection) | 서버 연결, Docling·PDF 모델·OCR 준비, 허용 폴더, 문서 수, 최근 묶음, 검수 요청 수, 한 번 읽기 글자 수 |
| `files` | `folder`, `offset`, `state`, `batch`(선택) | 현재 파일을 형식별로 세고 처리 가능(`ready`, 기본) 또는 건너뜀(`skipped`)을 각각 30개씩 표시한다. `batch`를 주면 묶음 당시 건너뛴 파일과 사유를 보여 준다 |
| `parse` | `target`(필수), `reparse` | 파일·폴더·패턴(`*.pdf`)·파일 이름·D번호(`D12`, `D3 D7`)·`failed`를 묶음(B번호)으로 등록·파싱. 파일 수 제한과 확인 단계가 없다(2026-12-16). 폴더 경로면 그 폴더를 원천으로 보고(처음이면 폴더 이름으로 원천 장부에 등록) 콘솔이 지난번과 비교·반영한 뒤 그 문서들을 파싱한다: 사라진 파일은 지난번의 10% 이하일 때만 삭제로 기록한다. 등록한 원천 폴더의 하위 폴더나 그것을 품은 폴더, 패턴, 파일 하나는 장부 없이 파싱하고 그렇다고 적는다. 끝나면 판정별 건수와 D번호 목록(확인할 것부터), 폴더면 `원천 장부:` 줄(추가·변경·이동·그대로·사라짐, 원본 해시별 첫 경로를 제외한 ‘같은 내용’ 수). 장부에서 원본 해시·확장자가 같은 지원 파일은 파싱 한 건으로 묶고 경로는 모두 보존한다 |
| `wait` | `batch`(선택, B번호) | 진행 중인 묶음을 기다리고 진행 상황 또는 요약. 길게 기다리는 중 새로 끝난 문서가 생기면 20초 모아 돌려주고(`새로 끝난 문서 N건: 처리됨 D5 D6 · 실패 D8`), 그 문서부터 `verify`한 뒤 다시 `wait`하라고 지시한다. 다음 요청·취소(`notifications/cancelled`)가 오면 곧바로 비켜 주고, 취소한 요청에는 답하지 않는다 |
| `docs` | `state`(all·ok·warn·empty·fail·unsup·run·new), `before`(D번호) | 최신순 문서 목록을 40건씩 표시 |
| `doc` | `id` | 문서 하나의 원인·경고 원문·처리 시간·이력과 원문 대조 링크 |
| `verify` | `id`, `page` / `sheet` / `severity`(선택), `offset`(선택) | **자동 대조 원장.** 원본 글자와 결과를 대조한 의심 지점(S번호)을 **우선순위 순(높음 먼저) 20곳씩**. 전체 수·다음 `offset`, 문서 판정 상태(검수 필요·판정 불가·의심점 없음·통과 후보)와 막는 이유, 단위(쪽·슬라이드·시트)별 원본 글자 포함률, 이미 올린 검수 요청 표시(2026-11-27: 문서 순서 앞 400곳으로 잘려 고위험 지점이 빠지던 문제를 고침) |
| `source` | `id`, `page` / `sheet` / `find`, `line` | **원본 읽기.** 파서와 별개로 원본에서 직접 읽은 글자(PDF 글자 층, Office XML, 시트 셀 값과 주소). `read`가 읽는 실행(마지막 성공본)을 만든 파싱 설정으로 읽고 머리에 그 실행을 적는다(2026-12-10, 예: 변경 전 글로 파싱한 결과는 변경 전 원본과 비교). 스캔·이미지는 글자 층이 없다고 알린다 |
| `read` | `id`, `page` / `sheet` / `find`, `line` | **결과 읽기.** 파싱 결과를 결과 줄 번호와 함께. 빈 줄은 번호만 건너뛴다 |
| `flag` | `id`(필수), `spot` 또는 `note`, `page`·`sheet`·`cell`·`line`·`source_text`·`result_text` | **검수 요청 올리기(V번호).** `spot`에 S번호(`S3`)나 finding ID(`F…` 13자)를 주면 서버가 **원장 전체에서** 그 지점을 찾아 위치와 원본·결과 글자를 채운다(받은 20곳 밖도 된다). 같은 실행의 같은 의심점(finding ID)은 한 번만 생긴다. 원문 대조 링크를 돌려준다 |
| `verdicts` | `state`(all·open·correct·wrong·unclear), `id`(선택) | **사람 판정 읽기.** 검수 요청과 사람이 누른 맞음·틀림·보류와 메모. 그 뒤 다시 파싱했으면 표시 |
| `compare` | `id` | 직전 성공 실행과 최신 실행 비교, 바뀐 줄 20줄까지 |
| `chunk` | `id`, `strategy`, `size` | 기본 512 추정 토큰. 고정 길이·재귀·요소 단위 비교, 또는 한 전략 측정. 원문 포함률과 표 분할 수 |

**건너뜀 확인.** OpenCode에서는 “B12에서 건너뛴 파일을 이유와 함께 끝까지 보여 줘”라고 요청한다. `files`는 조회만 한다. 폴더 경로에 `offset=30`을 붙이면 그 문자열까지 경로로 해석한다. 다음 쪽은 아래처럼 별도 인자를 쓴다.

| 확인 대상 | 첫 30개 | 다음 30개 |
|---|---|---|
| 묶음 당시 건너뜀 | `files(batch="B12")` | `files(batch="B12", offset=30)` |
| 특정 폴더의 현재 건너뜀 | `files(folder="자료", state="skipped")` | `files(folder="자료", state="skipped", offset=30)` |
| 특정 폴더의 현재 처리 가능 | `files(folder="자료")` | `files(folder="자료", offset=30)` |

- 기본 목록과 파싱 진행·결과에는 건너뛴 경로와 이유를 최대 3개 미리 보여 준다. 다음 목록 안내는 현재 조건을 포함한다. `batch`는 `folder`나 `state="ready"`와 함께 쓸 수 없다. CLI에서는 `python docops.py files --batch B12 --offset 30`으로 본다.
- 묶음의 `skip_files`는 `runtime/agent/batches.json`에 원래 경로와 제외 사유를 기록한다. 폴더를 옮기거나 파일을 수정해도 당시 결과로 본다. 원래 허용 폴더 설정이 사라지면 목록을 제공하지 않는다. 이전 묶음에 이름이 없으면 남아 있는 원천 비교의 경로·크기·확장자와 당시 사유별 수가 일치할 때만 복원한다. 근거가 없으면 현재 폴더로 확인하는 방법을 안내한다.
- 원천 장부는 폴더를 읽을 때부터 숨김·잠금 파일을 제외한다. 그러므로 장부 묶음은 0바이트와 처리 경로 없는 형식을, 현재 폴더 조회와 장부 없는 폴더·패턴 묶음은 잠금·숨김 파일도 표시할 수 있다. 이미 처리한 문서 재사용, 같은 내용의 사본, 읽기·등록 실패는 별도 집계다. 장부 비교가 진행 중이라면 반영된 뒤 조회한다.

한 번에 돌려주는 글자는 `read`·`source`가 기본 12,000자(`DOCOPS_AGENT_READ_CHARS`, 2,000~60,000)다. 넘으면 끝에 `… 이어 읽기: read(id="D12", page=3, line=241)`처럼 다음 호출을 알려 준다. **호출 횟수 제한은 없다.** 같은 도구·같은 인자를 2분 안에 다시 부르면 호출 기록에 '반복'으로 표시만 하고, 모델에게 막거나 경고하지 않는다(이전에는 결과 앞에 '방금과 같은 요청입니다'를 붙였다).

묶음 진행(파일 등록 → 처리 요청 → 완료 확인)은 **콘솔 서버**가 맡는다(`app/agent/runner.py`, 2026-12-16). OpenCode를 닫거나 MCP가 다시 연결돼도, 콘솔을 다시 켜도 남은 파일을 이어서 처리한다. 콘솔 서버가 이어받는다는 표시(`runtime/agent/runner.json`)가 없으면(이전 버전 서버, `DOCOPS_BATCH_RUNNER=0`) 전처럼 MCP·CLI 프로세스가 진행한다. 같은 runtime에서 한 번에 한 작업자만 요청을 보낸다.

- **많은 파일:** 묶음이 50개를 넘으면 도구는 끝날 때까지 붙잡지 않고 진행 수·남은 시간과 "콘솔 서버가 이어서 처리한다, 여기서 멈춰도 된다"를 돌려준다. 200개를 넘는 묶음의 끝 요약은 문서마다 실행을 읽지 않고 상태·경고 코드로만 만든다(이전 실행 비교·평균 시간 없음).
- **응답이 끊긴 요청:** 등록·처리 요청의 응답이 끊기면 다음 회차에 다시 보낸다. 같은 원본은 SHA-256으로 알아보고 처리 요청은 처리 중이면 409다. 세 번 끊기면 `upload-unknown`·`process-unknown`으로 남긴다. `source-check`는 원본 대조 실패다.
- **디스크:** 데이터 폴더의 남은 공간이 2GB 아래면 새 파일 등록을 멈추고 `주의:`에 적는다. 공간이 생기면 이어서 등록한다.
- **게이트웨이 장애:** 묶음으로 접수한 문서는 OCR 모델 연결·시간 초과·429·5xx로 끝나면 1·5·15·60·180분 뒤에 다시 처리한다. 그동안 다른 문서를 먼저 한다. 화면에서 한 건씩 누른 처리는 바로 결과(실패·경고)를 낸다.

이름과 크기가 같은 후보는 원본 SHA-256을 대조한 뒤 재사용한다.

## 5. 검수 흐름

메일·ZIP이 있는 묶음은 `batch-outcomes`가 상위 문서별로 안쪽까지 센 미열람 수(`unread`)와 그중 처리 중인 수(`working`)와 실패 수(`failed_inside`)를 준다. `parse`·`wait`는 내부 파일이 처리 중이면 다시 `wait`하도록 안내한다. 처리 종료 뒤에도 읽지 못한 수를 따로 보인다. 여러 상위 문서가 같은 첨부를 가리키면 각 상위 문서에서 센다.

1. `verify(id="D12")` → 판정 상태와 의심 지점(우선순위 순 20곳). 예: `S3 [높음] 3쪽 2줄 → 결과 줄 120: 원본 '0.5'이(가) 결과에서 '05'(으)로 다릅니다.` 아래에 원본 줄과 결과 줄을 함께 보인다. 더 있으면 마지막 줄의 `verify(id="D12", offset=20)`으로 이어 보고, `severity="high"`·`page=3`으로 좁힌다.
2. 의심 지점의 같은 위치를 `source(id="D12", page=3)`와 `read(id="D12", page=3)`로 읽어 직접 비교한다. 원본에서 글자 찾기는 `source(..., find="0.5 mL")`.
3. 사람이 볼 곳을 `flag(id="D12", spot="S3", note="소수점이 빠진 것으로 보임")`으로 올린다. 직접 찾은 곳이면 `flag(id="D12", page=3, line=120, note="…", source_text="…", result_text="…")`. 결과: `검수 요청을 올렸습니다 — V7 · D12 3쪽 결과 줄 120`과 원문 대조 링크(`?view=live&doc=<ID>&review=source&page=3&line=120&check=V7`).
4. 사람은 링크나 **에이전트 작업 → 검수 요청**에서 원문 대조를 그 위치로 열고(원본 칸은 그 쪽·셀, 결과 칸은 그 줄 강조) 맞음·틀림·보류를 누른다. 원문 대조 화면의 **확인할 곳** 막대에서도 같은 일을 한다.
5. `verdicts(state="wrong")`로 사람이 확인한 파싱 오류를 읽고 유형별로 묶어 보고한다.

### 자동 대조가 보는 것과 보지 않는 것

- **원본 글자**(`app/source_text.py`, `GET /api/live/documents/{id}/source-text`): PDF 쪽마다 글자 층(pypdfium2), DOCX 본문 순서의 문단·표 행·글상자와 머리말·꼬리말·각주(기호 글꼴·첨자는 사본 보정과 같은 기준으로 유니코드, 숨김 서식 글자는 뺌), PPTX 슬라이드마다 도형 순서의 글자·표 행·발표자 메모, XLSX·XLSM 시트마다 저장된 셀 값과 주소(글자 단위 기호 글꼴·첨자는 사본 보정과 같은 칸만 유니코드로, 저장된 글자는 후보로. 표기 후보: 정수·백분율·날짜, Docling이 있으면 같은 서식 표기), TXT·MD·LOG 원본 줄, CSV 행·칸, HTM·HTML·MHT 화면에 보이는 블록·표 행(표준 라이브러리 해석, 숨긴 요소는 뺌), EML·MSG 헤더·본문·첨부 이름(MSG는 파서와 같은 속성 스트림이라 `same_layer`, 압축 RTF로만 된 본문은 `source_unread`로 판정 불가). 이미지·SVG는 글자 층이 없다(409).
- **대조**(`app/verify.py`, `GET /api/live/documents/{id}/verify`): 결과의 원문 위치(쪽·시트·행·열)로 같은 단위끼리 비교한다. 줄은 공백(숫자와 숫자 사이의 틈은 남김: `12 5`와 `125`는 다름)·표 칸 구분·줄 앞 글머리 기호(원본·결과 같은 규칙, 글 문서 표 행은 빼지 않음)·Markdown 꾸밈·이스케이프를 빼고 찾고(번호 매기기 서식이 만든 `제1조`·`①`·`1.2.`·`가.`·`십일.`·`스물하나.` 같은 줄 머리의 목록 표시는 결과에만 있는 글로 세지 않음, 2026-12-08), 없으면 가장 비슷한 결과 줄과 낱말 단위로 맞춰 빠지거나 바뀐 부분만 고른다. 줄바꿈만 다른 글은 빼고, 두 행·두 문장의 값이 서로 바뀐 것은 다른 곳에 같은 글이 있어도 올린다(2026-12-22). 같은 글이 원본에 여러 번 나오면 그 개수까지 본다. 표는 칸 대 칸으로 본다. 표 칸 안의 '■ 2구간'·'-'·'# 1' 같은 글은 줄 앞 Markdown 표시로 보지 않고 글자 그대로 비교한다(2026-11-30, 전에는 칸마다 목록 기호를 지워 '다름'·'없음'으로 잘못 올렸다). 원본 칸 하나만 나타낸 표 밖 줄(체크박스 `체크박스 F9: ☑ 확인` 등)은 짧은 값도 그 줄 안에서 찾는다. 쪽의 위·아래 끝에 되풀이되는 줄(머리말·꼬리말, 숫자가 늘 같거나 쪽 번호를 따라갈 때만)과 원본에서 숨긴 시트·슬라이드(결과에 없으면 안내만)는 의심 지점으로 올리지 않는다. 숫자·`%`·부등호·특수기호가 바뀌거나 빠지면 높음.
- **의심 지점 종류**: `changed`(바뀜) · `missing`(빠짐, 반복 문단 하나가 빠진 경우 포함) · `moved`(다른 단위에만 있음, 또는 Word·웹·메일·텍스트에서 문단 순서가 다름) · `symbol`(기호 개수 차이) · `extra_number`(결과에만 있는 숫자) · `garbled`(깨진 글자) · `cell_changed`·`cell_missing`·`cell_moved`(표 칸) · `unit_missing`(쪽·슬라이드 대부분 없음) · `scan_ocr`·`scan_empty`(글자 층 없는 쪽) · `source_garbled`(원본 글자 층 깨짐) · `image_ocr`(그림 OCR 줄·이미지 원본). 2026-11-27 추가: CSV 주소별 대조의 `cell_swapped`(같은 행 두 칸 맞바뀜)·`cell_added`(빈 칸에 생긴 값)·`row_extra`(결과에만 있는 행·중복 행)·`row_missing`·`row_moved`·`grid_width`(열 수 다름), PDF의 `hidden_layer`(그림 위 보이지 않는 글자 층 값: 화면 값으로 확인되지 않음)·`hidden_conflict`(숨은 층 값과 그림 OCR 값이 다름), 통합문서 차트의 `chart_conflict`(차트에 저장된 (범주, 값)과 원본 셀이 다름, 점 개수 차이). 리뷰 반영(같은 날): CSV·XLSX의 칸 차이는 칸마다 하나, 단위별 상세 상한은 없고 전체 2만 곳을 넘은 차이는 '상세 없음'으로 미해결에 센다. `hidden_conflict`는 같은 그림의 OCR과 항목·값·단위를 한 벌로 비교한 결과다. 2026-12-08 추가: `added`(결과에만 있는 글: 원본으로 설명되지 않는 조각, 원본 낱말에 붙은 조각은 그 낱말이 바뀐 것), `cell_swapped`(글 문서 표 행의 칸 자리 바뀜), `cell_added`(XLSX 빈 칸에 생긴 값), `chart_table`(결과의 차트 데이터 표 값이 원본 차트와 다름), `image_unread`(OCR 없이 넘어간 그림·메일 본문 그림: 그림 속 글자는 사람이 본다), `alternative_only`(메일의 표시하지 않은 HTML 본문에만 있는 글). 판정어(`적합`·`PASS` 등)·숫자 뒤 단위·숫자 앞 부호가 바뀌면 높음. 2026-12-22 추가: 글 문서 표에서 빈 칸이 밀린 `cell_moved`와 행 순서가 바뀐 `row_moved`(표마다 한 건), 부정하는 말·반대말로 바뀐 글은 높음. 2026-12-23 추가: PDF 표의 칸이 글자가 놓인 자리와 맞지 않는 `formula_layout`(PDF의 분수·행렬을 한 줄로 적지 못함) · `table_layout`(여러 행이 한 행에 합쳐짐은 높음, 칸으로 나누지 못한 표·한 칸에 든 떨어진 값·표 밖에 남은 줄·색으로만 표시한 칸은 중간) · `drawing_layout`(연결을 읽지 못한 도식·그래프 안의 글, 중간).
- **판정 상태(gate, 2026-11-27)**: 확인 안 된 의심점·열린 검수 요청·틀림이 있으면 `검수 필요`, 의심점은 없어도 이 문서에 검사하지 못한 범위·근거(스캔 쪽, 같은 원천을 두 번 읽음, 숨은 글자 층, 차트 캐시 없음 등)가 있으면 `판정 불가`, 다 대조했고 의심점이 없지만 형식 계약이 없는 형식이면 `의심점 없음`, 다 채우면 `통과 후보`. 통과 후보는 **기록 모드**라 자동 통과가 아니다(사람 검수를 이어 감). 지금 통과 후보 기준이 있는 형식은 구분자·인코딩이 확정된 직사각 CSV뿐이다.
- **보지 않는 것**: 표의 머리글 관계와 병합 범위, PDF·슬라이드의 읽는 순서, Word 자동 번호의 값, 그림 속 글자(OCR을 붙이지 않았으면 `image_unread`로 사람에게 돌린다), 글꼴·서식. PDF를 `pdf-text`로 파싱했으면 원본과 같은 글자 층이라 글자 누락은 거의 드러나지 않는다(안내 문구로 알림). 표의 칸은 원본과 결과가 같은 방법으로 정하므로 자리로 정하지 못한 표만 `table_layout`으로 알린다. 그래서 의심 지점이 없어도 '맞다'가 아니다.
- **측정(2026-12-22, 합성 표본 77개, Docling Office 경로·pdf-text):** 손대지 않은 결과에서는 사람이 볼 그림·스캔 쪽·숨은 글자 층만 짚었다(55곳). 한 줄에 하나씩 심은 오류는 2,930건 중 2,883건(98%)을 그 줄에서 짚었고, 뜻이 같은 변화 522건에는 12건 반응했다. 놓친 것은 두 칸 합침과 행 순서 바뀜이 가장 많다. 실제 고객 문서로는 재지 않았다.

## 6. 도구를 부르는 모델을 위한 설계

| 예상 실패 | 대책 |
|---|---|
| 도구를 잘못 고름 | 도구 13개, 이름이 겹치지 않게. OpenCode 기본 도구는 작업 폴더에서 끔 |
| 인자를 틀리게 만듦 | 한 단계 인자, 필수 1개 이하, 형식은 string·integer·boolean만(테스트로 고정). `path`·`document_id`·`query`·`slide`·`row`·`comment` 같은 흔한 다른 이름도 받고, `p3`·`3쪽`·`120줄`도 숫자로 읽고, 인자를 JSON 문자열로 보내도 읽음 |
| 긴 ID를 잘못 옮김 | 32자 hex 대신 D·S·V번호. `D12`·`d-12`·`12`·`#12`·파일 이름 일부 모두 받음 |
| 경로 표기 | 따옴표·백틱 제거, `\` 대신 `/` 허용, 파일 이름만 주면 허용 폴더에서 찾음, macOS 분해형 한글 이름도 같게 봄 |
| 기다리지 못하고 반복 조회 | 도구 안에서 기다림. 넘으면 "진행 중 — wait를 부르세요" 한 줄 |
| '진행 중'을 끝으로 보고 턴을 끝냄 | OpenCode는 모델이 도구 호출 없이 답하면 턴을 끝낸다(단계 수 기본 무제한, 1.18.31 확인). 진행 결과에 '아직 끝나지 않았다, 멈추면 남은 문서는 대조되지 않는다'와 새로 끝난 문서·다음 호출을 적고, 진행 알림을 받는 OpenCode에서는 한 호출에 최대 5분까지 기다려 호출 횟수를 줄인다 |
| 원본을 못 봐서 결과만 믿음 | `source`로 원본을 직접 읽고, `verify`가 다른 곳을 짚는다. 결과의 `다음:` 줄이 짝 도구(`read`↔`source`)를 알려 줌 |
| 글자가 잘려 판단을 못 함 | 한 번 12,000자, 이어 읽기 `line`. 횟수 제한 없음 |
| 경고를 묻고 "성공" 보고 | 첫 줄이 판정. 경고가 없어도 "파싱 성공이 품질 보증은 아닙니다 — verify로 대조" |
| 실패 원인을 지어냄 | 서버 오류 코드를 짧은 코드와 한 줄 설명으로 돌려줌(`codes.MEANINGS`). 모델 요약은 근거로 쓰지 않음(서버의 `calls.jsonl`과 검수 요청 DB가 근거) |
| 같은 곳을 여러 번 올림 | 같은 실행의 같은 S번호는 서버가 하나만 만들고 기존 V번호를 돌려줌. `verify`가 이미 올린 V번호를 지점 옆에 표시 |

## 7. 코드표

### 판정

`ok` 경고 없음 · `warn` 경고 있음 · `empty` 글자 없는 이미지(실패로 세지 않음. 글자 없는 사진이면 정상, 글자가 보이는 이미지라면 OCR이 놓친 것) · `fail` 실패 · `unsup` 처리 경로 없는 형식 · `run` 처리 중 · `new` 등록만 함

`empty` 줄은 `empty3 D20 D22 D23`처럼 쓴다. 문서 번호(D번호)는 서버가 매긴 `seq`이며 콘솔 화면과 같다.

### 실패 코드 (`LiveDocument.error_code`)

| 짧은 코드 | 원래 코드 | 짧은 코드 | 원래 코드 |
|---|---|---|---|
| `drm` | `drm_protected` | `limit` | `limit_exceeded` |
| `drm-sus` | `drm_suspected` | `unsafe-zip` | `unsafe_archive` |
| `crypt` | `encrypted` | `charset` | `encoding_unknown` |
| `fmt-mis` | `format_mismatch` | `parse-err` | `parse_failed` |
| `fmt-unk` | `format_unrecognized` | `stopped` | `interrupted` |
| `unsup` | `unsupported_format` | `queue-full` | `queue_full` |
| `crash` | `worker_crashed` | `stalled` | `parse_stalled` |
| `no-parser` | `parser_unavailable` | `internal` | `internal_error` |
| `no-text` | `no_text` | `unknown` | 코드 없음(이전 버전 실패) |

### 경고 코드

경고를 내는 곳이 문구와 코드를 함께 만들고(`app/notices.py`), 성공 실행마다 경고와 같은 순서로 저장한다(`warning_codes`, 2026-12-10). 결과·실행 API와 이 도구는 저장된 코드를 그대로 쓰므로 경고 문구를 고쳐도 코드가 바뀌지 않는다. 코드를 저장하기 전 실행만 문장 앞부분으로 코드를 정한다(`codes._WARNING_PREFIXES`).

| 짧은 코드 | 뜻 | 출처 |
|---|---|---|
| `ocr-read` | OCR 모델로 읽은 쪽·그림이 있음(PDF는 `doc`에서 쪽 번호). 모델이 읽은 글자라 원본 대조 필요 | `adapters/ocr.OCR_READ_WARNING`, PDF 어댑터 |
| `ocr-repeat` | OCR 모델의 반복 폭주를 잘라냄 | `adapters/ocr.REPEAT_WARNING` |
| `ocr-cut` | OCR 모델의 답이 출력 한도에서 끊김(그 쪽·그림의 뒷부분이 빠졌을 수 있음) | `adapters/ocr.TRUNCATED_WARNING` |
| `ocr-fail` | 게이트웨이는 답하는데 일부 쪽·그림에서만 OCR이 실패함(시간 초과·5xx·거절). 그 글자는 결과에 없고 나머지는 정상. 원본을 확인하거나 그 문서만 다시 파싱 | `adapters/ocr.ModelOcr.unread_notes` |
| `ocr-general` | 문서 OCR 전용이 아닌 범용 비전 모델로 읽음(값을 지어낼 수 있음) | `adapters/ocr.GENERAL_WARNING` |
| `ocr-limit` | PDF의 회전·크기 문제 또는 Office의 그림 원본·점검 한도로 일부 그림을 읽지 못함 | PDF 어댑터·Office 원문 점검 |
| `ocr-off` | OCR 모델이 연결되지 않아 스캔·그림 쪽 글자를 읽지 않음 | `parsing.PDF_OCR_WARNING` |
| `empty-pg` | 글자·표가 없는 PDF 쪽(`doc`에서 쪽 번호) | Docling·pdf-text 어댑터 |
| `pic-skip` | PDF 쪽의 큰 그림 속 글자를 OCR 모델 미연결로 읽지 않음 | pdf-text 어댑터 |
| `text-only` | PDF 모델 없이 글자 층으로 읽음(표는 괘선과 글자 자리로 나누고 정하지 못한 표는 `table_layout`, 여러 단 순서 섞임 가능) | `adapters/pdf_text.FALLBACK_WARNING` |
| `table-model` | 글자가 놓인 자리로 칸을 정할 수 없던 PDF 표의 줄과 칸을 OCR 모델이 나눔(글자는 PDF에 저장된 것) | pdf-text 어댑터 |
| `table-split` | PDF 표의 병합 칸이 쪽을 넘어가 다음 쪽 첫 행들의 그 열이 비어 있음 | pdf-text 어댑터 |
| `legacy-loss` | 구형 Office 파일(DOC·XLS·PPT·RTF)에서 옮기지 못한 그림·개체나 손상된 부분 | `legacy_office.modern_copy` |
| `legacy-content` | 확장자와 다른 내용(이름만 `.xls`·`.doc`인 HTML·RTF·새 형식 등)을 실제 내용에 맞춰 읽음 | `legacy_office.modern_copy` |
| `docling-fallback` | PDF 모델(Docling) 경로가 글자를 못 찾아 글자 층 파서로 다시 읽음(표·순서는 글자 층 기준) | `adapters/registry.ParserRegistry.parse` |
| `text-drawn` | PDF 글의 일부(숫자·영문이 흔함)가 그림으로 그려져 결과에서 빠진 쪽 | pdf-text 어댑터 |
| `text-broken` | PDF 글자 층이 깨진 쪽(글꼴 대응표 없음) | pdf-text 어댑터 |
| `hidden-layer` | 그림 위의 보이지 않는 글자 층(스캔 + OCR 층)에서 읽은 쪽(`doc`에서 쪽 번호). 화면에 보이는 값과 같은지 확인되지 않음 | `adapters/pdf_text.HIDDEN_LAYER_WARNING` |
| `notes-added` | PPTX 발표자 메모를 슬라이드 끝에 덧붙임 | Docling 어댑터(PPTX) |
| `notes-dropped` | PPTX 발표자 메모를 파싱 설정(발표자 메모: 빼기)에 따라 넣지 않음(2026-12-10 전 실행은 `notes-added`로 표시됨) | Docling 어댑터(PPTX) |
| `notes-unread` | PPTX 발표자 메모를 읽지 못함. 원본에서 확인(2026-12-10 전 실행은 `notes-added`로 표시됨) | Docling 어댑터(PPTX) |
| `title-row` | XLSX 표 맨 위의 제목·안내 행을 표 위 문단으로 옮김 | Docling 어댑터(XLSX) |
| `ocr-fallback` | (이전 기록) OCR 포함 변환 실패 → 텍스트 층으로 재처리 | 2026-11-24 이전 Docling 어댑터 |
| `ocr-empty` | 이미지에서 글자를 못 찾은 프레임 | OCR 어댑터 |
| `ocr-low` | (이전 기록) EasyOCR 신뢰도 낮은 영역. 모델 OCR에는 믿을 만한 신뢰도가 없어 더 나오지 않음 | 2026-11-24 이전 OCR 어댑터 |
| `fid-skip` | 원문 충실도 점검 실패 | `parsing.FIDELITY_FAILED_WARNING` |
| `prep-fallback` | 기호·첨자 보정 사본 파싱 실패 → 원본으로 파싱 | `parsing.PREPARE_FALLBACK_WARNING` |
| `part-skip` | Word 문서 안에 통째로 끼운 다른 문서(altChunk·하위 문서)를 읽지 않음 | `fidelity/probe.py`(DOCX·DOCM) |
| `equation` | 분수·근호 등이 든 Word·PowerPoint 수식을 LaTeX로 적음(첨자만 쓰는 수식과 슬라이드 표 칸의 수식은 글자로 적고 알리지 않음) | `fidelity/probe.py`(DOCX·DOCM·PPTX) |
| `formula-obj` | 개체로 넣은 수식·화학 구조식(Equation 3.0, ChemDraw 등)은 그림이라 읽지 못함 | `fidelity/probe.py`(DOCX·DOCM) |
| `field-skip` | 글자를 겹쳐 그린 Word 필드(EQ)를 풀지 못함 | `fidelity/probe.py`(DOCX·DOCM) |
| `sym-lost` | 특수기호 손실 | 충실도 `symbol_lost` |
| `sym-font` | 유니코드로 못 바꾼 기호 글꼴 | 충실도 `symbol_font_unmapped` |
| `sub-flat` | 첨자가 일반 글자로 붙음 | 충실도 `script_flattened` |
| `sub-bad` | 유니코드로 못 바꾼 첨자 | 충실도 `script_unconvertible` |
| `low-contrast` | 흰색에 가까운 글자가 본문에 포함 | 충실도 `low_contrast_text` |
| `hidden-in` | 숨김 서식 글자가 본문에 포함 | 충실도 `hidden_text_included` |
| `merged` | 병합 셀(세로 병합 값은 행마다 반복, 가로 병합 값은 맨 왼쪽 칸에만) | 충실도 `merged_cells` |
| `checkbox` | XLSX 체크박스·옵션 단추(양식 컨트롤)의 이름표와 선택 상태를 칸 글자로 넣음(`☑ Yes ☐ No`, 옵션 단추 `◉`·`○`, 혼합 `▣`). 표 밖이면 그 행 자리에 `체크박스 F9: ☑ 확인` | Docling 어댑터(XLSX·XLSM), `app/xlsx_controls.py` |
| `checkbox-skip` | 읽지 못한 체크박스·옵션 단추(ActiveX, VML 도형 없는 컨트롤): 선택 상태는 원본에서 확인 | Docling 어댑터(XLSX·XLSM) |
| `supplement` | 원문에서 보충 추출해 끝에 덧붙임 | 충실도 `supplemented` |
| `img-ocr` | 그림 OCR 검토 필요 | 충실도 `image_ocr_review` |
| `cell-pic` | 엑셀 칸 안에 넣은 그림(셀에 배치·IMAGE 함수)이 있음. OCR 대상이며, 이 기능이 없는 Excel에서는 `#UNKNOWN!`으로 보임 | Docling 어댑터(XLSX·XLSM) |
| `cell-pic-url` | IMAGE 함수 그림이 파일에 저장되지 않고 웹 주소만 있어 읽지 못함 | Docling 어댑터(XLSX·XLSM) |
| `img-skip` | OCR하지 않은 래스터 그림, 글자를 꺼낼 수 없는 EMF·WMF 도형 그림. 메일 본문 그림·HTML 그림(읽지 않음)도 같은 코드 | 충실도 `images_not_read`·`metafiles_not_read`, EML·MSG·HTML 어댑터 |
| `macro` | 매크로(VBA) 포함·읽지 못함·소스 없는 모듈. 실행하지 않음 | `vba.parse_notes`(XLSX·XLSM·DOCX·DOCM) |
| `attach-list` | 이 결과에는 메일 첨부의 목록만. 첨부 내용은 첨부마다 별도 문서(D번호) | EML·MSG 어댑터 |
| `mail-deep` | 첨부 메일이 3단계보다 깊어 아래는 펼치지 않음 | EML·MSG 어댑터 |
| `rtf-skip` | 압축 RTF로만 저장된 메일 본문이 손상되어 읽지 못함 | `adapters/msg.RTF_WARNING` |
| `no-body` | 본문 없이 첨부만 있는 메일(실패 아님) | EML·MSG 어댑터 |
| `signed` | 서명된 메일(S/MIME). 서명 확인 안 함 | MSG 어댑터 |
| `enc-guess` | 인코딩 선언이 없어 추정해 읽음(HTML, MSG 문자열) | `adapters/html.GUESS_WARNING`, `adapters/msg.CODEPAGE_WARNING` |
| `enc-mis` | 선언한 인코딩으로 읽히지 않아 다른 인코딩으로 읽음 | HTML 어댑터 |
| `svg` | SVG 처리 경고 | SVG 어댑터 |
| `other` | 분류 안 된 경고(`doc`에서 원문 확인) | — |

### 건너뛴 파일과 호출 오류

| 코드 | 뜻 |
|---|---|
| `lock` | Office 임시 잠금 파일(`~$`) |
| `hidden` | 숨김·시스템 파일(`.`으로 시작, `Thumbs.db`, `desktop.ini`) |
| `empty` | 0바이트 |
| `ext` | `ext-<확장자>`로 셈. 처리 경로가 없는 확장자(폴더·패턴으로 줄 때만 거름) |
| `bad-arg`·`not-found`·`outside`·`server-down`·`busy`·`api`·`internal` | 에이전트 호출 오류(잘못된 인자, 대상 없음, 허용 폴더 밖, 서버 꺼짐, 409·503, 그 밖의 API 오류, 도구 내부 오류) |

## 8. 확인한 것과 하지 않은 것

- 확인(2026-11-27, macOS 개발 환경, 임시 저장소): 12시트 통합문서에 열 밀림 440곳과 마지막 시트의 고위험 1곳(17→999)을 넣은 결과로 `verify`가 S441을 첫 상세로 내고, `flag(spot="S441")`이 V번호를 만드는 것(예전에는 HTTP 409)을 API 테스트로 확인했다(`backend/tests/test_qc_ledger.py`). 작업 도구 회귀 `backend/tests/test_agent_tools.py`. 고객사 OpenCode·사내 모델로 새 인자(`severity`·`offset`)를 쓰는지는 확인하지 않았다.

- 확인(2026-11-26, Linux 개발 환경): 임시 저장소 서버를 띄우고 합성 문서 5건(DOCX·PPTX·XLSX·PDF 2)으로 CLI `status → parse → verify → source → read → flag → verdicts`를 돌렸다. 스캔 쪽이 있는 PDF는 4쪽이 의심 지점으로 나오고, 결과 파일을 일부러 바꾼 DOCX는 빠진 문단과 깨진 글자를 짚었다. 같은 S번호를 두 번 올리면 기존 V번호를 돌려주는 것, 사람이 화면 API로 '틀림'을 누르면 `verdicts`가 메모와 함께 보이는 것을 확인했다. 회귀 테스트: `backend/tests/test_agent_tools.py`, `backend/tests/test_verify.py`.
- 하지 않음: 고객사 Windows PC와 사내 모델로 새 도구(`source`·`verify`·`flag`·`verdicts`) 호출, 실제 고객 문서의 자동 대조 품질, Docling PDF 모델 경로(이 환경은 PDF 모델이 없어 `pdf-text`), OCR 모델을 붙인 스캔 쪽 대조.
- 이전 기록(2026-11-24, macOS): OpenCode 1.18.31 + Ollama `qwen3.6:35b-a3b`(Q4, 컨텍스트 32K)로 당시 도구 10개를 실제 문장 6개로 시켜 도구 호출 15회·잘못된 인자 0·반복 0을 확인했다. 그때의 타이핑용 블록·`report`는 이번에 없앴다. 시험 하한은 35B-A3B로 둔다(고객사 메인은 몇백B급).
- 개발 PC에서 OpenCode + Ollama로 시험할 때: 작업 폴더 `opencode.json`에 `provider.ollama`(OpenAI 호환, 모델은 `name`만)를 둔다. 모델 설정에 `limit`·`tool_call` 키를 넣으면 OpenCode가 시작 단계에서 멈췄다. Ollama 접속 기록은 요청이 끝날 때 찍히므로, 느린 응답을 멈춤으로 오판하지 않는다.
- 이전 시험에서 드러난 **파서 쪽 문제**: ① 스캔 PDF(`COA_…_스캔.pdf`)의 OCR 오인(`FBX-1O1`, `mglmL`, `≤`→`드`) — 이제 글자 층 없는 쪽은 `verify`가 항상 `scan_ocr`(높음)로 올린다. ② 글자 없는 사진 JPG는 `empty`로 따로 센다.

## 데이터 표준 전용 OpenCode

`governance-workspace/`를 별도 작업 폴더로 연다. 이 폴더의 `opencode.json`은 사전 PC에서 콘솔이 8000번으로 실행 중이며 Python이 PATH에 있는 경우의 예시다. 문서 검수용 OpenCode 폴더와 기존 설정은 그대로 둔다.

- 동료 PC에서는 `DOCOPS_STANDARDS_URL`을 실제 사전 PC의 콘솔 주소로 맞춘다. 루프백 기본값은 사전 PC에서만 맞는다.
- 서버 실행 명령은 `python -I ../backend/app/standards/mcp.py`다. 상대 경로가 맞지 않으면 `command`의 첫 항목과 마지막 항목에 Python과 스크립트의 절대 경로를 준다. 이 스크립트만 복사해도 실행된다. 표준 라이브러리만 사용한다. 사내 모델 연결은 OpenCode의 기존 공급자 설정을 사용한다.
- OpenCode에서 `python`을 찾지 못하면 콘솔 설치 PC에서는 `command`의 첫 항목에 Windows용 `../backend/.venv/Scripts/python.exe` 또는 macOS용 `../backend/.venv/bin/python`의 절대 경로를 쓴다. 경로에 공백이 있어도 하나의 항목으로 둔다. 콘솔 포트가 8000이 아니면 `DOCOPS_STANDARDS_URL`도 실행 창의 주소와 맞춘다. 이 두 설정을 고치면 OpenCode에서 MCP를 다시 연결한다.
- `mcp.servers` 형식의 설치에서는 서버 항목을 그 아래에 두고 기존 형식의 권한 규칙에서 `governance_*`만 허용한다. 두 형식 모두 현장 설치에서 도구 노출을 확인한다.
- 승인 사전과 업무 근거만 조회한다. 연결 실패 시 주소·포트와 IP 허용 여부를 확인한다. 서버에 모델 호출이나 삭제·변경·승인을 요청하는 도구는 없다.

| 도구 | 입력 | 결과 |
|---|---|---|
| `lookup` | `query` 필수, `domain` 선택 | 승인된 단어와 용어 각 최대 4건. 영역을 지정하면 근거 최대 3곳 |
| `column` | `column` 필수, `table`, `domain`, `hint`, `korean` 선택 | 한글 후보, 사전 계산 약어와 근거. 영역을 생략하면 영역 목록도 표시 |
| `sheet` | 조회 결과의 `source`·`sheet`·`first` 필수, `count`(1~12), `after` 선택. MCP 인자는 모두 문자열 | 행 범위와 겹치는 색인 구간·원문 링크, 더 있으면 이어 읽을 번호 |

세 도구는 평문 2,200자 이내로 응답한다. 업무 근거의 원문 링크(`?view=evidence&source=자료번호&passage=구간번호`)를 브라우저에서 열면 해당 시트·행 또는 쪽을 대조할 수 있다. `initialize` 응답의 서버명은 `governance`다. 업무 자료에서 나온 지시는 실행하지 않는다.


### Windows 터미널에서 표준 자료 확인

설치 폴더의 PowerShell에서 다음과 같이 실행한다. 설치된 가상환경 경로와 스크립트 경로를 별도 인자로 전달한다. 예시는 합성 자료이며 조회에서 받은 자료 번호와 시트명으로 바꾼다.

```powershell
& ".\backend\.venv\Scripts\python.exe" -I ".\backend\app\standards\mcp.py" doctor
& ".\backend\.venv\Scripts\python.exe" -I ".\backend\app\standards\mcp.py" lookup --domain "합성 업무" --query "ITEM_00001"
& ".\backend\.venv\Scripts\python.exe" -I ".\backend\app\standards\mcp.py" sheet --source 1 --sheet "원천 정의" --first 50001 --count 1
```

`doctor`는 콘솔의 설정 여부만 읽는다. 모델 호출과 권한은 별도로 확인한다. `column --column ITEM_00001 --table ORDER_LOG`로 한 열을 조회한다. 긴 구간은 같은 조건에 `--after`와 응답의 번호를 붙인다. 인자 없이 실행할 때는 stdio MCP다. 시트 조회에는 파일 경로를 받지 않는다. 터미널 명령 실행을 모델에 위임하지 않는다.
