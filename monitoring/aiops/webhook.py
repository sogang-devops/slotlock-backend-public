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
    return {
        "status": "collected",
        "alerts": [alert.get("labels", {}) for alert in payload.alerts],
        "evidence": evidence,
    }
