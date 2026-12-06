"""SlotLock FastAPI application entrypoint."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from app.api import admin, auth, push, reservations, spaces
from app.config import get_settings
from app.database import SessionLocal, engine
from app.scripts.seed import seed_if_empty
from prometheus_fastapi_instrumentator import Instrumentator  # ← 추가


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("slotlock")

# uvicorn --workers 로 여러 프로세스가 동시에 뜨면 시드가 겹쳐 실행돼 빈 DB 에서 PK 충돌로 워커가 기동에 실패한다.
SEED_LOCK_KEY = 40220001


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    # 시드는 여러 번 commit 하므로 세션과 별도 연결에서 세션 수준 잠금을 잡아 한 워커씩 실행한다.
    with engine.connect() as lock_conn:
        lock_conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": SEED_LOCK_KEY})
        try:
            db = SessionLocal()
            try:
                seed_if_empty(db)
            finally:
                db.close()
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SEED_LOCK_KEY})
    logger.info("SlotLock ready (debug=%s)", settings.debug)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Study-room reservation MVP – no double-booking under concurrency (EXCLUDE USING gist).",
        lifespan=lifespan,
    )
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    @app.exception_handler(PoolTimeoutError)
    async def pool_timeout_handler(_: Request, exc: PoolTimeoutError):
        # DB 연결 풀이 가득 차 설정 시간 안에 연결을 못 얻은 경우: 500 대신 503 으로 빠르게 거절해 클라이언트가 재시도하게 한다.
        logger.warning("DB 연결 풀 대기 시간 초과: %s", exc)
        return JSONResponse(
            status_code=503,
            content={"detail": "서버가 일시적으로 혼잡합니다. 잠시 후 다시 시도해 주세요."},
            headers={"Retry-After": "2"},
        )

    app.include_router(auth.router, prefix="/api")
    app.include_router(spaces.router, prefix="/api")
    app.include_router(reservations.router, prefix="/api")
    app.include_router(admin.router, prefix="/api")
    app.include_router(push.router, prefix="/api")

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok", "service": "slotlock"}

    return app


app = create_app()
Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

