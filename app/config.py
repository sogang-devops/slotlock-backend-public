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
    access_token_expire_minutes: int = 60 * 24  # 24시간

    database_url: str
    redis_url: str = "redis://localhost:6379/0"
    redis_enabled: bool = True

    # 운영 규칙
    slot_minutes: int = 30
    checkin_grace_minutes: int = 15

    cors_origins: str = "http://localhost:5173,http://localhost:3000,http://web:80"


@lru_cache
def get_settings() -> Settings:
    return Settings()
