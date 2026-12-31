# Local document API

사용자가 명시적으로 요청한 파일을 처리하는 실험용 백엔드입니다. `frontend/dist`가 있으면 같은 주소에서 화면도 제공합니다. 서버는 단일 프로세스로 실행합니다. 아래 개발 명령은 이 PC에서만, 루트의 `run`은 같은 망에서도 접속할 수 있습니다.

Milvus는 설정 › 벡터 DB 연결(`/api/vectordb/milvus/settings`)에서 설정합니다. 화면에서 저장하면 이 서버의 컬렉션 탐색·적재·검색에 함께 적용됩니다. 기본 DB의 실제 컬렉션 관리는 `/api/vectordb/milvus/collections`에서 수행합니다. 이름 변경과 삭제는 콘솔의 등록 기록과 Milvus가 일치할 때만 허용합니다. 벡터 관리와 검색 비교는 [검색과 임베딩 점검](../docs/reports/search-and-embedding.md)을 따릅니다.

[모델 연결](../docs/MODEL_GUIDE.md)은 `/api/models`에서 설정합니다. 화면 저장값은 해당 서버의 다음 요청에 반영되고 `.env`보다 우선합니다. 저장 자체는 모델을 부르지 않습니다. 생성 모델은 청킹과 일반 사전의 AI 기능, 임베딩은 청킹·검색·평가, OCR은 문서 처리에 씁니다. 리랭커와 판단 모델은 연결 시험만 제공합니다. [API 계약](../docs/API_AND_DATA_CONTRACT.md)

## 설치와 실행

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock.txt   # 정확한 버전(권장). 범위 지정은 requirements.txt
uvicorn main:app --host 127.0.0.1 --port 8000
```

보통은 루트의 `setup.cmd`·`setup.sh`가 이 과정을 대신하며, 기본 모드에서 Docling까지 같은 `.venv`에 준비합니다(`--lite`는 Docling 제외). PDF 모델은 `--fetch-models`(huggingface.co)나 `--models <ZIP>`을 줄 때만 넣습니다. 실행은 `run.cmd`·`run.sh`입니다. 아래는 손으로 설치하는 방법입니다. 기본 잠금 파일만으로 TXT, CSV, MD, LOG를 파이썬 표준 라이브러리로 읽습니다. PDF·Office에는 Docling을 추가로 설치합니다(Python 3.12).

```bash
pip install -r requirements-docling.lock.txt   # Windows 포함 정확한 버전
```

패키지 설치에는 패키지 저장소 접근이 필요할 수 있습니다. Docling PDF 처리는 미리 내려받은 모델 파일이 필요하며, 로컬에 `~/.cache/docling/models`가 있으면 이를 사용합니다. 다른 위치를 사용할 때는 서버를 시작하기 전에 지정합니다.

```bash
export DOCOPS_DOCLING_ARTIFACTS=/path/to/prepared/models
```

`huggingface.co`가 막힌 PC는 모델을 받을 수 없습니다(2026-11-25 고객사 PC에서 확인). 접속되는 PC에서 `scripts/prepare-offline.py --models-only`로 모델 ZIP을 만들어 옮긴 뒤 `setup --models <ZIP>`으로 설치합니다. 묶기·검증·설치 로직은 `app/model_bundle.py`, setup 쪽 호출은 `check_local.py --models-from`입니다. `setup --fetch-models`는 받기 전에 `huggingface.co`(또는 `HF_ENDPOINT`)에 접속되는지 10초 안에 확인합니다. 기본 setup은 접속하지 않습니다(`check_local.py`를 `--fetch-models` 없이 부름).

**OCR은 문서 OCR 모델만 씁니다(2026-11-24 결정).** 라이브러리 OCR(EasyOCR 등)은 쓰지 않습니다. 콘솔 '모델 연결'이나 `.env`의 `OCR_BASE_URL`·`OCR_MODEL`·`OCR_MODE`로 OpenAI 호환 비전 API의 OCR 모델(고객사 게이트웨이 서빙 예정, 개발 중에는 llama.cpp·Ollama)을 연결하면 PDF의 글자 층 없는 쪽과 쪽 면적 10% 이상 그림, 이미지 파일(PNG·JPEG·BMP·TIFF·GIF·WebP), Office·SVG 안 그림을 읽습니다. 방식은 기본 `auto`입니다(`choose_method`): `region`은 Docling 레이아웃 영역마다, `page`는 쪽 전체를 한 번 호출합니다. 범용 비전 모델을 임시로 시험할 때는 모델 종류를 `general`(`OCR_KIND`)로 둡니다(추론 끄기 요청·받아쓰기 지시문·결과마다 경고). OCR로 읽은 결과에는 항상 원본 대조 경고가 붙습니다. 연결 전에는 스캔 PDF는 텍스트 층만 읽고 `OCR 미적용` 경고를 남기며(글자 층이 없으면 `no_text`), 이미지 파일은 'OCR 모델 미연결'(`parser_unavailable`)로 처리하지 않습니다. 후보 모델 비교는 [OCR 모델 비교](../docs/reports/ocr-bench/README.md)에 있습니다.

## API

- `GET /api/health`: 서비스와 로컬 처리 제공 상태
- `GET /api/live/documents`: 실제 로컬 문서 목록
- `POST /api/live/documents?filename=…`: 파일 바이트를 본문 그대로(`application/octet-stream`) 업로드. 업로드는 저장만 수행합니다.
- `GET /api/live/documents/{id}`: 처리 상태
- `POST /api/live/documents/{id}/process`: 처리 요청 접수. 응답은 `202`와 `processing` 상태입니다. `processing`은 실제 처리 중 또는 대기 중을 뜻합니다. 중복 요청은 `409`입니다.
- `GET /api/live/documents/{id}/result`: 마지막 성공 결과와 파서 정보, `is_stale`, `warnings`를 반환합니다. 재처리 중이거나 실패한 경우에도 이전 성공 결과가 있으면 `is_stale: true`로 반환하고, 성공 이력이 없으면 `409`입니다. OCR 없이 처리한 PDF에는 미적용 경고를 남깁니다.
- `GET /api/live/documents/{id}/history`: 로컬 처리 이력
- `GET /api/live/documents/{id}/source`: 저장된 원본(PDF는 인라인, 나머지는 첨부). `?view=display`는 원문 보기용으로, DOCX·DOCM의 기호 글꼴 글자만 결과와 같은 유니코드로 바꾼 사본입니다. 내려받기는 늘 원본입니다.
- `GET /api/live/documents/{id}/source-preview`: 원문 보기용 미리보기. 텍스트는 앞부분, XLSX·XLSM은 시트 칸 값과 칸 서식·행 높이·메모·셀 위 그림·글상자·도형·양식 컨트롤·차트의 자리
- `GET /api/live/documents/{id}/source-media?part=`: XLSX·XLSM 안 그림 한 장(`source-preview`가 준 `xl/` 아래 경로만, TIFF는 PNG로)
- `GET /api/live/documents/{id}/source-text`: 파서와 별개로 원본에서 직접 읽은 글자(단위 목록, `?unit=`, `?find=`·`limit`·`ignore_spaces`: 찾은 줄과 줄 수·횟수·시트 셀). 이미지·SVG처럼 글자 층이 없으면 `409`
- `GET /api/live/documents/{id}/verify?run=`: 결과와 원본 글자의 자동 대조 원장. 사람이 원문 대조로 볼 의심 지점(S번호)을 우선순위 순으로 한 쪽씩(`severity`·`unit`·`offset`·`limit`·`unreviewed`)과 문서 판정 상태(검수 필요·판정 불가·통과 후보, 기록 모드). 판정이 아니라 후보입니다. 단건은 `…/verify/spots/{S번호|finding ID}`
- `GET /api/live/qc-summary`: 반입 전체 → 파싱 완료 → 자동 대조 → 판정 상태 깔때기
- `GET /api/live/documents?q=&status=&format=&sort=&cursor=&limit=`: 문서함 한 쪽과 확장자·상태별 수(조건이 없으면 예전처럼 전체 목록). `POST …/process`의 바디로 텍스트·CSV의 구분자·인코딩을 지정할 수 있습니다
- `GET·POST /api/live/reviews`, `PATCH /api/live/reviews/{n}`: 검수 요청(V번호)과 사람의 판정(맞음·틀림·보류·메모). 작업 에이전트의 `flag`와 원문 대조 화면이 만듭니다
- `GET /api/agent/activity`: 작업 에이전트의 묶음·호출 기록(결과 전체 포함)과 에이전트가 다룬 문서

전체 계약은 [API·데이터 계약](../docs/API_AND_DATA_CONTRACT.md)에 있습니다.

### 파싱 전 판별과 원문 충실도 (2026-11-19)

- 처리 요청 시 파서보다 먼저 **내용 서명**을 본다. DRM으로 감싼 파일(`drm_protected`/`drm_suspected`), 암호 문서(`encrypted`), 확장자와 내용이 다른 파일(`format_mismatch`)은 파서를 부르지 않고 `failed`와 `error_code`로 남긴다. DRM은 판별만 하며 복호화하지 않는다. 제품 머리말은 `DOCOPS_DRM_SIGNATURES`로 등록한다(`.env.example` 참고).
- DOCX·XLSX·XLSM·PPTX는 `runtime/work/`에 임시 사본을 만들어 Word '기호 삽입'(Symbol 글꼴)·위/아래첨자를 유니코드(`≥`, `m²`, `CO₂`)로 바꾼 뒤 파싱한다. 원본은 바꾸지 않고 사본은 처리 후 지운다. `DOCOPS_OOXML_PREPARE=0`이면 끈다.
- 파싱 뒤 원본 XML을 직접 읽어 결과와 대조한다: 특수기호 손실 수, 병합 셀, 흰색에 가까운 글자·숨김 글자, OCR 없이 읽지 않은 그림 수. 결과에 없던 글상자·SVG 글자는 결과 끝 `## 보충 추출`에 원문 위치와 함께 덧붙인다. 보고서는 `result`·`runs/{run_id}` 응답의 `fidelity`, 요약은 `warnings`.
- PDF 모델 파일이 없으면 PDF는 `app/adapters/pdf_text.py`(`pdf-text`, pypdfium2 글자 층)로 읽는다. 쪽 위치·한계 경고·큰 그림/깨진 글자 층 경고를 남기고, 글자 층 없는 쪽과 큰 그림은 OCR 모델이 있으면 읽는다. 모델이 갖춰지면 Docling으로 돌아간다(`ParserRegistry.parser_name`).
- Docling 결과 보강(`DoclingAdapter._structure`, `app/adapters/markdown_edit.py`): XLSX·XLSM 시트 제목, PPTX 슬라이드 위치와 발표자 메모(`app/adapters/pptx_notes.py`), 표 앞 빈 줄, 표 맨 위 전체 너비 병합 제목 행을 표 위 문단으로. 줄을 끼우면 원문 위치도 함께 민다. 테스트는 `tests/test_parser_structure.py`.
- Word 번호 매기기(`app/adapters/word_numbering.py`, 2026-12-08): DOCX·DOCM은 Docling Word 처리기를 상속한 처리기로 읽는다. 한글 번호 형식과 `1)`·`(1)`·`제%1장` 같은 번호 모양을 `lvlText`대로 만들고(번호 제목은 번호 목록·수준별로 셈), 나머지 번호는 Docling 그대로다. Docling 내부 메서드에 기대므로 Docling을 올리면 `tests/test_word_numbering.py`로 확인한다.
- DOCM은 DOCX와 같은 경로로 읽는다. Docling의 Word 처리기가 매크로 사용 본문 형식을 받지 않아 내용 형식만 DOCX로 바꾼 메모리 사본을 넘긴다(`adapters/docling._word_source`). HTM·HTML·MHT는 `app/adapters/html.py`(인코딩 판정·MHT 풀기·첨자 보정 → Docling HTML, 첫 제목 앞 글 보존, 외부 자원 안 엶), MSG는 `app/msg.py`(CFB 속성 읽기) + `app/adapters/msg.py`(EML과 같은 결과 모양)다.
- XLSM은 XLSX와 같은 Docling 워크시트 경로(위치 대조·원본 셀 미리보기·원문 대조 포함)로 읽는다. 매크로는 실행하지 않는다. `app/vba.py`가 `vbaProject.bin`의 모듈 목록과 소스를 읽어([MS-OVBA] 압축 해제) 결과 `warnings`에 모듈·줄 수와 자동 실행 프로시저를 남기고, 구조 분석에 모듈 목록(`stats.macro`)과 매크로 코드 속 경로·URL·문서번호 후보를 넣는다. 코드는 결과 본문에 넣지 않는다. 테스트는 `tests/test_xlsm.py`.
- 엣지 케이스 회귀 테스트는 `tests/test_edge_cases.py`. Docling 실측 테스트 1개는 Docling이 설치된 가상환경에서만 돈다.

원본, SQLite DB, 결과는 프로젝트의 `runtime/`에 남으며 Git 대상에서 제외됩니다. 파일명은 메타데이터로만 사용하고 실제 경로는 서버가 생성한 ID를 사용합니다. 업로드 크기와 CSV 행 수 제한은 없습니다. 단일 서버와 전용 단일 파싱 워커를 전제로 하며, 대기 건수 제한은 없습니다. 서버 종료 시 대기 작업은 실패 상태로 기록되며, 갑작스러운 종료로 남은 진행 중 상태는 다음 시작 시 실패 상태로 복구됩니다. 마지막 성공 결과는 재처리 실패나 중단 이후에도 보존합니다. 이 서비스는 운영용 인증·권한 시스템을 포함하지 않습니다.

## 원천 장부와 문서별 JSONL

원천 장부는 원본 해시와 확장자가 같은 문서만 재사용합니다. `GET /api/live/sources/{id}/document-set.jsonl`은 마지막 반영 원천의 경로마다 본문·메타 한 행을 보냅니다. `include_deleted=true`면 삭제 기록을 포함합니다. [열과 상태 계약](../docs/API_AND_DATA_CONTRACT.md#161-문서별-jsonl-계약)과 [합성 측정](../docs/reports/document-set-deduplication.md)을 참고하세요.

## 테스트

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```
