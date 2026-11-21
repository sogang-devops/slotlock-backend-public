"""AIOps SSH 연결에 공통으로 적용하는 호스트 검증 정책."""
import os


def ssh_command(key: str) -> list[str]:
    """최초 호스트 키는 영속 저장하고, 이후 키 변경은 거부한다."""
    known_hosts = os.environ.get("SELF_HEAL_SSH_KNOWN_HOSTS", "/data/known_hosts")
    return [
        "ssh", "-i", key,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"UserKnownHostsFile={known_hosts}",
    ]
