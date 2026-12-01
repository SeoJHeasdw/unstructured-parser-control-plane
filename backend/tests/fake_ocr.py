"""OpenAI 호환 비전 API 흉내(테스트용 OCR 모델). 받은 그림과 지시문을 기록하고 정해 둔 글을 돌려준다."""
import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOcr:
    def __init__(self, reply):
        """reply(prompt, png_bytes) -> str(답) 또는 (HTTP 상태, 응답 JSON)"""
        self.reply = reply
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if not self.path.rstrip("/").endswith("/models"):
                    self.send_error(404)
                    return
                fake.requests.append({"model": None, "prompt": "GET /models", "auth": self.headers.get("Authorization")})
                payload = json.dumps({"data": [{"id": "fake-ocr"}, {"id": "PaddleOCR-VL-1.6"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                content = body["messages"][0]["content"]
                prompt = next(part["text"] for part in content if part["type"] == "text")
                url = next(part["image_url"]["url"] for part in content if part["type"] == "image_url")
                png = base64.b64decode(url.split(",", 1)[1])
                fake.requests.append({"model": body["model"], "prompt": prompt, "auth": self.headers.get("Authorization"), "body": body})
                reply = fake.reply(prompt, png)
                status, answer = reply if isinstance(reply, tuple) else (200, {"choices": [{"message": {"content": reply}}]})
                payload = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def env(self, monkeypatch, mode="page", kind="document"):
        monkeypatch.setenv("OCR_BASE_URL", self.url)
        monkeypatch.setenv("OCR_MODEL", "fake-ocr")
        monkeypatch.setenv("OCR_MODE", mode)
        monkeypatch.setenv("OCR_KIND", kind)

    def close(self):
        self.server.shutdown()


def brightness(png: bytes) -> int:
    from PIL import Image
    return Image.open(io.BytesIO(png)).convert("L").getpixel((0, 0))


def answer(content, finish: str = "stop", model: str = "") -> tuple[int, dict]:
    return 200, {"model": model, "choices": [{"finish_reason": finish, "message": {"content": content}}]}
