"""게이트웨이가 어떤 요청에 502 등으로 실패하는지 가려내는 점검(직접 실행할 때만 호출한다).

같은 모델에 요청 5가지를 차례로 보내 상태 코드를 비교한다: 텍스트만 / 추론 끄기 항목 / 이미지 / 이미지 + 추론 끄기 / 이미지 + temperature·max_tokens.
환경변수: AR_URL(Base URL, /v1까지), AR_KEY(API 키, 비워도 됨), AR_MODEL(기본 auto-router).
키는 출력에서 ***로 가린다. 실행 예: backend/.venv/bin/python scripts/diagnostics/probe_gateway.py
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.ocr_model import TEST_PNG  # noqa: E402

base = os.environ.get("AR_URL", "").strip().rstrip("/")
key = os.environ.get("AR_KEY", "").strip()
model = os.environ.get("AR_MODEL", "auto-router").strip()
if not base:
    sys.exit("AR_URL(Base URL)을 환경변수로 지정하세요. 예: https://게이트웨이/v1")

print("프록시 환경:", urllib.request.getproxies() or "없음")
image = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + TEST_PNG}}]
ocr = [{"type": "text", "text": "OCR:"}] + image
opts = {"chat_template_kwargs": {"enable_thinking": False}, "reasoning": {"effort": "none"}, "reasoning_effort": "none"}
cases = {
    "A 텍스트만": {"messages": [{"role": "user", "content": "hi"}]},
    "B 텍스트 + 추론 끄기 항목": {"messages": [{"role": "user", "content": "hi"}], **opts},
    "C 이미지만": {"messages": [{"role": "user", "content": ocr}]},
    "D 이미지 + 추론 끄기 항목": {"messages": [{"role": "user", "content": ocr}], **opts},
    "E 이미지 + temperature 0 + max_tokens": {"temperature": 0, "max_tokens": 256, "messages": [{"role": "user", "content": ocr}]},
}


def show(text: str) -> str:
    text = " ".join(text.split())[:300]
    return text.replace(key, "***") if key else text


for name, extra in cases.items():
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(base + "/chat/completions", method="POST", headers=headers,
                                 data=json.dumps({"model": model, **extra}).encode("utf-8"))
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            status, reply_headers, body = response.status, response.headers, response.read(600).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status, reply_headers, body = exc.code, exc.headers, exc.read(600).decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 — 연결 자체가 안 되는 경우도 한 줄로 보인다
        print(f"{name}: 연결 실패 {type(exc).__name__}: {show(str(exc))}")
        continue
    print(f"{name}: HTTP {status} | Server={reply_headers.get('Server')} Via={reply_headers.get('Via')}\n   {show(body)}")
