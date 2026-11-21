"""배포 서버의 Compose 상태를 읽기 전용 SSH로 수집한다."""
import asyncio
import os
import shlex
from pathlib import Path


SERVICES = ("api", "no-show-worker", "db", "redis", "cadvisor", "node-exporter")


async def collect_runtime_state() -> dict[str, bool] | None:
    host = os.environ.get("SELF_HEAL_SSH_HOST")
    user = os.environ.get("SELF_HEAL_SSH_USER")
    key = os.environ.get("SELF_HEAL_SSH_KEY", "/run/secrets/self-heal-ssh")
    remote_path = os.environ.get("SELF_HEAL_REMOTE_PATH", "/srv/slotlock/slotlock-backend")
    project = os.environ.get("SELF_HEAL_COMPOSE_PROJECT", "slotlock-backend")
    if not host or not user or not Path(key).is_file():
        return None

    remote = (
        f"cd {shlex.quote(remote_path)} && "
        f"docker compose -p {shlex.quote(project)} ps --status running --services"
    )
    process = await asyncio.create_subprocess_exec(
        "ssh", "-i", key, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        f"{user}@{host}", remote,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=8)
    except TimeoutError:
        process.kill()
        await process.communicate()
        return None
    if process.returncode:
        return None
    running = set(output.decode(errors="replace").splitlines())
    return {service: service in running for service in SERVICES}
