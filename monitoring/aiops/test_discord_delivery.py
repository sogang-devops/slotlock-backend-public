"""Discord 전송 경로 테스트. 실행: cd monitoring/aiops && pytest"""
import asyncio
from types import SimpleNamespace

import httpx

import webhook
from remediate import Remediation


def run_delivery(monkeypatch, handler, allow_rollback=False):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/test/token")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await webhook.deliver(client, "test alert", allow_rollback=allow_rollback)

    return asyncio.run(go())


def test_default_delivery_uses_existing_incoming_webhook(monkeypatch):
    monkeypatch.delenv("DISCORD_ROLLBACK_BUTTONS", raising=False)
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(204)

    assert run_delivery(monkeypatch, handler, allow_rollback=True) == "sent"
    assert len(calls) == 1 and calls[0].method == "POST"
    assert "/webhooks/" in str(calls[0].url)


def test_rollback_button_uses_application_bot_message(monkeypatch):
    monkeypatch.setenv("DISCORD_ROLLBACK_BUTTONS", "true")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-bot-token")
    calls = []

    def handler(request):
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"channel_id": "123"})
        return httpx.Response(200, json={"id": "message"})

    assert run_delivery(monkeypatch, handler, allow_rollback=True) == "sent"
    assert [request.method for request in calls] == ["GET", "POST"]
    assert str(calls[1].url).endswith("/channels/123/messages")
    assert calls[1].headers["Authorization"] == "Bot test-bot-token"
    assert b"slotlock:rollback" in calls[1].content


def test_monitoring_delivery_never_gets_rollback_button(monkeypatch):
    monkeypatch.setenv("DISCORD_ROLLBACK_BUTTONS", "true")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-bot-token")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(204)

    assert run_delivery(monkeypatch, handler, allow_rollback=False) == "sent"
    assert len(calls) == 1 and calls[0].method == "POST"
    assert b"slotlock:rollback" not in calls[0].content


def test_deployment_report_marks_rollback_eligibility():
    eligible = webhook.DeploymentEvent(status="failed", build_number="42", stage="Deploy Backend", deployment_changed=True, rollback_eligible=True)
    ineligible = webhook.DeploymentEvent(status="failed", build_number="43", stage="Test", rollback_eligible=False)
    assert "가능" in webhook.render_deployment_report(eligible)
    assert "불가" in webhook.render_deployment_report(ineligible)


def test_rollback_needs_actual_deploy_stage_and_change():
    assert webhook.rollback_allowed(webhook.DeploymentEvent(status="failed", stage="Deploy Backend", deployment_changed=True, rollback_eligible=True))
    assert not webhook.rollback_allowed(webhook.DeploymentEvent(status="failed", stage="Test", deployment_changed=True, rollback_eligible=True))
    assert not webhook.rollback_allowed(webhook.DeploymentEvent(status="failed", stage="Deploy Backend", deployment_changed=False, rollback_eligible=True))


def test_self_healing_report_shows_action_target_and_verification():
    diagnosis = SimpleNamespace(
        title="api 컨테이너가 중지되었거나 삭제됨",
        confidence="높음",
        facts=["api 서비스 실행 중이 아님"],
        missing=[],
        checks=["종료 코드와 로그 확인"],
    )
    remediation = Remediation(
        status="executed",
        action="up",
        service="api",
        reason="api 프로세스 중지: api 기동",
        verification="/health 정상 응답 확인",
    )

    report = webhook.render_report("AIOpsExperiment-api_down", diagnosis, remediation)

    assert "✅ 복구 완료" in report
    assert "실행 작업: **서비스 기동**" in report
    assert "대상: `api`" in report
    assert "복구 검증: **/health 정상 응답 확인**" in report
