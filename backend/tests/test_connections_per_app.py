"""모델 연결 설정은 앱(runtime)마다 따로다. 한 프로세스에 앱이 둘이어도 요청과 파싱 작업은 제 runtime에 저장한 연결만 쓰고,
한 앱을 닫아도 다른 앱은 제 연결을 계속 쓴다. 합성 연결만 쓰고 호출하지 않는다."""
import threading

from fastapi.testclient import TestClient

from app import consumer
from app.adapters.ocr import ModelOcr
from app.config import Settings
from main import create_app


def _app(tmp_path, name: str):
    settings = Settings(runtime_dir=tmp_path / name)
    app = create_app(settings)
    store = app.state.connection_store
    store.save("ocr", {"label": f"OCR {name}", "base_url": f"http://127.0.0.1:9/{name}", "model_id": f"ocr-{name}", "kind": "document"})
    store.save("embed", {"label": f"임베딩 {name}", "base_url": f"http://127.0.0.1:9/embed-{name}", "models": [f"embed-{name}"]})
    return app, settings


def _seen(client) -> tuple[str, str]:
    ocr = client.get("/api/live/parsers").json()["ocr_model"]["model_id"]
    embed = client.get("/api/retrieval/config").json()["connections"][0]["models"]
    return ocr, embed[0]


def test_two_apps_in_one_process_keep_their_own_connections(tmp_path, monkeypatch):
    for key in ("OCR_MODEL", "OCR_BASE_URL", "EMBED_MODELS", "EMBED_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    app_a, settings_a = _app(tmp_path, "a")
    app_b, settings_b = _app(tmp_path, "b")
    with TestClient(app_a) as a:
        with TestClient(app_b) as b:
            seen: dict[str, list] = {"a": [], "b": []}
            barrier = threading.Barrier(4)

            def ask(name: str, client) -> None:
                barrier.wait(10)
                for _ in range(5):
                    seen[name].append(_seen(client))

            threads = [threading.Thread(target=ask, args=args) for args in (("a", a), ("b", b), ("a", a), ("b", b))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
            assert set(seen["a"]) == {("ocr-a", "embed-a")} and len(seen["a"]) == 10
            assert set(seen["b"]) == {("ocr-b", "embed-b")} and len(seen["b"]) == 10
            # 파싱 작업이 여는 OCR 세션과 소비자 계약의 조건 지문도 그 앱의 연결
            assert ModelOcr(settings_a).conn.model_id == "ocr-a" and ModelOcr(settings_b).conn.model_id == "ocr-b"
            assert consumer.recipe(settings_a, "그림.png")["inputs"]["ocr"]["model"] == "ocr-a"
        # B를 닫은 뒤에도 A는 제 연결
        assert _seen(a) == ("ocr-a", "embed-a") and ModelOcr(settings_a).conn.model_id == "ocr-a"
