"""결정론적 셀프힐링 계획과 제한된 SSH 실행기.

알림·로그·LLM 텍스트는 명령을 만들지 않는다. 진단 유형에서 미리 허용한
Compose 서비스와 동작만 선택한다.
"""
import asyncio
import json
import os
import shlex
import tempfile
import time
from dataclasses import dataclass, asdict
from pathlib import Path

from ssh_policy import ssh_command


SAFE_ACTIONS = {
    "hang": ("restart", "api", "api 응답 먹통: api 재시작"),
    "process_down": ("up", "api", "api 프로세스 중지: api 기동"),
    "worker_down": ("up", "no-show-worker", "워커 중지: 워커 기동"),
    "exporter_down": ("up", "cadvisor,node-exporter", "모니터링 exporter 기동"),
}
ROLLBACK_SERVICE = "api,no-show-worker"
DEPENDENCY_ACTION = ("up", "db,redis", "의존성 컨테이너 기동")
CONFIDENCE = {"낮음": 0, "중간": 1, "높음": 2}


@dataclass
class Remediation:
    status: str
    action: str | None = None
    service: str | None = None
    reason: str | None = None
    output: str | None = None
    verification: str | None = None

    def to_dict(self):
        return asdict(self)


def _enabled(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).lower() in {"1", "true", "yes", "on"}


def choose(diagnosis) -> Remediation:
    """진단 결과만으로 허용된 복구 계획을 만든다."""
    minimum = CONFIDENCE.get(os.environ.get("SELF_HEAL_MIN_CONFIDENCE", "중간"), 1)
    if CONFIDENCE.get(diagnosis.confidence, 0) < minimum:
        return Remediation("skipped", reason="진단 확신도가 자동 복구 기준보다 낮음")

    selected = SAFE_ACTIONS.get(diagnosis.kind)
    if diagnosis.kind == "dependency_down" and _enabled("SELF_HEAL_ALLOW_DEPENDENCIES"):
        selected = DEPENDENCY_ACTION
    if not selected:
        return Remediation("skipped", reason="이 장애 유형은 자동 복구 허용 목록에 없음")
    action, service, reason = selected
    return Remediation("planned", action, service, reason)


class Cooldown:
    """컨테이너 재시작 루프를 막는 작은 영속 상태 저장소."""

    def __init__(self, path: str | None = None):
        self.path = Path(path or os.environ.get("SELF_HEAL_STATE_FILE", "/tmp/self-heal-state.json"))

    def allow(self, key: str, now: float | None = None) -> tuple[bool, str | None]:
        now = now or time.time()
        cooldown = int(os.environ.get("SELF_HEAL_COOLDOWN_SECONDS", "1800"))
        maximum = int(os.environ.get("SELF_HEAL_MAX_ATTEMPTS", "2"))
        try:
            values = json.loads(self.path.read_text())
        except (OSError, ValueError):
            values = {}
        attempts = [stamp for stamp in values.get(key, []) if now - stamp < cooldown]
        if len(attempts) >= maximum:
            return False, f"최근 {cooldown // 60}분 내 자동 복구 {len(attempts)}회: 상한 도달"
        attempts.append(now)
        values[key] = attempts
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False) as handle:
            json.dump(values, handle)
            temporary = handle.name
        Path(temporary).replace(self.path)
        return True, None


async def execute(plan: Remediation, diagnosis) -> Remediation:
    """SSH transport만 지원한다. 기본값은 항상 dry-run이다."""
    if plan.status != "planned":
        return plan
    if not _enabled("SELF_HEAL_ENABLED") or _enabled("SELF_HEAL_DRY_RUN", True):
        plan.status = "dry_run"
        return plan

    if os.environ.get("SELF_HEAL_TRANSPORT") != "ssh":
        plan.status, plan.reason = "blocked", "SELF_HEAL_TRANSPORT=ssh 설정 필요"
        return plan

    host, user = os.environ.get("SELF_HEAL_SSH_HOST"), os.environ.get("SELF_HEAL_SSH_USER")
    key = os.environ.get("SELF_HEAL_SSH_KEY", "/run/secrets/self-heal-ssh")
    remote_path = os.environ.get("SELF_HEAL_REMOTE_PATH", "/srv/slotlock/slotlock-backend")
    project = os.environ.get("SELF_HEAL_COMPOSE_PROJECT", "slotlock-backend")
    if not host or not user or not Path(key).is_file():
        plan.status, plan.reason = "blocked", "SSH 호스트·사용자·비밀키 설정 필요"
        return plan

    permitted, reason = Cooldown().allow(f"{diagnosis.kind}:{plan.action}:{plan.service}")
    if not permitted:
        plan.status, plan.reason = "blocked", reason
        return plan

    services = plan.service.split(",")
    project_arg = shlex.quote(project)
    actions = " && ".join(
        f"docker compose -p {project_arg} up -d --no-build {service}" if plan.action == "up"
        else f"docker compose -p {project_arg} restart {service}"
        for service in services
    )
    if "api" in services:
        verify = "for i in $(seq 1 10); do curl -fsS http://localhost:8000/health >/dev/null && exit 0; sleep 3; done; exit 1"
        success_verification = "/health 정상 응답 확인"
    else:
        checks = " && ".join(
            f"docker compose -p {project_arg} ps --status running --services | grep -Fx -- {shlex.quote(service)} >/dev/null"
            for service in services
        )
        verify = checks
        success_verification = f"Compose 실행 상태 확인: {', '.join(services)}"
    remote = f"cd {shlex.quote(remote_path)} && {actions} && {verify}"
    command = [*ssh_command(key), f"{user}@{host}", remote]
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=45)
    except TimeoutError:
        process.kill()
        await process.communicate()
        plan.status, plan.reason = "failed", "복구 SSH 명령 시간 초과"
        return plan
    plan.output = output.decode(errors="replace")[-500:]
    plan.status = "executed" if process.returncode == 0 else "failed"
    if process.returncode:
        plan.reason = "복구 명령 실행 또는 사후 상태 검증 실패"
        plan.verification = "정상화 확인 실패"
    else:
        plan.verification = success_verification
    return plan


async def rollback() -> Remediation:
    """직전 이미지를 검증해 적용하고, 검증 실패 시 현재 이미지를 자동 복원한다."""
    plan = Remediation("planned", "rollback", ROLLBACK_SERVICE, "승인된 직전 배포 이미지 복구")
    if not _enabled("SELF_HEAL_ENABLED") or _enabled("SELF_HEAL_DRY_RUN", True):
        plan.status = "blocked"
        plan.reason = "실제 롤백은 SELF_HEAL_ENABLED=true, SELF_HEAL_DRY_RUN=false 필요"
        return plan
    if os.environ.get("SELF_HEAL_TRANSPORT") != "ssh":
        plan.status, plan.reason = "blocked", "SELF_HEAL_TRANSPORT=ssh 설정 필요"
        return plan

    host, user = os.environ.get("SELF_HEAL_SSH_HOST"), os.environ.get("SELF_HEAL_SSH_USER")
    key = os.environ.get("SELF_HEAL_SSH_KEY", "/run/secrets/self-heal-ssh")
    remote_path = os.environ.get("SELF_HEAL_REMOTE_PATH", "/srv/slotlock/slotlock-backend")
    project = os.environ.get("SELF_HEAL_COMPOSE_PROJECT", "slotlock-backend")
    if not host or not user or not Path(key).is_file():
        plan.status, plan.reason = "blocked", "SSH 호스트·사용자·비밀키 설정 필요"
        return plan

    permitted, reason = Cooldown().allow("approved:rollback")
    if not permitted:
        plan.status, plan.reason = "blocked", reason
        return plan
    api_image = os.environ.get("SELF_HEAL_API_IMAGE", "slotlock-backend-api:latest")
    previous_image = os.environ.get("SELF_HEAL_PREVIOUS_API_IMAGE", "slotlock-backend-api:previous")
    candidate_image = os.environ.get("SELF_HEAL_ROLLBACK_CANDIDATE_IMAGE", "slotlock-backend-api:rollback-candidate")
    project_arg = shlex.quote(project)
    path_arg = shlex.quote(remote_path)
    api_image_arg = shlex.quote(api_image)
    previous_image_arg = shlex.quote(previous_image)
    candidate_image_arg = shlex.quote(candidate_image)
    remote = (
        # A failed rollback must not leave an unverified image active. Keep the
        # currently running image under a temporary candidate tag, attempt the
        # previous image, and restore the candidate if its health check fails.
        f"docker image inspect {previous_image_arg} >/dev/null && "
        f"docker image inspect {api_image_arg} >/dev/null && "
        f"docker image tag {api_image_arg} {candidate_image_arg} && "
        f"docker image tag {previous_image_arg} {api_image_arg} && "
        f"cd {path_arg} && "
        f"docker compose -p {project_arg} up -d --no-build --force-recreate api no-show-worker && "
        "for i in $(seq 1 10); do curl -fsS http://localhost:8000/health >/dev/null && exit 0; sleep 3; done; "
        f"docker image tag {candidate_image_arg} {api_image_arg}; "
        f"docker compose -p {project_arg} up -d --no-build --force-recreate api no-show-worker; "
        "for i in $(seq 1 10); do curl -fsS http://localhost:8000/health >/dev/null && exit 1; sleep 3; done; "
        "exit 2"
    )
    process = await asyncio.create_subprocess_exec(
        *ssh_command(key),
        f"{user}@{host}", remote,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=60)
    except TimeoutError:
        process.kill()
        await process.communicate()
        plan.status, plan.reason = "failed", "롤백 SSH 명령 시간 초과"
        return plan
    plan.output = output.decode(errors="replace")[-500:]
    plan.status = "executed" if process.returncode == 0 else "failed"
    if process.returncode:
        plan.reason = "직전 배포 이미지가 없거나 롤백 검증 실패 (기존 이미지 복원 시도 완료)"
    return plan
