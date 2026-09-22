"""Redis 기반 refresh 세션을 관리한다."""
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status

from app.config import get_settings
from app.services.cache import get_redis

SESSION_KEY_PREFIX = "auth:refresh:"
_memory_sessions: dict[str, str] = {}


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _session_key(refresh_token: str) -> str:
    return f"{SESSION_KEY_PREFIX}{_hash(refresh_token)}"


def _get_store():
    redis_client = get_redis()
    if redis_client is not None:
        return redis_client
    if get_settings().allow_in_memory_sessions:
        return None
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="로그인 세션 서비스를 사용할 수 없습니다.",
    )


def issue_refresh_session(user_id: int) -> tuple[str, str, datetime]:
    settings = get_settings()
    refresh_token = secrets.token_urlsafe(48)
    csrf_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)
    payload = json.dumps(
        {
            "user_id": user_id,
            "csrf_hash": _hash(csrf_token),
            "expires_at": expires_at.isoformat(),
        }
    )
    ttl_seconds = int(timedelta(days=settings.refresh_token_expire_days).total_seconds())
    store = _get_store()
    if store is None:
        _memory_sessions[_session_key(refresh_token)] = payload
    else:
        store.setex(_session_key(refresh_token), ttl_seconds, payload)
    return refresh_token, csrf_token, expires_at


def get_refresh_session(refresh_token: str, csrf_token: str) -> int:
    store = _get_store()
    key = _session_key(refresh_token)
    raw = _memory_sessions.get(key) if store is None else store.get(key)
    if not raw:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="세션이 만료되었거나 유효하지 않습니다.")
    payload = json.loads(raw)
    if not hmac.compare_digest(payload["csrf_hash"], _hash(csrf_token)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF 검증에 실패했습니다.")
    return int(payload["user_id"])


def consume_refresh_session(refresh_token: str, csrf_token: str) -> int:
    user_id = get_refresh_session(refresh_token, csrf_token)
    store = _get_store()
    key = _session_key(refresh_token)
    if store is None:
        consumed = _memory_sessions.pop(key, None)
    else:
        consumed = store.getdel(key)
    if not consumed:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="세션이 만료되었거나 유효하지 않습니다.")
    return user_id


def revoke_refresh_session(refresh_token: str) -> None:
    store = _get_store()
    key = _session_key(refresh_token)
    if store is None:
        _memory_sessions.pop(key, None)
    else:
        store.delete(key)
