import asyncio
from types import SimpleNamespace

import pytest

from remediate import Cooldown, Remediation, execute, rollback
from runtime_state import collect_runtime_state


class FakeProcess:
    def __init__(self, returncode, output, timed_out):
        self.returncode = returncode
        self.output = output
        self.timed_out = timed_out
        self.killed = False

    async def communicate(self):
        if self.timed_out and not self.killed:
            raise TimeoutError
        return self.output, None

    def kill(self):
        self.killed = True


@pytest.fixture
def configure_runner(monkeypatch, tmp_path):
    key = tmp_path / "fake-key"
    key.touch()
    settings = {
        "SELF_HEAL_ENABLED": "true",
        "SELF_HEAL_DRY_RUN": "false",
        "SELF_HEAL_TRANSPORT": "ssh",
        "SELF_HEAL_SSH_HOST": "fixture.invalid",
        "SELF_HEAL_SSH_USER": "fixture",
        "SELF_HEAL_SSH_KEY": str(key),
        "SELF_HEAL_STATE_FILE": str(tmp_path / "state.json"),
        "SELF_HEAL_COOLDOWN_SECONDS": "60",
        "SELF_HEAL_MAX_ATTEMPTS": "2",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)

    def install(returncode=0, output=b"", timed_out=False):
        process = FakeProcess(returncode, output, timed_out)
        calls = []

        async def launch(*args, **kwargs):
            calls.append(args)
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
        return process, calls

    return install


def test_cooldown_persists_limits_and_expires(configure_runner):
    first = Cooldown()
    assert first.allow("api", now=100)[0]
    assert first.allow("api", now=101)[0]
    assert not Cooldown().allow("api", now=102)[0]
    assert Cooldown().allow("api", now=161)[0]


@pytest.mark.parametrize(
    "kind, action, service, returncode, timed_out, expected",
    [
        ("hang", "restart", "api", 0, False, "executed"),
        ("worker_down", "up", "no-show-worker", 0, False, "executed"),
        ("worker_down", "up", "no-show-worker", 1, False, "failed"),
        ("hang", "restart", "api", 0, True, "failed"),
    ],
)
def test_execute_reports_transport_outcomes(
    configure_runner, kind, action, service, returncode, timed_out, expected
):
    process, calls = configure_runner(returncode, b"recovery output", timed_out)
    result = asyncio.run(execute(Remediation("planned", action, service), SimpleNamespace(kind=kind)))

    assert result.status == expected
    assert len(calls) == 1
    assert process.killed == timed_out
    if expected == "executed":
        assert result.verification
        assert result.output == "recovery output"
    else:
        assert result.reason


@pytest.mark.parametrize("returncode,timed_out,expected", [(0, False, "executed"), (1, False, "failed"), (0, True, "failed")])
def test_rollback_reports_transport_outcomes(configure_runner, returncode, timed_out, expected):
    process, calls = configure_runner(returncode, b"rollback output", timed_out)
    result = asyncio.run(rollback())

    assert result.status == expected
    assert result.action == "rollback"
    assert len(calls) == 1
    assert process.killed == timed_out
    if not timed_out:
        assert result.output == "rollback output"


@pytest.mark.parametrize("returncode,timed_out", [(0, False), (1, False), (0, True)])
def test_runtime_state_handles_missing_services_and_transport_failures(configure_runner, returncode, timed_out):
    process, calls = configure_runner(returncode, b"api\nredis\n", timed_out)
    result = asyncio.run(collect_runtime_state())

    assert len(calls) == 1
    assert process.killed == timed_out
    if returncode or timed_out:
        assert result is None
    else:
        assert {service for service, running in result.items() if running} == {"api", "redis"}
