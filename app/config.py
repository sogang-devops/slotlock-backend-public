"""환경 변수에서 애플리케이션 설정을 불러온다."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        extra="ignore",
    )

    app_name: str = "SlotLock"
    debug: bool = False
    secret_key: str
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 14
    auth_cookie_secure: bool = False
    allow_in_memory_sessions: bool = False
    seed_demo_accounts: bool = False
    seed_admin_email: str | None = None
    seed_admin_password: str | None = None
    seed_student_email: str | None = None
    seed_student_password: str | None = None

    database_url: str
    redis_url: str = "redis://localhost:6379/0"
    redis_enabled: bool = True

    # DB 연결 풀 (api 프로세스 1개당). 워커를 늘리면 연결 수가 곱해지므로 Postgres max_connections 이내로 맞춘다.
    db_pool_size: int = 10
    db_max_overflow: int = 20
    # 풀이 가득 찼을 때 연결을 기다리는 시간(초). 길게 기다리다 504 가 나는 것보다 빨리 503 으로 거절하는 편이 낫다.
    db_pool_timeout: int = 5

    # GET /spaces 의 정적 공간 목록 캐시 TTL(초). 0 이하면 캐시하지 않는다.
    spaces_cache_ttl_seconds: int = 30

    # 운영 규칙
    slot_minutes: int = 30
    checkin_grace_minutes: int = 15

    # Web Push (예약 종료 전 알림). 키가 비어 있으면 알림 기능은 꺼진 상태로 동작한다.
    # 키 생성: python scripts/gen_vapid_keys.py
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = "mailto:slotlock@example.com"
    # 종료 몇 분 전에 알릴지 (쉼표 구분)
    end_reminder_minutes: str = "30,10"

    # Cross-origin clients must be explicitly allowed by CORS_ORIGINS.
    cors_origins: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
