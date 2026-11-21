"""장애 유형 분류와 민감값 가리기 테스트. 실행: cd monitoring/aiops && pytest"""
import pytest

from diagnose import classify
from redact import redact

HEALTHY = {
    "api_up": 1, "cadvisor_up": 1, "node_up": 1,
    "api_seen_age": 5, "db_seen_age": 5, "redis_seen_age": 5, "worker_seen_age": 5,
    "api_uptime": 3600, "requests_5m": 100, "errors_5m": 0, "p95_seconds": 0.1,
    "api_cpu_pct": 20, "api_mem_ratio": 0.4,
    "node_mem_avail_ratio": 0.5, "node_disk_avail_ratio": 0.6, "node_load_per_cpu": 0.3,
}
OK = {"status": "ok"}


def ev(**overrides):
    return {**HEALTHY, **overrides}


def test_healthy():
    assert classify(ev(), OK).kind == "healthy"


def test_oom_killed():
    d = classify(ev(api_up=0, api_seen_age=None, oom_15m=1), {"status": "connect_error"})
    assert (d.kind, d.confidence) == ("process_down", "높음")
    assert "OOM" in d.title


def test_crash_loop():
    d = classify(ev(api_up=0, api_seen_age=None, restarts_15m=5), {"status": "connect_error"})
    assert d.kind == "process_down" and "크래시 루프" in d.title and d.confidence == "높음"


def test_container_stopped_without_reason_is_medium_and_asks_for_logs():
    d = classify(ev(api_up=0, api_seen_age=None), {"status": "connect_error"})
    assert (d.kind, d.confidence) == ("process_down", "중간")
    assert any("종료 원인" in m for m in d.missing)


def test_hang_with_cpu_saturation():
    d = classify(ev(api_up=0, api_cpu_pct=97), {"status": "read_timeout"})
    assert d.kind == "hang"
    assert any("CPU 포화" in f for f in d.facts)


def test_hang_without_resource_cause_states_unknown():
    d = classify(ev(api_up=0), {"status": "read_timeout"})
    assert d.kind == "hang" and not any("CPU" in f or "메모리" in f for f in d.facts)
    assert any("원인 후보" in m for m in d.missing)


def test_db_down_makes_api_failure_dependency_down():
    d = classify(ev(api_up=0, db_seen_age=None), {"status": "read_timeout"})
    assert (d.kind, d.confidence) == ("dependency_down", "높음")  # api 는 떠 있는데 DB 만 죽음


def test_host_unreachable():
    d = classify(ev(api_up=0, cadvisor_up=0, node_up=None), {"status": "connect_timeout"})
    assert (d.kind, d.confidence) == ("host_unreachable", "높음")


def test_host_unreachable_without_probe_is_medium():
    d = classify(ev(api_up=None, cadvisor_up=None, node_up=None), {"status": "skipped"})
    assert d.kind == "healthy"  # api 장애 신호가 없으면 서버 다운으로 단정하지 않는다
    d = classify(ev(api_up=0, cadvisor_up=None, node_up=None), {"status": "skipped"})
    assert (d.kind, d.confidence) == ("host_unreachable", "중간")


def test_prometheus_unreachable():
    d = classify({}, {"status": "read_timeout"}, prometheus_ok=False)
    assert d.kind == "monitoring_unreachable"


def test_without_cadvisor_only_probe_based_guess_with_low_confidence():
    d = classify(ev(api_up=0, cadvisor_up=0), {"status": "read_timeout"})
    assert (d.kind, d.confidence) == ("hang", "낮음")
    assert any("cAdvisor" in m for m in d.missing)


def test_starting_after_restart():
    d = classify(ev(api_up=0, api_uptime=20), {"status": "connect_error"})
    assert d.kind == "starting"


def test_metrics_scrape_failed_but_service_ok():
    d = classify(ev(api_up=0), OK)
    assert d.kind == "metrics_scrape_failed"


def test_disk_exhaustion():
    d = classify(ev(node_disk_avail_ratio=0.03), OK)
    assert d.kind == "resource_exhaustion" and any("디스크" in f for f in d.facts)


def test_worker_down_while_api_ok():
    assert classify(ev(worker_seen_age=None), OK).kind == "worker_down"


def test_redis_down_is_medium_dependency():
    d = classify(ev(redis_seen_age=None), OK)
    assert (d.kind, d.confidence) == ("dependency_down", "중간")


def test_degraded_latency():
    assert classify(ev(p95_seconds=2.5), OK).kind == "service_degraded"


def test_diagnosis_thresholds_match_grafana_alert_rules():
    # 알림은 p95 0.5초, 5xx 5%에서 울린다. 진단이 더 느슨하면 알림은 왔는데 '이상 없음'이 된다.
    assert classify(ev(p95_seconds=0.6), OK).kind == "service_degraded"
    assert classify(ev(p95_seconds=0.4), OK).kind == "healthy"
    assert classify(ev(requests_5m=100, errors_5m=5), OK).kind == "service_degraded"
    assert classify(ev(requests_5m=100, errors_5m=4), OK).kind == "healthy"


def test_resource_alert_thresholds_are_diagnosed():
    assert classify(ev(node_mem_avail_ratio=0.08), OK).kind == "resource_exhaustion"
    assert classify(ev(node_load_per_cpu=2.5), OK).kind == "resource_exhaustion"


def test_exporter_down_while_api_up_is_not_a_service_outage():
    d = classify(ev(cadvisor_up=0), OK)
    assert (d.kind, d.confidence) == ("exporter_down", "높음")
    assert "cAdvisor" in d.title and "서비스 장애는 아님" in d.title
    d = classify(ev(cadvisor_up=0, node_up=0), OK)
    assert "cAdvisor" in d.title and "node-exporter" in d.title


def test_wrong_container_regex_does_not_claim_containers_are_stopped():
    # 컨테이너를 하나도 못 봄 = 정규식 불일치 가능성. 'DB 중지' 같은 단정을 하면 안 된다.
    d = classify(
        ev(api_up=0, api_seen_age=None, db_seen_age=None, redis_seen_age=None, worker_seen_age=None),
        {"status": "read_timeout"},
    )
    assert d.kind == "hang" and d.confidence == "낮음"
    assert any("정규식" in m for m in d.missing)


def test_never_claims_log_based_cause_without_logs():
    d = classify(ev(api_up=0, api_seen_age=None), {"status": "connect_error"})
    assert any("Loki" in m for m in d.missing)


def test_runtime_state_finds_worker_when_prometheus_is_unreachable():
    runtime = {"api": True, "no-show-worker": False, "db": True, "redis": True, "cadvisor": True, "node-exporter": True}
    result = classify({}, {"status": "ok"}, prometheus_ok=False, runtime=runtime)
    assert result.kind == "worker_down"
    assert result.confidence == "높음"


def test_runtime_state_does_not_restart_services_for_monitoring_only_failure():
    runtime = {"api": True, "no-show-worker": True, "db": True, "redis": True, "cadvisor": True, "node-exporter": True}
    result = classify({}, {"status": "ok"}, prometheus_ok=False, runtime=runtime)
    assert result.kind == "monitoring_unreachable"
    assert result.confidence == "낮음"


@pytest.mark.parametrize(
    "secret",
    [
        "Authorization: Bearer abc.def-123",
        "password=hunter2",
        "token: s3cr3t-value",
        "sk-" + "ant-api03-abcdefghijklmnop",  # 비밀값 스캐너가 소스 문자열을 오탐하지 않도록 나눠 씀
        "user student@example.org failed",
        "https://discord.com/api/webhooks/123/abcDEF",
        "host 192.0.2.3 refused",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
    ],
)
def test_redact_removes_sensitive_values(secret):
    out = redact(secret)
    for leaked in ["abc.def-123", "hunter2", "s3cr3t-value", "abcdefghijklmnop", "kim@sogang", "abcDEF", "100.74", "eyJhbGci"]:
        assert leaked not in out


def test_redact_keeps_plain_operational_text():
    text = "api 컨테이너 실행 중이 아님, 최근 15분 재시작 5회, p95 850ms"
    assert redact(text) == text
