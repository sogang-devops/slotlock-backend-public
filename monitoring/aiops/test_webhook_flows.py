import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

import webhook as aiops
from diagnose import Diagnosis
from remediate import Remediation


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AIOPS_WEBHOOK_TOKEN", "test-token")
    with TestClient(aiops.app, headers={"Authorization": "Bearer test-token"}) as client:
        yield client


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "resolved", "alerts": []},
        {"status": "firing", "alerts": [{"status": "resolved"}]},
    ],
)
def test_monitoring_ignores_resolved_alerts(client, payload):
    response = client.post("/webhook", json=payload)
    assert response.status_code == 200
    assert response.json() == {"status": "ignored"}


@pytest.mark.parametrize("path,payload", [
    ("/deployment-event", {"status": "failed"}),
    ("/webhook", {"status": "firing", "alerts": []}),
])
def test_webhook_endpoints_reject_invalid_tokens(client, path, payload):
    assert client.post(path, json=payload, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_monitoring_reports_diagnosis_and_keeps_analysis_within_message_limit(client, monkeypatch):
    for name, value in {
        "collect": ({"api_up": 0.0}, {}, True),
        "probe_health": {"status": "read_timeout"},
        "fetch_logs": None,
        "collect_runtime_state": {"api": True},
        "execute": Remediation("dry_run"),
        "analyze": "analysis",
        "deliver": "sent",
    }.items():
        monkeypatch.setattr(aiops, name, AsyncMock(return_value=value))
    monkeypatch.setattr(aiops, "render_report", lambda *_: "x" * 2000)

    response = client.post("/webhook", json={
        "status": "firing",
        "alerts": [{"labels": {"alertname": "ApiDown"}}, {"status": "resolved"}],
    })

    assert response.status_code == 200
    body = response.json()
    assert body["alerts"] == [{"alertname": "ApiDown"}]
    assert body["remediation"]["status"] == "dry_run"
    assert body["runtime"] == {"api": True}
    message = aiops.deliver.await_args.args[1]
    assert len(message) == 1900
    assert message.endswith("…analysis")
    assert aiops.deliver.await_args.kwargs == {"allow_rollback": False}


def test_deployment_failure_reports_eligible_candidate(client, monkeypatch):
    monkeypatch.setattr(aiops, "analyze_deployment", AsyncMock(return_value=""))
    monkeypatch.setattr(aiops, "deliver", AsyncMock(return_value="sent"))
    assert client.post("/deployment-event", json={"status": "success"}).json() == {"status": "ignored"}
    response = client.post("/deployment-event", json={
        "status": "failed", "stage": "Deploy Backend", "deployment_changed": True, "rollback_eligible": True,
    })

    assert response.status_code == 200
    assert response.json() == {"status": "reported", "delivery": "sent", "rollback_eligible": True}
    assert aiops.deliver.await_args.kwargs == {"allow_rollback": True}


@pytest.mark.parametrize("outcome, expected", [
    (200, "ok"), (503, "http_error"),
    (httpx.ConnectTimeout, "connect_timeout"), (httpx.ReadTimeout, "read_timeout"),
    (httpx.ConnectError, "connect_error"), (httpx.RemoteProtocolError, "error"),
])
def test_health_probe_distinguishes_http_and_transport_outcomes(monkeypatch, outcome, expected):
    def respond(request):
        if isinstance(outcome, int):
            return httpx.Response(outcome)
        raise outcome("fixture", request=request)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(aiops.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw))
    assert asyncio.run(aiops.probe_health("https://health.invalid/health"))["status"] == expected
    assert asyncio.run(aiops.probe_health("")) == {"status": "skipped"}


@pytest.mark.parametrize("status", [200, 503])
def test_anthropic_summary_preserves_result_or_returns_fallback(monkeypatch, status):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    def respond(request):
        assert request.url.path == "/v1/messages"
        return httpx.Response(status, json={"stop_reason": "end_turn", "content": [{"type": "text", "text": "fixture summary"}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            diagnosis = Diagnosis("fixture", "fixture", "낮음")
            result = await aiops.analyze(client, diagnosis, {}, {"api": ["fixture"]})
            deployed = await aiops.analyze_deployment(client, aiops.DeploymentEvent(status="failed"))
            return result, deployed

    for result in asyncio.run(run()):
        assert ("fixture summary" in result) == (status == 200)
        if status != 200:
            assert "가져오지 못" in result
