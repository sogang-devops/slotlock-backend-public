"""예약 종료 N분 전(기본 30·10분) Web Push 알림 워커.

  PYTHONPATH=. python scripts/end_reminder_worker.py

VAPID 키가 없으면 알림을 보내지 않고 대기만 한다 (배포를 깨지 않음).
"""
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import SessionLocal
from app.services.push import push_enabled, reminder_minutes, send_end_reminders


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")


def main(interval: int = int(os.environ.get("END_REMINDER_INTERVAL_SECONDS", "30"))):
    print(
        f"End-reminder worker started (interval={interval}s, minutes={reminder_minutes()}, "
        f"enabled={push_enabled()})",
        flush=True,
    )
    while True:
        db = SessionLocal()
        try:
            n = send_end_reminders(db)
            if n:
                print(f"sent end reminders for {n} reservation(s)", flush=True)
        except Exception as e:  # 한 번 실패해도 워커는 계속 돈다
            print(f"end reminder error: {e!r}", flush=True)
            db.rollback()
        finally:
            db.close()
        time.sleep(interval)


if __name__ == "__main__":
    main()
