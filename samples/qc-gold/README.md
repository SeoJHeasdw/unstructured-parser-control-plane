# 정답셋(사실 단위)

파서 결과가 맞는지, 그리고 자동 대조(원본 ↔ 결과)가 틀린 곳을 짚는지를 **사람이 정한 정답**으로 잰다.
자동 대조는 원본 글자와 결과를 비교하지만, 원본 글자를 읽는 방법과 파서가 같은 곳을 못 보면(그림 속 글자, 메일의 HTML 본문 등) 둘 다 틀려도 드러나지 않는다.
정답셋은 그런 곳을 찾는 세 번째 증인이다. 모두 합성 파일이고, 실제 고객 문서·추출 결과는 넣지 않는다.

## 들어 있는 것

| 파일 | 대상 | 사실 수 |
|---|---|---|
| `edge-cases.jsonl` | `samples/ocr-edge-cases/inputs`(검수 항목 `checks.csv`를 기계로 확인할 수 있게 옮김), `samples/ocr-check` | 123 |
| (자동 변환) | `samples/generated/ground_truth/gold/*.json`: 표 행·핵심 값·단위 붙은 숫자·문장·제목·캡션·발표자 메모를 읽을 때 사실로 바꾼다 | 약 3,700 |
| `B1/facts.jsonl` | ChatGPT 묶음 B1: DOCX·XLSX·PPTX·PDF·EML·HTML·CSV·TXT 12개(`B1/inputs`, 다시 만들기·검증 `B1/build.py`). 콘솔 정책에 맞춰 고친 사실은 `B1/README.md` | 140 |
| `GPT_EDGE_CASE_PROMPT.md` | ChatGPT로 새 엣지케이스 파일과 정답을 만들 때 붙여 넣는 지시문 | — |

새 묶음은 `samples/qc-gold/<묶음>/`에 `inputs/`·`facts.jsonl`·`README.md`·`build.py`로 둔다. 평가기는 하위 폴더의 `*.jsonl`을 모두 읽는다.

## 사실 형식(JSONL, 한 줄에 하나)

```json
{"id": "X02-03a", "file": "samples/ocr-edge-cases/inputs/02_교정대장_숨김과표시값.xlsx", "check": "cell", "sheet": "교정 대장", "cell": "B3", "text": "00047", "kind": "id", "severity": "high", "note": "앞자리 0 유지"}
```

| `check` | 맞는 조건 |
|---|---|
| `has` | 결과(범위 안)에 `text`가 낱말 경계로 있다(`적합`은 `부적합` 안에서 찾지 않는다, 한국어 조사는 붙어도 된다, 천 단위 쉼표·띄어쓰기·Markdown 표시는 무시) |
| `lacks` | 결과에 `text`가 없다(숨김·가림·삭제·초안 값) |
| `row` | `texts`가 한 표 행(칸 단위) 또는 한 줄에 이 순서로 있다 |
| `order` | `texts`가 결과에 이 순서로 나온다 |
| `count` | `text`가 정확히 `n`번 나온다(중복 추출) |
| `cell` | XLSX `sheet`의 `cell` 칸이 결과에서 `text`다(행 위치·숨긴 열 반영) |

평가할 때 마이크로 기호 `µ`와 그리스 문자 `μ`는 같은 표기로 센다. 파싱 설정의 같은 뜻 기호 통일이 마이크로 기호를 바꾸어도 정답과 대조할 수 있다. 밀리 `m`과는 구별한다.

범위: `page`(PDF 쪽·PPTX 슬라이드 번호, 숨긴 슬라이드도 번호를 차지), `sheet`. 결과에 위치가 있는데 그 쪽·시트가 없으면 빈 범위다. 표 행이면 `row`의 글마다 칸 전체가 같아야 한다. `human: true`는 원본 글자 층에 없는 사실(그림·스캔 속 글자)이다. 그 밖의 필드는 [ChatGPT 지시문](GPT_EDGE_CASE_PROMPT.md) §3.

정답은 **콘솔 정책** 기준이다: 발표자 메모는 결과에 남는다(`발표자 메모(슬라이드 N):`), 숨긴 슬라이드·시트·행·열과 `display:none`은 빠진다, 닫힌 `<details>` 본문은 남는다, 메일은 HTML에만 있는 글이 있으면 HTML 본문(아니면 텍스트 본문), 본문 그림 이름은 `## 본문 그림` 표에 나온다.

## 재기

```bash
backend/.venv/bin/python scripts/qc-eval/gold.py --cache /tmp/qc-gold.pickle --out /tmp/gold.json
```

- 정답 파일을 주지 않으면 이 폴더와 `samples/generated/ground_truth`를 읽는다. 임시 저장소에서 실제 서비스 경로로 파싱하고(`runtime/` 안 건드림, OCR 모델 없이), `--cache`가 있으면 파싱을 다시 하지 않는다. 대조 코드만 고쳤다면 그대로, 원본 읽기(`source_text.py`)를 고쳤다면 `--reread-source`.
- 결과 갈래: 맞음·조용(`ok`) · 맞음·짚음(`flagged_ok`, 오탐 후보) · 틀림·잡음(`caught`) · 틀림·놓침(`missed`) · 사람 확인으로 돌림(`human_routed`) · 사람 확인 안 됨(`human_missed`) · 정책으로 뺌(`policy`, 숨긴 시트 등).
- '틀림'으로 나온 사실은 정답부터 의심한다(띄어쓰기·파일에 없는 글). 정답이 맞으면 파서 개선 목록, 그중 '놓침'은 자동 대조 개선 목록이다.
