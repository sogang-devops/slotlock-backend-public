"""장애 유형 분류: Prometheus 지표와 /health 탐침 결과로 규칙 기반 진단을 만든다.

유형 판단은 여기서 확정하고, Claude 는 그 결과를 '설명'만 한다. (Claude 가 원인을 추측하지 않게 하려는 설계)

필요한 지표 (이미 있는 exporter 만 사용):
  - api: prometheus-fastapi-instrumentator (up, http_requests_total, ...)
  - cAdvisor: container_last_seen, container_start_time_seconds, container_oom_events_total, ...
  - node-exporter: node_memory_*, node_filesystem_*, node_load1, ...

Prometheus 의 job 이름과 컨테이너 이름 정규식은 환경변수로 바꿀 수 있다.
"""
import os
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

API_JOB = os.environ.get("API_JOB", "slotlock-api")
CADVISOR_JOB = os.environ.get("CADVISOR_JOB", "cadvisor")
NODE_JOB = os.environ.get("NODE_JOB", "node")
# node/cadvisor job 에는 다른 서버도 함께 수집되므로, 팀 서버(SlotLock)의 instance 로만 한정한다.
TEAM_HOST = os.environ.get("TEAM_HOST", "192.0.2.3")
TEAM_INSTANCE = 'instance=~"' + TEAM_HOST.replace(".", r"\\.") + ':.*"'
CONTAINERS = {
    "api": os.environ.get("API_CONTAINER_RE", ".*backend-api.*"),
    "db": os.environ.get("DB_CONTAINER_RE", ".*backend-db.*"),
    "redis": os.environ.get("REDIS_CONTAINER_RE", ".*backend-redis.*"),
    "worker": os.environ.get("WORKER_CONTAINER_RE", ".*no-show-worker.*"),
}

PROBE_DOWN = {"read_timeout", "connect_timeout", "connect_error", "error"}
SEEN_MAX_AGE = 90  # cAdvisor 가 이 시간(초) 안에 본 컨테이너만 '실행 중'으로 본다


def build_queries() -> dict[str, str]:
    cad = f'job="{CADVISOR_JOB}",{TEAM_INSTANCE}'
    node = f'job="{NODE_JOB}",{TEAM_INSTANCE}'
    api_re = CONTAINERS["api"]
    queries = {
        "api_up": f'max(up{{job="{API_JOB}"}})',
        "cadvisor_up": f"max(up{{{cad}}})",
        "node_up": f"max(up{{{node}}})",
        "requests_5m": f'sum(increase(http_requests_total{{job="{API_JOB}"}}[5m]))',
        "errors_5m": f'sum(increase(http_requests_total{{job="{API_JOB}",status=~"5.."}}[5m]))',
        "p95_seconds": f'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{{job="{API_JOB}"}}[5m])))',
        "oom_15m": f'sum(increase(container_oom_events_total{{{cad},name=~"{api_re}"}}[15m]))',
        "restarts_15m": f'max(changes(container_start_time_seconds{{{cad},name=~"{api_re}"}}[15m]))',
        "api_cpu_pct": f'sum(rate(container_cpu_usage_seconds_total{{{cad},name=~"{api_re}"}}[2m])) * 100',
        "api_mem_ratio": (
            f'max(container_memory_working_set_bytes{{{cad},name=~"{api_re}"}}) '
            f'/ max(container_spec_memory_limit_bytes{{{cad},name=~"{api_re}"}} > 0)'
        ),
        "node_mem_avail_ratio": f'min(node_memory_MemAvailable_bytes{{{node}}} / node_memory_MemTotal_bytes{{{node}}})',
        "node_disk_avail_ratio": (
            f'min(node_filesystem_avail_bytes{{{node},mountpoint="/"}} / node_filesystem_size_bytes{{{node},mountpoint="/"}})'
        ),
        "node_load_per_cpu": (
            f'max(node_load1{{{node}}}) / count(count by (cpu) (node_cpu_seconds_total{{{node},mode="idle"}}))'
        ),
    }
    for svc, regex in CONTAINERS.items():
        queries[f"{svc}_seen_age"] = f'time() - max(container_last_seen{{{cad},name=~"{regex}"}})'
        queries[f"{svc}_uptime"] = f'time() - max(container_start_time_seconds{{{cad},name=~"{regex}"}})'
    return queries


@dataclass
class Diagnosis:
    kind: str
    title: str
    confidence: str  # 높음 / 중간 / 낮음
    facts: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


PROBE_TEXT = {
    "ok": "/health 응답 정상",
    "http_error": "/health 가 5xx 응답",
    "read_timeout": "/health 연결은 됐지만 응답이 없음(타임아웃)",
    "connect_timeout": "/health 연결 자체가 타임아웃",
    "connect_error": "/health 연결 실패(거부 또는 경로 없음)",
    "error": "/health 호출 중 알 수 없는 오류",
    "skipped": "/health 탐침 미설정",
}

DOCKER_CHECKS = [
    "docker ps -a --filter name=backend 로 컨테이너 상태와 종료 시각 확인",
    "docker inspect <컨테이너> --format '{{.State.ExitCode}} {{.State.OOMKilled}}'",
    "docker logs --tail 100 <컨테이너> 로 마지막 에러 로그 확인",
]


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


LOKI_MISSING = "에러 로그(Loki 미연동)"
LOG_SIGNALS = (
    (re.compile(r"QueuePool limit", re.I), "DB 커넥션 풀 고갈"),
    (re.compile(r"OperationalError|could not connect|connection refused|server closed the connection|too many connections", re.I), "DB 연결 오류"),
    (re.compile(r"MemoryError|out of memory|\bOOM\b|\bKilled\b", re.I), "메모리 부족 관련"),
    (re.compile(r"Traceback \(most recent call last\)"), "예외 스택트레이스"),
)


def log_signals(logs: dict[str, list[str]]) -> list[str]:
    """알려진 장애 패턴이 로그에 몇 번 나왔는지 센다 (원문은 포함하지 않는다)."""
    facts = []
    for service, lines in logs.items():
        text = "\n".join(lines)
        for pattern, label in LOG_SIGNALS:
            count = len(pattern.findall(text))
            if count:
                facts.append(f"{service} 로그: {label} 메시지 {count}건")
    return facts


def classify(
    ev: dict[str, float | None],
    probe: dict,
    prometheus_ok: bool = True,
    logs: dict[str, list[str]] | None = None,
    runtime: dict[str, bool] | None = None,
) -> Diagnosis:
    """지표/탐침으로 장애 유형을 확정하고, 로그가 있으면 로그 신호를 근거에 덧붙인다.

    logs: None 이면 로그를 못 가져온 것(미연동/조회 실패), {} 이거나 빈 목록이면 가져왔지만 로그가 없는 것.
    """
    diagnosis = _classify(ev, probe, prometheus_ok, runtime)
    diagnosis.missing = [m for m in diagnosis.missing if m != LOKI_MISSING]
    if logs is None:
        diagnosis.missing.append("에러 로그(Loki 미연동 또는 조회 실패)")
        return diagnosis
    total = sum(len(lines) for lines in logs.values())
    if total == 0:
        diagnosis.missing.append("수집된 로그 없음(조회 기간 안에 로그가 없거나 수집 지연)")
    else:
        counts = ", ".join(f"{service} {len(lines)}줄" for service, lines in logs.items() if lines)
        diagnosis.facts.append(f"로그 수집: {counts}")
        diagnosis.facts.extend(log_signals(logs))
    return diagnosis


def _classify_without_prometheus(status: str, probe_fact: str, runtime: dict[str, bool] | None) -> Diagnosis:
    if runtime is not None:
        facts = [probe_fact, "배포 서버 Compose 상태를 SSH로 직접 확인"]
        if runtime.get("api") is False:
            return Diagnosis("process_down", "api 컨테이너가 중지되었거나 삭제됨", "높음", facts=facts + ["api 서비스 실행 중이 아님"], checks=DOCKER_CHECKS)
        if runtime.get("api") and status == "read_timeout":
            return Diagnosis("hang", "api 먹통 (프로세스는 살아 있으나 응답 없음)", "중간", facts=facts + ["api 서비스는 실행 중"], checks=["api 로그와 DB 연결 상태 확인", "응답이 계속 없으면 api 재시작"])
        if runtime.get("db") is False or runtime.get("redis") is False:
            down = [name for name in ("db", "redis") if runtime.get(name) is False]
            return Diagnosis("dependency_down", f"{', '.join(down)} 서비스 중지", "높음", facts=facts + [f"실행 중이 아닌 서비스: {', '.join(down)}"], checks=["중지 서비스의 종료 코드와 로그 확인"])
        if runtime.get("api") and runtime.get("no-show-worker") is False:
            return Diagnosis("worker_down", "노쇼 워커가 중지됨 (api 는 정상)", "높음", facts=facts + ["no-show-worker 서비스 실행 중이 아님"], checks=["워커 종료 코드와 로그 확인", "no-show-worker 기동"])
        exporters = [name for name in ("cadvisor", "node-exporter") if runtime.get(name) is False]
        if runtime.get("api") and exporters:
            return Diagnosis("exporter_down", f"{', '.join(exporters)} 중지 (api 서비스는 실행 중)", "높음", facts=facts + [f"실행 중이 아닌 exporter: {', '.join(exporters)}"], checks=["exporter 종료 코드와 로그 확인", "중지 exporter 기동"])
    return Diagnosis(
        "monitoring_unreachable",
        "모니터링 서버(Prometheus) 조회 불가",
        "낮음",
        facts=[probe_fact],
        missing=["모든 Prometheus 지표"],
        checks=["Prometheus 컨테이너/서버 상태와 웹훅→Prometheus 네트워크 확인", "서비스 상태는 /health 와 서버에서 직접 확인"],
    )


def _classify_api_down(
    ev: dict[str, float | None],
    status: str,
    running: Callable[[str], bool | None],
    base_facts: Callable[[], list[str]],
    missing_list: Callable[[], list[str]],
) -> Diagnosis:
    api_run, db_run = running("api"), running("db")
    facts = base_facts()
    if api_run is not None:
        facts.append("api 컨테이너 " + ("실행 중" if api_run else "실행 중이 아님(cAdvisor 기준)"))
    if db_run is False:
        return Diagnosis(
            "dependency_down",
            "DB 컨테이너 중지가 원인으로 보이는 api 장애",
            "높음" if api_run else "중간",
            facts=facts + ["db 컨테이너 실행 중이 아님(cAdvisor 기준)"],
            missing=missing_list(),
            checks=["docker ps -a 로 db 컨테이너 종료 원인 확인", "docker logs --tail 100 <db 컨테이너>", "db 복구 후 api 응답 재확인"],
        )
    if api_run is False:
        oom, restarts = ev.get("oom_15m") or 0, ev.get("restarts_15m") or 0
        if oom > 0:
            return Diagnosis(
                "process_down", "api 가 메모리 부족(OOM)으로 강제 종료됨", "높음",
                facts=facts + [f"최근 15분 OOM 이벤트 {oom:.0f}회"], missing=missing_list(),
                checks=["docker inspect 로 OOMKilled 확인", "메모리 사용 추이와 컨테이너 메모리 제한 확인", "재시작 후 메모리 증가 패턴 관찰"],
            )
        if restarts >= 3:
            return Diagnosis(
                "process_down", "api 가 크래시 루프(반복 재시작) 중", "높음",
                facts=facts + [f"최근 15분 재시작 {restarts:.0f}회"], missing=missing_list(),
                checks=["docker logs --tail 200 <api 컨테이너> 에서 시작 직후 에러 확인", "최근 배포나 환경변수 변경 확인"],
            )
        return Diagnosis(
            "process_down", "api 컨테이너가 중지되었거나 삭제됨", "중간",
            facts=facts, missing=missing_list() + ["종료 원인(종료 코드/로그)"], checks=DOCKER_CHECKS,
        )
    if api_run is True:
        uptime = ev.get("api_uptime")
        if status == "read_timeout":
            causes, cpu, mem = [], ev.get("api_cpu_pct"), ev.get("api_mem_ratio")
            if cpu is not None and cpu >= 90:
                causes.append(f"CPU 포화(api CPU {cpu:.0f}%)")
            if mem is not None and mem >= 0.9:
                causes.append(f"메모리 한계 근접({_pct(mem)})")
            return Diagnosis(
                "hang", "api 먹통 (프로세스는 살아 있으나 응답 없음)", "중간",
                facts=facts + causes,
                missing=missing_list() + ([] if causes else ["먹통 원인 후보(CPU/메모리는 정상 범위, 데드락·DB 풀 고갈 등은 로그 필요)"]),
                checks=["docker logs --tail 100 <api 컨테이너> 에서 마지막 요청과 에러 확인", "DB 풀 사용률/DB 연결 수 확인", "응답이 계속 없으면 api 컨테이너 재시작(사람 판단)"],
            )
        if status in {"connect_error", "connect_timeout", "error"}:
            if uptime is not None and uptime < SEEN_MAX_AGE:
                return Diagnosis(
                    "starting", "api 시작 중이거나 재시작 직후", "중간",
                    facts=facts + [f"api 컨테이너 가동 {uptime:.0f}초"], missing=missing_list(),
                    checks=["1~2분 뒤 /health 재확인", "계속 실패하면 docker logs --tail 100 <api 컨테이너>"],
                )
            return Diagnosis(
                "network_path", "api 는 실행 중인데 /health 접속 실패 (포트/방화벽/네트워크 경로 문제 의심)", "낮음",
                facts=facts, missing=missing_list(),
                checks=["배포 서버 안에서 curl localhost:8000/health 확인", "게이트웨이/포트 매핑과 방화벽 확인"],
            )
        return Diagnosis(
            "metrics_scrape_failed", "서비스 장애가 아니라 메트릭 수집만 실패한 것으로 보임", "낮음",
            facts=facts, missing=missing_list(),
            checks=["Prometheus Targets 화면에서 api 타깃 오류 메시지 확인", "api /metrics 직접 호출 확인"],
        )
    # cAdvisor 가 없어 컨테이너 상태를 모름: 탐침 결과로만 추정
    guess = {
        "read_timeout": ("hang", "api 먹통 의심 (컨테이너 상태 지표 없음)"),
        "connect_error": ("process_down", "api 프로세스 중지 의심 (컨테이너 상태 지표 없음)"),
        "connect_timeout": ("host_unreachable", "서버 도달 불가 의심 (컨테이너 상태 지표 없음)"),
    }.get(status, ("unknown", "api 장애지만 유형을 구분할 근거 부족"))
    return Diagnosis(guess[0], guess[1], "낮음", facts=facts, missing=missing_list(), checks=DOCKER_CHECKS)


def _classify(ev: dict[str, float | None], probe: dict, prometheus_ok: bool = True, runtime: dict[str, bool] | None = None) -> Diagnosis:
    status = probe.get("status", "skipped")
    probe_fact = PROBE_TEXT.get(status, status)

    if not prometheus_ok:
        return _classify_without_prometheus(status, probe_fact, runtime)

    cadvisor_ok = ev.get("cadvisor_up") == 1
    node_ok = ev.get("node_up") == 1
    api_up = ev.get("api_up")
    api_down = api_up == 0 or status in PROBE_DOWN

    # 컨테이너를 하나도 못 봤다면 '전부 중지'가 아니라 이름 정규식이 안 맞는 것일 가능성이 크다.
    # 이때 '중지됨'이라고 단정하면 틀린 진단이 되므로 확인 불가(None)로 처리한다.
    names_match = any(ev.get(f"{svc}_seen_age") is not None for svc in CONTAINERS)

    def running(svc: str) -> bool | None:
        """True/False 는 cAdvisor 가 본 사실, None 은 확인 불가."""
        if not cadvisor_ok or not names_match:
            return None
        seen = ev.get(f"{svc}_seen_age")
        return seen is not None and seen < SEEN_MAX_AGE

    def base_facts() -> list[str]:
        facts = [probe_fact]
        if api_up is not None:
            facts.append(f"api 메트릭 수집(up) = {int(api_up)}")
        return facts

    def missing_list() -> list[str]:
        missing = []
        if not cadvisor_ok:
            missing.append("cAdvisor 지표(컨테이너 상태) 없음")
        elif not names_match:
            missing.append("cAdvisor 가 컨테이너를 찾지 못함 (API_CONTAINER_RE 등 이름 정규식이 실제 컨테이너 이름과 맞는지 확인 필요)")
        if not node_ok:
            missing.append("node-exporter 지표(호스트 자원) 없음")
        if status == "skipped":
            missing.append("/health 탐침 미설정(HEALTH_URL)")
        missing.append("에러 로그(Loki 미연동)")
        return missing

    # 1) 서버 전체에서 아무 신호도 오지 않음
    if api_down and not cadvisor_ok and not node_ok:
        confident = status in PROBE_DOWN
        return Diagnosis(
            "host_unreachable",
            "서버 전체 도달 불가 (서버 다운 또는 서버-모니터링 간 네트워크 장애)",
            "높음" if confident else "중간",
            facts=base_facts() + ["api, cAdvisor, node-exporter 지표가 모두 수집되지 않음"],
            missing=["서버가 꺼졌는지 네트워크(Tailscale)만 끊겼는지 구분할 지표"],
            checks=[
                "배포 서버에 SSH/콘솔로 접속 가능한지 확인",
                "접속되면 tailscale status 와 docker ps 확인",
                "접속 불가면 호스팅/VM 콘솔에서 서버 전원 상태 확인",
            ],
        )

    # 2) api 장애
    if api_down:
        return _classify_api_down(ev, status, running, base_facts, missing_list)

    # 3) api 는 살아 있음: 의존성/자원/성능 점검
    facts = base_facts()
    db_run, redis_run, worker_run = running("db"), running("redis"), running("worker")
    requests, errors = ev.get("requests_5m") or 0, ev.get("errors_5m") or 0
    p95 = ev.get("p95_seconds")
    if requests:
        facts.append(f"최근 5분 요청 {requests:.0f}건, 5xx {errors:.0f}건")
    if p95 is not None:
        facts.append(f"p95 지연 {p95 * 1000:.0f}ms")

    if db_run is False:
        return Diagnosis(
            "dependency_down", "DB 컨테이너가 중지됨 (api 는 응답 중)", "높음" if errors > 0 else "중간",
            facts=facts + ["db 컨테이너 실행 중이 아님(cAdvisor 기준)"], missing=missing_list(),
            checks=["docker ps -a 로 db 종료 원인 확인", "docker logs --tail 100 <db 컨테이너>"],
        )

    resource = []
    for key, label, bad, show in (
        ("api_mem_ratio", "api 메모리 사용률", lambda v: v >= 0.9, _pct),
        ("api_cpu_pct", "api CPU", lambda v: v >= 90, lambda v: f"{v:.0f}%"),
        ("node_mem_avail_ratio", "서버 가용 메모리", lambda v: v <= 0.1, _pct),
        ("node_disk_avail_ratio", "서버 디스크 여유", lambda v: v <= 0.1, _pct),
        ("node_load_per_cpu", "서버 부하(코어당)", lambda v: v >= 2, lambda v: f"{v:.1f}"),
    ):
        value = ev.get(key)
        if value is not None and bad(value):
            resource.append(f"{label} {show(value)}")
    if resource:
        return Diagnosis(
            "resource_exhaustion", "서버 자원 고갈 징후", "중간",
            facts=facts + resource, missing=missing_list(),
            checks=["df -h, free -m, docker stats 로 실제 사용량 확인", "디스크는 오래된 도커 이미지/로그 정리", "메모리/CPU 는 사용량 높은 컨테이너 확인"],
        )

    if worker_run is False:
        return Diagnosis(
            "worker_down", "노쇼 워커가 중지됨 (api 는 정상)", "높음",
            facts=facts + ["no-show-worker 컨테이너 실행 중이 아님(cAdvisor 기준)"], missing=missing_list(),
            checks=["docker ps -a --filter name=no-show-worker", "docker logs --tail 100 <워커 컨테이너>", "재시작: docker compose up -d no-show-worker"],
        )
    if redis_run is False:
        return Diagnosis(
            "dependency_down", "Redis 컨테이너가 중지됨 (캐시 없이 동작 중일 수 있음)", "중간",
            facts=facts + ["redis 컨테이너 실행 중이 아님(cAdvisor 기준)"], missing=missing_list(),
            checks=["docker ps -a --filter name=redis", "docker logs --tail 100 <redis 컨테이너>"],
        )

    # Grafana 알림 기준(5xx 5%, p95 0.5초)과 맞춘다. 기준이 다르면 알림은 왔는데 진단은 '이상 없음'이 된다.
    if (requests and errors / requests >= 0.05) or (p95 is not None and p95 >= 0.5):
        return Diagnosis(
            "service_degraded", "서버는 살아 있으나 오류율 또는 지연이 높음", "낮음",
            facts=facts, missing=missing_list() + ["오류/지연 원인(로그, 느린 엔드포인트 분석)"],
            checks=["엔드포인트별 5xx/지연 대시보드 확인", "DB 풀 사용률과 느린 쿼리 확인", "docker logs --tail 100 <api 컨테이너>"],
        )

    # api 는 응답하는데 팀 서버 exporter 지표만 안 들어옴 ("서버 지표 수집 중단" 알림). 서비스 장애는 아니다.
    if api_up == 1 and (not cadvisor_ok or not node_ok):
        down = [name for name, ok in (("cAdvisor", cadvisor_ok), ("node-exporter", node_ok)) if not ok]
        return Diagnosis(
            "exporter_down", f"{', '.join(down)} 지표 수집 중단 (api 는 응답 중이라 서비스 장애는 아님)", "높음",
            facts=facts + [f"{name} 지표(up)가 수집되지 않음" for name in down], missing=missing_list(),
            checks=["팀 서버에서 docker ps 로 cadvisor, node-exporter 컨테이너 상태 확인", "Prometheus Targets 화면에서 해당 타깃 오류 메시지 확인", "수집이 끊긴 동안은 컨테이너·자원 근거가 진단에서 빠짐"],
        )

    return Diagnosis(
        "healthy", "현재 지표상 이상 없음 (일시적이었거나 이미 복구됨)", "중간",
        facts=facts, missing=missing_list(), checks=["알림 발생 시각 전후 대시보드 확인"],
    )
