from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.deps import get_current_user
from app.database import get_db
from app.models.push import PushSubscription
from app.models.user import User
from app.schemas.push import PushConfigOut, PushSubscriptionIn, PushUnsubscribeIn
from app.services import push as svc

router = APIRouter(prefix="/push", tags=["push"])


@router.get("/config", response_model=PushConfigOut)
def config():
    """프론트가 구독할 때 쓰는 VAPID 공개키. 키가 없으면 enabled=false."""
    return PushConfigOut(
        enabled=svc.push_enabled(),
        public_key=get_settings().vapid_public_key,
        reminder_minutes=svc.reminder_minutes(),
    )


@router.post("/subscribe", status_code=201)
def subscribe(body: PushSubscriptionIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    svc.save_subscription(db, user.id, body.endpoint, body.keys.p256dh, body.keys.auth)
    return {"subscribed": True}


@router.post("/unsubscribe")
def unsubscribe(body: PushUnsubscribeIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"deleted": svc.delete_subscription(db, user.id, body.endpoint)}


@router.get("/status")
def status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    n = db.query(PushSubscription).filter(PushSubscription.user_id == user.id).count()
    return {"subscriptions": n}


@router.post("/test")
def test(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """내 브라우저로 시험 알림을 보낸다 (설정 확인용)."""
    if not svc.push_enabled():
        raise HTTPException(status_code=503, detail="알림 서버 키가 설정되지 않았습니다.")
    n = svc.send_to_user(
        db,
        user.id,
        {"title": "SlotLock 알림 테스트", "body": "퇴실 알림이 이렇게 표시돼요.", "url": "/mine", "tag": "test"},
    )
    if n == 0:
        raise HTTPException(status_code=404, detail="이 계정에 등록된 알림 구독이 없습니다.")
    return {"delivered": n}
