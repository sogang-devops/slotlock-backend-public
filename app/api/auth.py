from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user
from app.core.security import create_access_token, hash_password, verify_password
from app.database import get_db
from app.models.user import User
from app.config import get_settings
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.services.auth_sessions import consume_refresh_session, get_refresh_session, issue_refresh_session, revoke_refresh_session

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE_NAME = "refresh_token"
CSRF_COOKIE_NAME = "csrf_token"


def _set_auth_cookies(response: Response, refresh_token: str, csrf_token: str, expires_at) -> None:
    secure = get_settings().auth_cookie_secure
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        expires=expires_at,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/api/auth",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        expires=expires_at,
        httponly=False,
        secure=secure,
        samesite="lax",
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    secure = get_settings().auth_cookie_secure
    response.delete_cookie(REFRESH_COOKIE_NAME, path="/api/auth", secure=secure, samesite="lax")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/", secure=secure, samesite="lax")


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    summary="회원가입",
)
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == body.email.lower()).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    user = User(
        email=body.email.lower(),
        hashed_password=hash_password(body.password),
        full_name=body.full_name,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="로그인",
    description="로그인 ID와 비밀번호를 확인한 뒤 access token을 반환하고 refresh token 쿠키를 발급합니다.",
)
def login(body: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == body.login_id.lower()).first()
    if not user or not verify_password(body.password, user.hashed_password) or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="이메일 또는 비밀번호가 올바르지 않습니다.")
    refresh_token, csrf_token, expires_at = issue_refresh_session(user.id)
    _set_auth_cookies(response, refresh_token, csrf_token, expires_at)
    return TokenResponse(access_token=create_access_token(str(user.id), extra={"email": user.email}))


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Access token 재발급",
    description="refresh token 쿠키와 X-CSRF-Token 헤더를 검증한 뒤 refresh token을 회전합니다.",
)
def refresh(
    request: Request,
    response: Response,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    db: Session = Depends(get_db),
):
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not refresh_token or not csrf_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="세션 정보가 없습니다.")
    user_id = consume_refresh_session(refresh_token, csrf_token)
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="사용자 계정을 확인할 수 없습니다.")
    next_refresh_token, next_csrf_token, expires_at = issue_refresh_session(user.id)
    _set_auth_cookies(response, next_refresh_token, next_csrf_token, expires_at)
    return TokenResponse(access_token=create_access_token(str(user.id), extra={"email": user.email}))


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="로그아웃",
    description="X-CSRF-Token 헤더를 검증하고 Redis refresh 세션과 브라우저 쿠키를 제거합니다.",
)
def logout(
    request: Request,
    response: Response,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if refresh_token and csrf_token:
        get_refresh_session(refresh_token, csrf_token)
        revoke_refresh_session(refresh_token)
    _clear_auth_cookies(response)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
