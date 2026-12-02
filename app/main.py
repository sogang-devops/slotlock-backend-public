"""SlotLock FastAPI application entrypoint."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from app.api import admin, auth, push, reservations, spaces
from app.config import get_settings
from app.database import SessionLocal
from app.scripts.seed import seed_if_empty
from prometheus_fastapi_instrumentator import Instrumentator  # ← 추가


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("slotlock")


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    db = SessionLocal()
    try:
        seed_if_empty(db)
    finally:
        db.close()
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
        allow_origins=origins or ["*"],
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

