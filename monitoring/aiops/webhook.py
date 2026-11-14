"""Run with uvicorn webhook:app from monitoring/aiops."""
import os
from secrets import compare_digest

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()
LABELS = 'job="slotlock-api",handler=~"/api/spaces/[^/]+/slots|/api/reservations"'
QUERIES = {
    "scrape_health": 'up{job="slotlock-api"}',
    "requests_5m": f"sum by (handler, method) (increase(http_requests_total{{{LABELS}}}[5m]))",
    "errors_5m": f'sum by (handler, method) (increase(http_requests_total{{{LABELS},status=~"5.."}}[5m]))',
    "p95_seconds": f"histogram_quantile(0.95, sum by (le, handler, method) (rate(http_request_duration_seconds_bucket{{{LABELS}}}[5m])))",
}


class Notification(BaseModel):
    status: str
    alerts: list[dict]


async def deliver_summary(client, alerts, evidence):
    discord_url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not discord_url:
        return "unconfigured"

    rows = []
    for name, results in evidence.items():
        values = [
            f"{row['metric'].get('method', '')} {row['metric'].get('handler', '')} = {row['value'][1]}"
            for row in results or []
        ]
        rows.append(f"- {name}: " + (", ".join(values) or ("조회 실패" if results is None else "표본 없음")))
    summary = "\n".join(rows)
    names = ", ".join(str(labels.get("alertname", "알림")) for labels in alerts)
    message = f"**SlotLock 운영 분석**\n알림: {names[:250]}\n{summary}"
    try:
        response = await client.post(
            discord_url,
            json={"content": message[:1900], "allowed_mentions": {"parse": []}},
            timeout=5,
        )
        response.raise_for_status()
    except httpx.HTTPError:
        return "failed"
    return "sent"


@app.post("/webhook")
async def webhook(payload: Notification, authorization: str = Header(default="")):
    token = os.environ.get("AIOPS_WEBHOOK_TOKEN")
    if not token or not compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(status_code=401, detail="Unauthorized")
    if payload.status != "firing":
        return {"status": "ignored"}

    prometheus = os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:7070")
    evidence = {}
    async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
        for name, query in QUERIES.items():
            try:
                response = await client.get(f"{prometheus.rstrip('/')}/api/v1/query", params={"query": query})
                response.raise_for_status()
                evidence[name] = response.json()["data"]["result"]
            except (httpx.HTTPError, ValueError, KeyError):
                evidence[name] = None
        alerts = [alert.get("labels", {}) for alert in payload.alerts if alert.get("status", "firing") == "firing"]
        delivery = await deliver_summary(client, alerts, evidence) if alerts else "ignored"
    return {
        "status": "collected",
        "delivery": delivery,
        "alerts": alerts,
        "evidence": evidence,
    }
