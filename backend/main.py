"""Local API; also serves the built frontend so the target PC needs Python only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import hashlib
import os
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.config import Settings
from app import llm, original_view
from app.agent.runner import BatchRunner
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
from app.routers.standards import mount_practice, router as standards_router
from app.routers.vectordb import router as vectordb_router
from app.service import DocumentService
from app.standards import registration_metrics
from app.standards.recommendation_runner import Runner
from app.standards.assist import ThinkingOnly as StandardsCutOff
from app.standards.store import StandardsStore


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    service = DocumentService(settings)
    store = ConnectionStore(settings.runtime_dir)
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        service.start()
        app.state.documents = service
        runner = BatchRunner(service) if settings.batch_runner else None
        if runner:
            runner.start()
        bulk = None
        try:
            if os.environ.get("DOCOPS_STANDARDS_RUNNER") != "0":
                bulk = Runner(app.state.standards, lambda: app.state.standards_model_revision(), bulk_chat)
                bulk.start()
            app.state.recommendation_runner = bulk
            with ThreadPoolExecutor(max_workers=MAX_PARALLEL_STRATEGIES, thread_name_prefix="chunk-bench") as pool:
                app.state.chunk_pool = pool
                yield
        finally:
            if bulk:
                bulk.stop()
            if runner:
                runner.stop()
            service.stop()
    app = FastAPI(title="Unstructured Data Console Local API", version="0.4.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.connection_store = store
    app.state.standards = StandardsStore(settings.runtime_dir, settings.standards_files)

    def standards_connection():
        return next((c for c in store.chat_connections(settings.models) if c.configured), None)

    def connection_digest(conn):
        if conn:
            return hashlib.sha256("\0".join((conn.key, conn.base_url, conn.model_id)).encode()).hexdigest()
        return None

    def standards_model_revision():
        return connection_digest(standards_connection())

    def bulk_chat(model, before_send, observe):
        conn = standards_connection()
        if not conn or connection_digest(conn) != model:
            return None

        def chat(prompt, data, *, temperature=0):
            return llm.answer(conn, prompt, data, max_tokens=1536, temperature=temperature,
                              before_send=before_send, observe=observe)
        return chat

    def standards_chat():
        conn = standards_connection()
        if not conn:
            return None

        def chat(prompt, data, *, temperature=0):
            try:
                return llm.answer(conn, prompt, data, max_tokens=1536, temperature=temperature,
                                  observe=registration_metrics.attempt_observer())
            except llm.ThinkingOnly as exc:
                raise StandardsCutOff() from exc
        return chat

    app.state.standards_chat = standards_chat
    app.state.standards_model_revision = standards_model_revision
    app.state.standards_viewer = original_view
    app.add_middleware(OriginGuard)
    app.add_middleware(RuntimeHeader, runtime_id=settings.runtime_id)
    app.include_router(live_summary_router)
    app.include_router(live_router)
    app.include_router(reviews_router)
    app.include_router(folder_import_router)
    app.include_router(models_router)
    app.include_router(lineage_router)
    app.include_router(retrieval_router)
    app.include_router(search_router)
    app.include_router(vectordb_router)
    app.include_router(agent_router)
    app.include_router(standards_router, prefix="/api/standards")
    mount_practice(app, settings.runtime_dir, original_view)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "mode": "local", "live_processing": "available"}

    if settings.static_dir:
        index = settings.static_dir / "index.html"
        app.mount("/assets", StaticFiles(directory=settings.static_dir / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        def home(practice: str = ""):
            page = settings.static_dir / "standards.html" if practice == "1" else index
            return FileResponse(page, headers={"Cache-Control": "no-cache"})
    return app

app = create_app()
