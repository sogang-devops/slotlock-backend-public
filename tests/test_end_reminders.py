"""예약 종료 N분 전(30·10분) Web Push 알림 테스트. 실제 발송 대신 가짜 sender를 쓴다."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.push import PushSubscription, ReservationReminder
from app.models.reservation import Reservation, ReservationStatus
from app.models.user import User
from app.services.push import send_end_reminders
from tests.conftest import TestingSessionLocal, auth_header

END = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)  # KST 15:00


class FakeSender:
    def __init__(self, code: int = 201):
        self.code = code
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, sub, payload):
        self.calls.append((sub.endpoint, payload))
        return self.code


@pytest.fixture
def rdb(client):
    # 테스트가 끝나면 세션을 닫아 다음 테스트의 TRUNCATE가 잠금에 걸리지 않게 한다.
    session = TestingSessionLocal()
    yield session
    session.rollback()
    session.close()


def _setup(client, rdb, *, status=ReservationStatus.CHECKED_IN, admin_block=False, endpoint="https://push.example/abc"):
    user = rdb.scalar(select(User).where(User.email == "u1@example.org"))
    r = Reservation(
        user_id=user.id,
        space_id=client.space_id,
        start_at=END - timedelta(hours=1),
        end_at=END,
        status=status,
        is_admin_block=admin_block,
    )
    rdb.add(r)
    rdb.add(PushSubscription(user_id=user.id, endpoint=endpoint, p256dh="p", auth="a"))
    rdb.commit()
    return r


def _sent_minutes(rdb, r):
    return sorted(m for (m,) in rdb.execute(select(ReservationReminder.minutes_before).where(ReservationReminder.reservation_id == r.id)))


def test_no_reminder_before_30_minutes(client, rdb):
    r = _setup(client, rdb)
    fake = FakeSender()
    assert send_end_reminders(rdb, now=END - timedelta(minutes=40), sender=fake) == 0
    assert fake.calls == []


def test_30_then_10_minute_reminders_sent_once_each(client, rdb):
    r = _setup(client, rdb)
    fake = FakeSender()

    assert send_end_reminders(rdb, now=END - timedelta(minutes=30), sender=fake) == 1
    assert fake.calls[-1][1]["title"] == "퇴실 30분 전입니다"
    assert "15:00" in fake.calls[-1][1]["body"]  # KST 종료 시각

    # 다음 주기: 같은 알림을 다시 보내지 않는다
    assert send_end_reminders(rdb, now=END - timedelta(minutes=28), sender=fake) == 0

    assert send_end_reminders(rdb, now=END - timedelta(minutes=10), sender=fake) == 1
    assert fake.calls[-1][1]["title"] == "퇴실 10분 전입니다"
    assert len(fake.calls) == 2
    assert _sent_minutes(rdb, r) == [10, 30]


def test_late_worker_sends_only_nearest_reminder(client, rdb):
    """워커가 멈췄다가 종료 8분 전에 처음 돌면 '30분 전'은 건너뛰고 '10분 전'만 보낸다."""
    r = _setup(client, rdb)
    fake = FakeSender()
    assert send_end_reminders(rdb, now=END - timedelta(minutes=8), sender=fake) == 1
    assert [c[1]["title"] for c in fake.calls] == ["퇴실 8분 전입니다"]  # 실제 남은 시간
    assert _sent_minutes(rdb, r) == [10, 30]
    assert send_end_reminders(rdb, now=END - timedelta(minutes=5), sender=fake) == 0


def test_confirmed_reservation_also_gets_reminder(client, rdb):
    r = _setup(client, rdb, status=ReservationStatus.CONFIRMED)
    fake = FakeSender()
    assert send_end_reminders(rdb, now=END - timedelta(minutes=10), sender=fake) == 1


def test_cancelled_finished_and_admin_blocks_are_skipped(client, rdb):
    fake = FakeSender()
    _ = _setup(client, rdb, status=ReservationStatus.CANCELLED, endpoint="https://push.example/1")
    assert send_end_reminders(rdb, now=END - timedelta(minutes=10), sender=fake) == 0
    _ = _setup(client, rdb, status=ReservationStatus.COMPLETED, endpoint="https://push.example/2")
    assert send_end_reminders(rdb, now=END - timedelta(minutes=10), sender=fake) == 0
    assert send_end_reminders(rdb, now=END + timedelta(minutes=1), sender=fake) == 0
    assert fake.calls == []


def test_no_show_reservation_is_skipped(client, rdb):
    """노쇼로 자동 취소된 예약에는 퇴실 알림을 보내지 않는다 (시나리오 1에서 찾은 누락 케이스)."""
    fake = FakeSender()
    _setup(client, rdb, status=ReservationStatus.NO_SHOW)
    assert send_end_reminders(rdb, now=END - timedelta(minutes=10), sender=fake) == 0
    assert fake.calls == []


def test_expired_subscription_is_removed(client, rdb):
    r = _setup(client, rdb)
    assert send_end_reminders(rdb, now=END - timedelta(minutes=10), sender=FakeSender(code=410)) == 1
    assert rdb.scalar(select(PushSubscription).where(PushSubscription.endpoint == "https://push.example/abc")) is None


def test_subscribe_api_and_config(client, rdb, monkeypatch):
    from app.config import get_settings

    # 실행 환경에 VAPID 키가 있어도 '키 없음' 상태로 검증한다.
    monkeypatch.setattr(get_settings(), "vapid_public_key", "")
    monkeypatch.setattr(get_settings(), "vapid_private_key", "")
    h = auth_header(client, "u2@example.org")
    cfg = client.get("/api/push/config").json()
    assert cfg["enabled"] is False
    assert cfg["reminder_minutes"] == [30, 10]

    body = {"endpoint": "https://push.example/u2", "keys": {"p256dh": "k", "auth": "s"}}
    assert client.post("/api/push/subscribe", json=body).status_code == 401
    assert client.post("/api/push/subscribe", json=body, headers=h).status_code == 201
    assert client.post("/api/push/subscribe", json=body, headers=h).status_code == 201  # 중복 구독은 갱신
    assert client.get("/api/push/status", headers=h).json() == {"subscriptions": 1}
    # 키가 없으면 시험 발송은 503
    assert client.post("/api/push/test", headers=h).status_code == 503
    assert client.post("/api/push/unsubscribe", json={"endpoint": body["endpoint"]}, headers=h).json() == {"deleted": True}
    assert client.get("/api/push/status", headers=h).json() == {"subscriptions": 0}
