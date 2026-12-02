"""Web Push 구독 관리와 '퇴실 N분 전' 알림 발송."""
import json
import logging
import math
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.push import PushSubscription, ReservationReminder
from app.models.reservation import Reservation, ReservationStatus

logger = logging.getLogger("slotlock.push")
KST = ZoneInfo("Asia/Seoul")

# 발송 함수: (구독, payload dict) -> HTTP 상태코드. 테스트에서는 가짜 함수로 바꿔 끼운다.
Sender = Callable[[PushSubscription, dict], int]


class PushDisabled(RuntimeError):
    """VAPID 키가 설정되지 않아 알림을 보낼 수 없음."""


def push_enabled() -> bool:
    s = get_settings()
    return bool(s.vapid_public_key and s.vapid_private_key)


def reminder_minutes() -> list[int]:
    raw = get_settings().end_reminder_minutes
    mins = sorted({int(x) for x in raw.split(",") if x.strip()}, reverse=True)
    return [m for m in mins if m > 0]


def webpush_sender(sub: PushSubscription, payload: dict) -> int:
    """pywebpush로 실제 발송. 성공하면 201, 구독이 만료되면 404/410을 돌려준다."""
    from pywebpush import WebPushException, webpush

    s = get_settings()
    if not push_enabled():
        raise PushDisabled("VAPID keys are not configured")
    try:
        resp = webpush(
            subscription_info={"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=s.vapid_private_key,
            vapid_claims={"sub": s.vapid_subject},
            ttl=600,
        )
        return resp.status_code
    except WebPushException as e:
        code = e.response.status_code if e.response is not None else 0
        logger.warning("web push failed (status=%s): %s", code, e)
        return code


def save_subscription(db: Session, user_id: int, endpoint: str, p256dh: str, auth: str) -> PushSubscription:
    sub = db.query(PushSubscription).filter(PushSubscription.endpoint == endpoint).one_or_none()
    if sub is None:
        sub = PushSubscription(user_id=user_id, endpoint=endpoint, p256dh=p256dh, auth=auth)
        db.add(sub)
    else:
        # 같은 브라우저에서 다른 계정으로 로그인했다면 마지막 계정으로 옮긴다.
        sub.user_id, sub.p256dh, sub.auth = user_id, p256dh, auth
    db.commit()
    db.refresh(sub)
    return sub


def delete_subscription(db: Session, user_id: int, endpoint: str) -> bool:
    n = (
        db.query(PushSubscription)
        .filter(PushSubscription.endpoint == endpoint, PushSubscription.user_id == user_id)
        .delete()
    )
    db.commit()
    return bool(n)


def send_to_user(db: Session, user_id: int, payload: dict, sender: Sender = webpush_sender) -> int:
    """사용자의 모든 브라우저로 발송하고, 만료된 구독은 지운다. 성공 건수를 돌려준다."""
    ok = 0
    for sub in db.query(PushSubscription).filter(PushSubscription.user_id == user_id).all():
        code = sender(sub, payload)
        if 200 <= code < 300:
            ok += 1
        elif code in (404, 410):
            db.delete(sub)
    db.commit()
    return ok


def _due_minutes(end_at: datetime, now: datetime, minutes: list[int]) -> list[int]:
    """종료 시각 기준으로 이미 지난 알림 시점들 (예: 남은 시간 8분이면 [30, 10])."""
    if now >= end_at:
        return []
    return [m for m in minutes if end_at - timedelta(minutes=m) <= now]


def build_payload(r: Reservation, minutes_before: int, now: datetime | None = None) -> dict:
    # 제목에는 실제 남은 시간을 쓴다. 정시에 돌면 30·10분, 늦게 돌았거나
    # 종료 18분 전에 만든 예약이면 '18분 전'처럼 실제 값이 나간다.
    remaining = minutes_before
    if now is not None:
        remaining = min(minutes_before, max(1, math.ceil((r.end_at - now).total_seconds() / 60)))
    end_local = r.end_at.astimezone(KST).strftime("%H:%M")
    place = (
        f"{r.space.building_name} {r.space.location_detail} {r.space.space_label}"
        if getattr(r, "space", None)
        else f"공간 {r.space_id}"
    )
    return {
        "title": f"퇴실 {remaining}분 전입니다",
        "body": f"{place} 예약이 {end_local}에 끝나요. 이용 후 퇴실해 주세요.",
        "url": "/mine",
        "tag": f"reservation-{r.id}-end",
    }


def send_end_reminders(db: Session, now: datetime | None = None, sender: Sender = webpush_sender) -> int:
    """종료가 가까운 예약에 '퇴실 N분 전' 알림을 보낸다. 발송한 예약 수를 돌려준다.

    - 대상: 확정·입장 상태의 일반 예약 (관리자 차단 제외)
    - 같은 예약·같은 시점 알림은 한 번만 (reservation_reminders에 기록)
    - 워커가 멈췄다가 늦게 돌면 지난 시점들 중 가장 가까운 것 하나만 보낸다
      (예: 남은 시간 8분이면 '30분 전'은 건너뛰고 '10분 전'만)
    """
    if not push_enabled() and sender is webpush_sender:
        return 0
    minutes = reminder_minutes()
    if not minutes:
        return 0
    now = now or datetime.now(timezone.utc)
    horizon = now + timedelta(minutes=max(minutes))
    rows = (
        db.query(Reservation)
        .options(joinedload(Reservation.space))
        .filter(
            Reservation.status.in_(ReservationStatus.ACTIVE),
            Reservation.is_admin_block.is_(False),
            Reservation.end_at > now,
            Reservation.end_at <= horizon,
        )
        .all()
    )
    sent = 0
    for r in rows:
        due = _due_minutes(r.end_at, now, minutes)
        if not due:
            continue
        already = {
            m
            for (m,) in db.query(ReservationReminder.minutes_before).filter(
                ReservationReminder.reservation_id == r.id
            )
        }
        target = min(due)
        if target in already:
            continue
        # 지난 시점은 모두 '보냄'으로 기록해 다음 주기에 다시 보내지 않는다.
        for m in due:
            if m not in already:
                db.add(ReservationReminder(reservation_id=r.id, minutes_before=m))
        db.commit()
        n = send_to_user(db, r.user_id, build_payload(r, target, now), sender)
        logger.info("end reminder: reservation=%s minutes=%s delivered=%s", r.id, target, n)
        sent += 1
    return sent
