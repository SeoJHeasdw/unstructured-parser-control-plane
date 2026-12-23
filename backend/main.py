"""Local API; also serves the built frontend so the target PC needs Python only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import replace
import hashlib
import http.client
import os
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.config import Settings
from app import llm, original_view
from app.agent.runner import BatchRunner
from app.code_version import code_version
from app.connection_checks import CheckStore
from app.connection_store import ConnectionStore
from app.middleware import OriginGuard, RuntimeHeader
from app.routers.agent import router as agent_router
from app.routers.folder_import import router as folder_import_router
from app.routers.lineage import router as lineage_router
from app.routers.live import router as live_router, summary_router as live_summary_router
from app.routers.models import router as models_router
from app.routers.retrieval import MAX_PARALLEL_STRATEGIES, router as retrieval_router
from app.routers.reviews import router as reviews_router
from app.routers.search import router as search_router
from app.routers.sources import router as sources_router
from app.routers.standards import mount_practice, router as standards_router
from app.routers.vectordb import router as vectordb_router
from app.service import DocumentService
from app.source_service import SourceService
from app.standards import registration_metrics, registration_stream
from app.standards.recommendation_runner import Runner
from app.standards import assist as standards_assist
from app.standards.store import StandardsStore


class BuiltAssets(StaticFiles):
    """빌드한 화면 파일. 이름에 내용 지문이 들어 있어 내용이 바뀌면 주소도 바뀐다."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    service = DocumentService(settings)
    sources = SourceService(service)
    store = ConnectionStore(settings.runtime_dir)
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        service.start()
        app.state.documents = service
        sources.start()
        app.state.sources = sources
        runner = BatchRunner(service, sources) if settings.batch_runner else None
        if runner:
            runner.start()
        bulk = None
        # 종료 때 실행 중인 벤치마크를 기다리면 다른 작업의 정리가 그 뒤로 밀린다. 정리를 먼저 하고 풀은 기다리지 않는다.
        pool = ThreadPoolExecutor(max_workers=MAX_PARALLEL_STRATEGIES, thread_name_prefix="chunk-bench")
        app.state.chunk_pool = pool
        try:
            if os.environ.get("DOCOPS_STANDARDS_RUNNER") != "0":
                bulk = Runner(app.state.standards, current_revision, standards_chat)
                bulk.start()
            app.state.recommendation_runner = bulk
            yield
        finally:
            if bulk:
                bulk.stop()
            if runner:
                runner.stop()
            sources.stop()
            service.stop()
            pool.shutdown(wait=False, cancel_futures=True)
    app = FastAPI(title="Unstructured Data Console Local API", version="0.4.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.connection_store = store
    app.state.connection_checks = CheckStore(settings.runtime_dir)
    app.state.standards = StandardsStore(settings.runtime_dir, settings.standards_files)

    def configured():
        return [c for c in store.chat_connections(settings.models) if c.configured]

    def standards_connection(key="", effort=""):
        conn = next((c for c in configured() if not key or c.key == key), None)
        return replace(conn, reasoning=effort) if conn and effort else conn

    def connection_digest(conn):
        if conn:
            fields = [conn.key, conn.base_url, conn.model_id]
            if conn.reasoning != "auto":
                fields.append(conn.reasoning)
            return hashlib.sha256("\0".join(fields).encode()).hexdigest()
        return None

    def revision(conn, key, effort):
        digest = connection_digest(conn)
        return f"{key}:{effort}:{digest}" if digest and (key or effort) else digest

    def standards_model_revision(key="", effort=""):
        return revision(standards_connection(key, effort), key, effort)

    def options(model):
        return model.split(":", 2)[:2] if model and model.count(":") == 2 else ("", "")

    def current_revision(model=None):
        key, effort = options(model)
        if key or effort:
            return app.state.standards_model_revision(key, effort)
        return app.state.standards_model_revision()

    def standards_chat(model=None, before_send=None, observe=None):
        key, effort = options(model)
        conn = standards_connection(key, effort)
        if not conn or (model is not None and revision(conn, key, effort) != model):
            return None

        def chat(prompt, data, *, temperature=0, max_tokens=None):
            try:
                return llm.answer(conn, prompt, data, max_tokens=max_tokens or (llm.LONG_ANSWER if conn.reasoning in ("low", "medium", "high") else 1536),
                                  preview=registration_stream.preview_callback(),
                                  temperature=temperature, require_complete=True, before_send=before_send,
                                  observe=observe or registration_metrics.attempt_observer())
            except llm.ThinkingOnly as exc:
                raise standards_assist.ThinkingOnly(exc.max_tokens, exc.cut) from exc
            except llm.OutputLimit as exc:
                raise standards_assist.OutputLimit() from exc
            except llm.IncompleteReply as exc:
                raise standards_assist.IncompleteReply() from exc
            except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError) as exc:
                raise standards_assist.ModelFailure(f"{conn.label}({conn.model_id}) · {llm.chat_failure(conn, exc)}") from exc
        return chat

    app.state.registration_streams = registration_stream.Streams()
    app.state.standards_connections = lambda: [
        dict(key=c.key, label=c.label, model_id=c.model_id, reasoning=c.reasoning) for c in configured()]
    app.state.standards_chat = standards_chat
    app.state.standards_model_revision = standards_model_revision
    app.state.standards_viewer = original_view
    app.add_middleware(OriginGuard)
    app.add_middleware(RuntimeHeader, runtime_id=settings.runtime_id)
    app.include_router(live_summary_router)
    app.include_router(live_router)
    app.include_router(reviews_router)
    app.include_router(folder_import_router)
    app.include_router(sources_router)
    app.include_router(models_router)
    app.include_router(lineage_router)
    app.include_router(retrieval_router)
    app.include_router(search_router)
    app.include_router(vectordb_router)
    app.include_router(agent_router)
    app.include_router(standards_router, prefix="/api/standards")
    mount_practice(app, settings.runtime_dir, original_view)

    code = code_version()

    @app.get("/api/health")
    def health():
        return {"status": "ok", "mode": "local", "live_processing": "available", "code": code}

    if settings.static_dir:
        index = settings.static_dir / "index.html"
        app.mount("/assets", BuiltAssets(directory=settings.static_dir / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        def home(practice: str = ""):
            page = settings.static_dir / "standards.html" if practice == "1" else index
            return FileResponse(page, headers={"Cache-Control": "no-cache"})
    return app

app = create_app()
