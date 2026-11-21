from ssh_policy import ssh_command


def test_ssh_policy_persists_first_host_key_and_rejects_changes(monkeypatch):
    monkeypatch.delenv("SELF_HEAL_SSH_KNOWN_HOSTS", raising=False)
    command = ssh_command("/run/secrets/key")

    assert "StrictHostKeyChecking=accept-new" in command
    assert "UserKnownHostsFile=/data/known_hosts" in command


def test_ssh_policy_allows_known_hosts_path_override(monkeypatch):
    monkeypatch.setenv("SELF_HEAL_SSH_KNOWN_HOSTS", "/tmp/test-known-hosts")
    assert "UserKnownHostsFile=/tmp/test-known-hosts" in ssh_command("/run/secrets/key")
